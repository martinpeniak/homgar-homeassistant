"""The HomGar integration."""
from __future__ import annotations

import logging
import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv

from .api import HomgarApi, HomgarApiException
from .const import (
    CONF_AREA_CODE, 
    CONF_APP_CODE,
    CONF_EMAIL, 
    CONF_PASSWORD, 
    DEFAULT_APP_CODE,
    DEFAULT_AREA_CODE,
    DOMAIN, 
    PLATFORMS,
    SERVICE_START_IRRIGATION,
    SERVICE_STOP_IRRIGATION,
    ATTR_DURATION,
    ATTR_ZONE,
    ATTR_DEVICE_ID,
    DEFAULT_IRRIGATION_DURATION,
)
from .coordinator import HomgarDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)

HomgarConfigEntry = ConfigEntry

# Service schemas
SERVICE_START_IRRIGATION_SCHEMA = vol.Schema({
    vol.Required(ATTR_DEVICE_ID): cv.string,
    vol.Required(ATTR_ZONE): vol.All(vol.Coerce(int), vol.Range(min=1, max=4)),
    vol.Optional(ATTR_DURATION, default=DEFAULT_IRRIGATION_DURATION): vol.All(
        vol.Coerce(int), vol.Range(min=1, max=7200)  # 1 second to 2 hours
    ),
})

SERVICE_STOP_IRRIGATION_SCHEMA = vol.Schema({
    vol.Required(ATTR_DEVICE_ID): cv.string,
    vol.Required(ATTR_ZONE): vol.All(vol.Coerce(int), vol.Range(min=1, max=4)),
})


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Wymuszenie ładowania testowego dla środowiska Dev."""
    return True

async def async_setup_entry(hass: HomeAssistant, entry: HomgarConfigEntry) -> bool:
    """Set up HomGar from a config entry."""
    email = entry.data[CONF_EMAIL]
    password = entry.data[CONF_PASSWORD]
    area_code = entry.data.get(CONF_AREA_CODE, DEFAULT_AREA_CODE)
    app_code = entry.data.get(CONF_APP_CODE, DEFAULT_APP_CODE)

    api = HomgarApi(auth_cache=_auth_cache_from_entry(entry), app_code=app_code)
    
    try:
        await hass.async_add_executor_job(api.ensure_logged_in, email, password, area_code)
    except HomgarApiException as err:
        _LOGGER.error("Failed to login to HomGar API: %s", err)
        if err.code in (1005, 2001, 2002):
            raise ConfigEntryAuthFailed from err
        raise ConfigEntryNotReady from err
    _persist_auth_cache(hass, entry, api.cache)

    coordinator = HomgarDataUpdateCoordinator(
        hass, api, email, password, area_code
    )
    coordinator.config_entry = entry

    # Fetch initial data so we have data when entities subscribe
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Register services
    await _async_register_services(hass, coordinator)

    entry.async_on_unload(entry.add_update_listener(async_reload_entry))

    return True


def _auth_cache_from_entry(entry: HomgarConfigEntry) -> dict:
    """Build the API auth cache from an existing config entry."""
    cache = dict(entry.data)
    token_expires_at = cache.get("token_expires_at")
    if token_expires_at is not None and "token_expires" not in cache:
        try:
            token_expires = float(token_expires_at)
            if token_expires > 10_000_000_000:
                token_expires = token_expires / 1000
            cache["token_expires"] = token_expires
        except (TypeError, ValueError):
            pass
    return cache


def _persist_auth_cache(
    hass: HomeAssistant, entry: HomgarConfigEntry, cache: dict
) -> None:
    """Persist reusable auth metadata from a successful login."""
    data = dict(entry.data)
    for key in (
        "token",
        "refresh_token",
        "mqtt_host",
        "v_device_name",
        "v_device_secret",
        "v_product_key",
        "device_id",
        "push_id",
        "agreement_ver",
        "app_code",
    ):
        value = cache.get(key)
        if value is not None:
            data[key] = value

    token_expires = cache.get("token_expires")
    if token_expires is not None:
        data["token_expires_at"] = token_expires

    if data != entry.data:
        hass.config_entries.async_update_entry(entry, data=data)


async def _async_register_services(hass: HomeAssistant, coordinator: HomgarDataUpdateCoordinator) -> None:
    """Register services for HomGar integration."""
    
    async def async_start_irrigation(call: ServiceCall) -> None:
        """Handle start irrigation service call."""
        device_id = call.data[ATTR_DEVICE_ID]
        zone = call.data[ATTR_ZONE]
        duration = call.data[ATTR_DURATION]
        
        _LOGGER.info("Starting irrigation for device %s, zone %s, duration %s seconds", 
                    device_id, zone, duration)
        
        success = await coordinator.async_control_zone(device_id, zone, 1, duration)
        
        if success:
            _LOGGER.info("Successfully started irrigation for device %s, zone %s", device_id, zone)
        else:
            _LOGGER.error("Failed to start irrigation for device %s, zone %s", device_id, zone)
    
    async def async_stop_irrigation(call: ServiceCall) -> None:
        """Handle stop irrigation service call."""
        device_id = call.data[ATTR_DEVICE_ID]
        zone = call.data[ATTR_ZONE]
        
        _LOGGER.info("Stopping irrigation for device %s, zone %s", device_id, zone)
        
        success = await coordinator.async_control_zone(device_id, zone, 0, 0)
        
        if success:
            _LOGGER.info("Successfully stopped irrigation for device %s, zone %s", device_id, zone)
        else:
            _LOGGER.error("Failed to stop irrigation for device %s, zone %s", device_id, zone)
    
    # Register services
    hass.services.async_register(
        DOMAIN,
        SERVICE_START_IRRIGATION,
        async_start_irrigation,
        schema=SERVICE_START_IRRIGATION_SCHEMA,
    )
    
    hass.services.async_register(
        DOMAIN,
        SERVICE_STOP_IRRIGATION,
        async_stop_irrigation,
        schema=SERVICE_STOP_IRRIGATION_SCHEMA,
    )


async def async_unload_entry(hass: HomeAssistant, entry: HomgarConfigEntry) -> bool:
    """Unload a config entry."""
    coordinator = entry.runtime_data
    
    # Clean up MQTT connections
    await coordinator.async_shutdown()
    
    # Remove services
    hass.services.async_remove(DOMAIN, SERVICE_START_IRRIGATION)
    hass.services.async_remove(DOMAIN, SERVICE_STOP_IRRIGATION)
    
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_reload_entry(hass: HomeAssistant, entry: HomgarConfigEntry) -> None:
    """Reload config entry."""
    await async_unload_entry(hass, entry)
    await async_setup_entry(hass, entry)
