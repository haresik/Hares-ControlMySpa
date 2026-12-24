import logging
import voluptuous as vol
from datetime import timedelta
from .const import DOMAIN, TEST_SPAOWNER
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.service import async_register_admin_service
from .ControlMySpa import ControlMySpa
from .SpaData import SpaData  
from homeassistant.const import Platform
from .services import async_setup_services, async_unload_services
from .helpers import get_unique_id_suffix

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [
	Platform.SELECT,
	Platform.SENSOR,
    Platform.NUMBER,
    Platform.BINARY_SENSOR,
    Platform.SWITCH,
    Platform.CLIMATE,
    Platform.BUTTON,
    Platform.LIGHT,
    Platform.FAN,
]

# async def async_setup(hass, config):
#     return True

async def options_update_listener(hass: HomeAssistant, config_entry: ConfigEntry):
    """Handle options update."""
    _LOGGER.debug(
        "options_update_listener: entry_id=%s spa_id=%s",
        config_entry.entry_id,
        config_entry.data.get("spa_id"),
    )
    await hass.config_entries.async_reload(config_entry.entry_id)

async def async_setup_entry(hass: HomeAssistant, config_entry: ConfigEntry):
    # Nastavení služeb
    await async_setup_services(hass)

    username = config_entry.data["username"]
    password = config_entry.data["password"]
    spa_id = config_entry.data["spa_id"]
    minUpdate = config_entry.data.get("updateintervalminutes", 2)
    _LOGGER.info("Current user locale: %s", hass.config.language)

    # translations = await hass.helpers.translation.async_get_translations(hass.config.language, "entity")
    # light_translation = translations.get("component.control_my_spa.entity.select.light.name", "Překlad nenalezen")
    # _LOGGER.info("Překlad pro 'light': %s", light_translation)
    # _LOGGER.info("Dostupné překlady: %s", translations)

    if not spa_id:
        _LOGGER.error("spa_id is not set")
        return False

    spa_client = ControlMySpa(username, password)
    spa_client.spaId = spa_id
    await spa_client.init()

    # Inicializace SpaData
    balboa_data = SpaData(spa_client, hass)
    await balboa_data.update()  # První aktualizace dat
    balboa_data.start_periodic_update(timedelta(minutes=minUpdate))  # Pravidelná aktualizace

    _LOGGER.info("ControlMySpa INIT async_setup_entry. Interval:%s, SpaId:%s", minUpdate, spa_id)

    if not balboa_data.data:
        # No initial data — almost always a transient ControlMySpa cloud
        # outage (login returns 5xx). Tear down the polling loop and HTTP
        # session we just started so retries don't leak background tasks or
        # aiohttp sessions, then let HA retry setup with exponential backoff
        # instead of marking the entry permanently failed.
        _LOGGER.warning(
            "ControlMySpa returned no data (likely a cloud-side outage); "
            "will retry setup"
        )
        balboa_data.pause_updates()
        await spa_client.close()
        raise ConfigEntryNotReady("ControlMySpa cloud unreachable, no data received")

    serial_number = spa_id if TEST_SPAOWNER else (balboa_data.data.get("serialNumber") if balboa_data and balboa_data.data else "unknown")
    sw_version = balboa_data.data.get("controllerSoftwareVersion") if balboa_data and balboa_data.data else "unknown"
    # Suffix persistovat ještě před update listenerem, ať async_update_entry nespustí reload
    unique_id_suffix = await get_unique_id_suffix(hass, config_entry, serial_number, spa_id)

    config_entry.async_on_unload(
        config_entry.add_update_listener(options_update_listener)
    )

    device_info = {
        "identifiers": {(DOMAIN, serial_number)},  # Unikátní identifikátor zařízení
        "name": "Spa",
        "manufacturer": "Balboa",
        "model": "Spa Model Unknown",
        "sw_version": sw_version,
        "serial_number": serial_number,
    }

    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][config_entry.entry_id] = {
        "client": spa_client,
        "data": balboa_data,
        "device_info": device_info,
        "serial_number": serial_number,
        "unique_id_suffix": unique_id_suffix,
        "config_entry": config_entry
    }

    await hass.config_entries.async_forward_entry_setups(config_entry, PLATFORMS)
    return True

async def async_unload_entry(hass: HomeAssistant, config_entry: ConfigEntry):
    # Odebrání služeb
    await async_unload_services(hass)

    entry_data = hass.data.get(DOMAIN, {}).get(config_entry.entry_id)
    if entry_data:
        balboa_data = entry_data.get("data")
        if balboa_data:
            balboa_data.pause_updates()
            balboa_data.clear_subscribers()

    # Odregistrovat platformy
    if unload_ok := await hass.config_entries.async_unload_platforms(config_entry, PLATFORMS):
        hass.data[DOMAIN].pop(config_entry.entry_id, None)

    return unload_ok