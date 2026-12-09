"""Tests for wishes.py: the request for the AI helper and checking its
answer against the settings' ranges."""

import json
from datetime import UTC, datetime, timedelta, timezone

import pytest

from custom_components.hyxi_cloud_dev import wishes
from custom_components.hyxi_cloud_dev.wishes import Change, WishError, WishSetting

NOW = datetime(2026, 12, 9, 17, 0, tzinfo=UTC)
AMS = timezone(timedelta(hours=1))
TARGET = WishSetting(
    "target_temperature",
    "number.target",
    "number",
    "Indoor target.",
    20.5,
    minimum=5,
    maximum=30,
    step=0.5,
    unit="°C",
)
SOC = WishSetting("ev_target_soc", "number.soc", "number", "Car level.", 80, 10, 100, 5)
LEVEL = WishSetting("ev_charge_level", "number.level", "number", "Level.", 0, 0, 10)
READY = WishSetting("ev_ready_by_enabled", "switch.ready", "switch", "Ready by.", False)
SETTINGS = [TARGET, SOC, LEVEL, READY]


def test_the_request_lists_the_settings_and_the_wish():
    now = datetime(2026, 12, 9, 18, 0, tzinfo=AMS)
    system, message = wishes.wish_request(
        "  Car 80% by 7:30 " + "x" * 600, SETTINGS, now, "nl", "We have two cars."
    )
    assert "2026-12-09T18:00+01:00" in system
    assert 'language with code "nl"' in system
    notes, settings, wish = message.split("\n\n")
    assert notes == "Notes from the home owner:\nWe have two cars."
    listed = json.loads(settings.split("\n", 1)[1])
    assert listed[0] == {
        "setting": "target_temperature",
        "what": "Indoor target.",
        "now": 20.5,
        "min": 5,
        "max": 30,
        "step": 0.5,
        "unit": "°C",
    }
    assert "unit" not in listed[1]
    assert listed[3] == {
        "setting": "ev_ready_by_enabled",
        "what": "Ready by.",
        "now": False,
        "values": [True, False],
    }
    assert wish.startswith("Wish:\nCar 80% by 7:30 x")
    assert len(wish) == len("Wish:\n") + wishes.WISH_LIMIT
    system, message = wishes.wish_request("hi", [], now, "")
    assert 'code "en"' in system
    assert message.startswith("Settings")


def test_a_wish_is_checked_and_rounded_to_the_step():
    wish = wishes.parse_wish(
        {
            "changes": [
                {"setting": "ev_target_soc", "value": "81"},
                {
                    "setting": "target_temperature",
                    "value": 21.3,
                    "until": "2026-12-10T08:00",
                },
                {"setting": "ev_ready_by_enabled", "value": "on"},
                {"setting": "ev_charge_level", "value": 10, "until": None},
            ],
            "reply": "  Car to 80%,\n warm until 8. ",
        },
        SETTINGS,
        NOW,
        AMS,
    )
    assert [(c.setting.key, c.value) for c in wish.changes] == [
        ("ev_target_soc", 80.0),
        ("target_temperature", 21.5),
        ("ev_ready_by_enabled", True),
        ("ev_charge_level", 10.0),
    ]
    assert wish.changes[1].until == datetime(2026, 12, 10, 8, 0, tzinfo=AMS)
    assert wish.reply == "Car to 80%, warm until 8."
    assert wish.changes[1].as_dict() == {
        "setting": "target_temperature",
        "entity_id": "number.target",
        "value": 21.5,
        "until": "2026-12-10T08:00:00+01:00",
    }
    assert Change(READY, False).as_dict()["until"] is None


def test_switch_values():
    assert wishes._value(READY, False) is False
    assert wishes._value(READY, "true") is True
    assert wishes._value(READY, " Off ") is False
    assert wishes._value(LEVEL, 3) == 3.0


def test_no_changes_is_a_wish_too():
    wish = wishes.parse_wish({"reply": "Already so."}, SETTINGS, NOW, AMS)
    assert not wish.changes
    assert wishes.parse_wish({}, SETTINGS, NOW, AMS).reply == ""


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({"changes": "all"}, "not a list"),
        ({"changes": [{"setting": "comfort", "value": 1}] * 7}, "too many"),
        ({"changes": ["x"]}, "not an object"),
        ({"changes": [{"setting": "grid_charge", "value": 1}]}, "unknown setting"),
        (
            {
                "changes": [
                    {"setting": "ev_target_soc", "value": 50},
                    {"setting": "ev_target_soc", "value": 60},
                ]
            },
            "changed twice",
        ),
        ({"changes": [{"setting": "ev_target_soc", "value": 5}]}, "below 10"),
        ({"changes": [{"setting": "ev_target_soc", "value": 120}]}, "above 100"),
        ({"changes": [{"setting": "ev_target_soc", "value": "lots"}]}, "a number"),
        ({"changes": [{"setting": "ev_target_soc", "value": None}]}, "a number"),
        ({"changes": [{"setting": "ev_target_soc", "value": "nan"}]}, "a number"),
        ({"changes": [{"setting": "ev_target_soc", "value": True}]}, "a number"),
        (
            {"changes": [{"setting": "ev_ready_by_enabled", "value": 2}]},
            "true or false",
        ),
        (
            {"changes": [{"setting": "ev_target_soc", "value": 50, "until": "soon"}]},
            "can't be read",
        ),
        (
            {
                "changes": [
                    {
                        "setting": "ev_target_soc",
                        "value": 50,
                        "until": "2026-12-09T10:00:00+00:00",
                    }
                ]
            },
            "has passed",
        ),
        (
            {
                "changes": [
                    {
                        "setting": "ev_target_soc",
                        "value": 50,
                        "until": "2026-12-12T10:00:00+00:00",
                    }
                ]
            },
            "48 hours",
        ),
    ],
)
def test_a_wish_outside_the_limits_is_refused(raw, message):
    with pytest.raises(WishError, match=message):
        wishes.parse_wish(raw, SETTINGS, NOW, AMS)
