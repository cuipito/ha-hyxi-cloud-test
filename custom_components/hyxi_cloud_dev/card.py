"""The Energy Manager's dashboard card: its JavaScript ships with the
integration (frontend/) and is loaded on every dashboard page, so it can be
added like any built-in card without adding a resource. It reads the Comfort
and cost preview sensor (card_entities.py).
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from homeassistant.core import HomeAssistant

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

CARD_FILE = Path(__file__).parent / "frontend" / "comfort-card.js"
CARD_URL = f"/{DOMAIN}/frontend/comfort-card.js"
# The custom element the card defines; the preview sensor names it so the
# card picker can find its entity.
CARD_ELEMENT = "hyxi-dev-comfort-card"
DATA_CARD_REGISTERED = f"{DOMAIN}_card_registered"


async def async_register_card(hass: HomeAssistant) -> bool:
    """Serve the card's JavaScript and have every dashboard page load it,
    once. Needs Home Assistant's web server and frontend, which a test
    instance may not run."""
    if hass.data.get(DATA_CARD_REGISTERED):
        return True
    if hass.http is None or "frontend" not in hass.config.components:
        _LOGGER.debug("No frontend running; the dashboard card isn't served")
        return False
    # Imported here: the frontend component only loads where it runs.
    from homeassistant.components.frontend import add_extra_js_url
    from homeassistant.components.http import StaticPathConfig

    content = await hass.async_add_executor_job(CARD_FILE.read_bytes)
    version = hashlib.sha256(content).hexdigest()[:12]
    await hass.http.async_register_static_paths(
        [StaticPathConfig(CARD_URL, str(CARD_FILE), False)]
    )
    add_extra_js_url(hass, f"{CARD_URL}?v={version}")
    hass.data[DATA_CARD_REGISTERED] = True
    return True
