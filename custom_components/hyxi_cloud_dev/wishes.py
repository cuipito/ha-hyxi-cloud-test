"""Turning a wish in plain language into the planner's settings.

The user says what they want ("car 80% full by 7:30 tomorrow", "keep it
warm tonight, we have guests"); an AI helper answers which of the Energy
Manager's settings to change, to what, and until when. This module builds
that request from the settings there are, with their ranges, and checks the
answer: an unknown setting, a value outside the setting's range or an end
time in the past or too far ahead refuses the whole wish, so the AI never
sets anything the user couldn't set by hand. The planner then plans with
the new settings; the AI never steers a device itself.

No Home Assistant imports: ai_planner.py reads the settings and applies the
changes.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from typing import Any

from .tariff import to_datetime

# How far ahead a temporary change may end.
MAX_UNTIL = timedelta(hours=48)
# The most settings one wish may change.
MAX_CHANGES = 6
# The longest reply kept from the model, and the longest wish asked.
REPLY_LIMIT = 300
WISH_LIMIT = 500


class WishError(ValueError):
    """The AI's answer to a wish can't be used."""


@dataclass(frozen=True)
class WishSetting:
    """One setting a wish may change: an Energy Manager number (with its
    range) or switch, what it does, and its value now."""

    key: str
    entity_id: str
    domain: str
    description: str
    current: float | bool | None
    minimum: float | None = None
    maximum: float | None = None
    step: float | None = None
    unit: str | None = None

    @property
    def is_switch(self) -> bool:
        """Whether the setting is on or off rather than a number."""
        return self.domain == "switch"

    def as_dict(self) -> dict[str, Any]:
        """The setting as the AI helper sees it."""
        values: dict[str, Any] = {
            "setting": self.key,
            "what": self.description,
            "now": self.current,
        }
        if self.is_switch:
            values["values"] = [True, False]
        else:
            values |= {"min": self.minimum, "max": self.maximum, "step": self.step}
            if self.unit:
                values["unit"] = self.unit
        return values


@dataclass(frozen=True)
class Change:
    """A setting's new value, until a time or for good (until None)."""

    setting: WishSetting
    value: float | bool
    until: datetime | None = None

    def as_dict(self) -> dict[str, Any]:
        """The change for an entity attribute and the service's answer."""
        return {
            "setting": self.setting.key,
            "entity_id": self.setting.entity_id,
            "value": self.value,
            "until": self.until.isoformat() if self.until else None,
        }


@dataclass(frozen=True)
class Wish:
    """The checked answer: the changes and the reply for the user."""

    changes: tuple[Change, ...]
    reply: str


WISH_SYSTEM = """You turn a home owner's wish into settings of their home \
energy planner. A calculation plans the battery, the car charger and the \
heat pump from these settings; you only choose settings, you never steer a \
device.

Use only the settings listed, by their "setting" name, with a value within \
their min and max (numbers) or true/false (switches). For a change that \
should only last a while (tonight, until tomorrow morning, this weekend), \
give "until" as an ISO 8601 local time within 48 hours; leave it null to \
keep the change. If the wish needs no change or a setting that isn't \
listed, give no changes and say why.

The time now is {now}. Answer in the language with code "{language}".

Answer with one JSON object and nothing else:
{{"changes": [{{"setting": "<name>", "value": <number or true/false>, \
"until": "<ISO 8601 local time or null>"}}],
  "reply": "<one or two sentences to the owner on what changes>"}}"""


def wish_request(
    wish: str,
    settings: Sequence[WishSetting],
    now: datetime,
    language: str,
    notes: str = "",
) -> tuple[str, str]:
    """The instructions and the message for the AI helper; now in the
    user's time zone."""
    parts = []
    if notes.strip():
        parts.append(f"Notes from the home owner:\n{notes.strip()}")
    parts.append(
        "Settings (JSON):\n"
        + json.dumps([s.as_dict() for s in settings], separators=(",", ":"))
    )
    parts.append(f"Wish:\n{wish.strip()[:WISH_LIMIT]}")
    system = WISH_SYSTEM.format(
        now=now.isoformat(timespec="minutes"), language=language or "en"
    )
    return system, "\n\n".join(parts)


def _value(setting: WishSetting, raw: Any) -> float | bool:
    if setting.is_switch:
        if isinstance(raw, bool):
            return raw
        if str(raw).strip().lower() in ("on", "true"):
            return True
        if str(raw).strip().lower() in ("off", "false"):
            return False
        raise WishError(f"{setting.key} takes true or false, not {raw!r}")
    if isinstance(raw, bool):
        raise WishError(f"{setting.key} takes a number")
    try:
        value = float(raw)
    except (TypeError, ValueError) as err:
        raise WishError(f"{setting.key} takes a number, not {raw!r}") from err
    if not math.isfinite(value):
        raise WishError(f"{setting.key} takes a number, not {raw!r}")
    if setting.minimum is not None and value < setting.minimum:
        raise WishError(f"{setting.key} can't go below {setting.minimum:g}")
    if setting.maximum is not None and value > setting.maximum:
        raise WishError(f"{setting.key} can't go above {setting.maximum:g}")
    if setting.step:
        base = setting.minimum or 0.0
        value = base + round((value - base) / setting.step) * setting.step
        value = round(value, 6)
    return value


def _until(raw: Any, now: datetime, tz: tzinfo, key: str) -> datetime | None:
    if raw in (None, "", "null"):
        return None
    until = to_datetime(raw, tz)
    if until is None:
        raise WishError(f"the end time of {key} can't be read")
    if until <= now:
        raise WishError(f"the end time of {key} has passed")
    if until > now + MAX_UNTIL:
        raise WishError(f"the end time of {key} is more than 48 hours ahead")
    return until


def parse_wish(
    raw: Mapping[str, Any],
    settings: Sequence[WishSetting],
    now: datetime,
    tz: tzinfo,
) -> Wish:
    """The checked Wish from the AI's JSON, or WishError for the whole
    wish."""
    by_key = {setting.key: setting for setting in settings}
    items = raw.get("changes") or []
    if not isinstance(items, list):
        raise WishError("the changes are not a list")
    if len(items) > MAX_CHANGES:
        raise WishError("too many changes")
    changes: list[Change] = []
    for item in items:
        if not isinstance(item, Mapping):
            raise WishError("a change is not an object")
        key = str(item.get("setting") or "")
        setting = by_key.get(key)
        if setting is None:
            raise WishError(f"unknown setting {key!r}")
        if any(change.setting.key == key for change in changes):
            raise WishError(f"{key} is changed twice")
        changes.append(
            Change(
                setting,
                _value(setting, item.get("value")),
                _until(item.get("until"), now, tz, key),
            )
        )
    reply = " ".join(str(raw.get("reply") or "").split())[:REPLY_LIMIT]
    return Wish(tuple(changes), reply)
