"""The Energy Manager's dashboard card: its JavaScript ships with the
integration (frontend/) and is loaded on every dashboard page, so it can be
added like any built-in card without adding a resource. It reads the Comfort
and cost preview sensor (card_entities.py).

While there is such a sensor, the same JavaScript also gives the sidebar an
Energy Manager page that shows the card for every one of them, so the card
is there without adding it to a dashboard.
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
# The panel the sidebar's Energy Manager page shows.
PANEL_ELEMENT = "hyxi-dev-energy-panel"
PANEL_URL_PATH = DOMAIN.replace("_", "-")
PANEL_TITLE = "Energy Manager"
PANEL_ICON = "mdi:home-lightning-bolt-outline"
# The card's served URL, once registered.
DATA_CARD_REGISTERED = f"{DOMAIN}_card_registered"
# The preview sensors the Energy Manager page is shown for.
DATA_PANEL_SENSORS = f"{DOMAIN}_panel_sensors"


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
    url = f"{CARD_URL}?v={version}"
    add_extra_js_url(hass, url)
    hass.data[DATA_CARD_REGISTERED] = url
    return True


async def async_show_panel(hass: HomeAssistant, sensor: str) -> None:
    """Show the sidebar's Energy Manager page for a preview sensor; the
    first one adds the page. Only where the card is served."""
    module_url = hass.data.get(DATA_CARD_REGISTERED)
    if not module_url:
        return
    sensors: set[str] = hass.data.setdefault(DATA_PANEL_SENSORS, set())
    first = not sensors
    sensors.add(sensor)
    if not first:
        return
    # Imported here: like the frontend, only loaded where it runs.
    from homeassistant.components import panel_custom

    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL_PATH,
        webcomponent_name=PANEL_ELEMENT,
        sidebar_title=PANEL_TITLE,
        sidebar_icon=PANEL_ICON,
        module_url=module_url,
        require_admin=False,
    )


def hide_panel(hass: HomeAssistant, sensor: str) -> None:
    """Stop showing the Energy Manager page for a preview sensor; the last
    one removes the page."""
    sensors: set[str] = hass.data.get(DATA_PANEL_SENSORS, set())
    if sensor not in sensors:
        return
    sensors.discard(sensor)
    if sensors:
        return
    from homeassistant.components.frontend import (
        async_remove_panel,
    )

    async_remove_panel(hass, PANEL_URL_PATH, warn_if_unknown=False)
