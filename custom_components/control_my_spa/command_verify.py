"""Ověření cílového stavu dashboardu po POST příkazu (issue #56)."""

from __future__ import annotations

from typing import Any, Callable

COMPONENT_TYPES = {
    "jet": "PUMP",
    "light": "LIGHT",
    "blower": "BLOWER",
    "microsilk": "MICROSILK",
}

Verifier = Callable[[dict[str, Any], dict[str, Any]], bool]


def _parse_float(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _find_component(state: dict[str, Any], component_type: str, device_number) -> dict | None:
    for comp in state.get("components") or []:
        if comp.get("componentType") != component_type:
            continue
        if device_number is None:
            return comp
        if str(comp.get("port")) == str(device_number):
            return comp
    return None


def _find_tzl_zone(state: dict[str, Any], location) -> dict | None:
    loc = str(location)
    for zone in state.get("tzlZones") or []:
        if str(zone.get("zoneId")) == loc:
            return zone
    return None


def verify_component_state(state: dict[str, Any], payload: dict[str, Any]) -> bool:
    api_type = payload.get("componentType")
    dash_type = COMPONENT_TYPES.get(api_type)
    if not dash_type:
        return False
    device_number = payload.get("deviceNumber")
    comp = _find_component(state, dash_type, device_number)
    if comp is None:
        return False
    return comp.get("value") == payload.get("state")


def verify_jet_high_speed_off(
    state: dict[str, Any], payload: dict[str, Any]
) -> bool:
    """Accept LOW as an observed end to high-speed jet operation."""
    if (
        payload.get("componentType") != "jet"
        or payload.get("state") != "OFF"
        or payload.get("deviceNumber") is None
    ):
        return False

    if verify_component_state(state, payload):
        return True

    if (
        str(payload["deviceNumber"]) != "0"
        or state.get("isOnline") is not True
        or state.get("panelLock") is not False
    ):
        return False

    comp = _find_component(state, "PUMP", payload["deviceNumber"])
    if comp is None:
        return False

    available = comp.get("availableValues")
    return (
        comp.get("value") == "LOW"
        and isinstance(available, list)
        and len(available) == 3
        and all(speed in available for speed in ("OFF", "LOW", "HIGH"))
    )


def verify_temperature_value(state: dict[str, Any], payload: dict[str, Any]) -> bool:
    target = _parse_float(payload.get("value"))
    current = _parse_float(state.get("desiredTemp"))
    if target is None or current is None:
        return False
    return abs(current - target) < 0.05


def verify_temperature_range(state: dict[str, Any], payload: dict[str, Any]) -> bool:
    return state.get("tempRange") == payload.get("range")


def verify_heater_mode(state: dict[str, Any], payload: dict[str, Any]) -> bool:
    mode = payload.get("mode")
    return state.get("heaterMode") == mode or state.get("runMode") == mode


def verify_panel_state(state: dict[str, Any], payload: dict[str, Any]) -> bool:
    cmd = payload.get("state")
    locked = bool(state.get("panelLock"))
    if cmd == "LOCK_PANEL":
        return locked is True
    if cmd == "UNLOCK_PANEL":
        return locked is False
    return False


def verify_time(state: dict[str, Any], payload: dict[str, Any]) -> bool:
    return state.get("time") == payload.get("time")


def verify_filter_cycle(state: dict[str, Any], payload: dict[str, Any]) -> bool:
    port = payload.get("deviceNumber")
    comp = _find_component(state, "FILTER", port)
    if comp is None:
        return False
    time_str = payload.get("time") or ""
    try:
        hour_s, minute_s = time_str.split(":")
        expected_hour, expected_minute = int(hour_s), int(minute_s)
    except (ValueError, AttributeError):
        return False
    if comp.get("hour") != expected_hour or comp.get("minute") != expected_minute:
        return False
    expected_duration = int(payload.get("numOfIntervals", 0)) * 15
    return comp.get("durationMinutes") == expected_duration


def verify_filter2_toggle(state: dict[str, Any], payload: dict[str, Any]) -> bool:
    comp = _find_component(state, "FILTER", "1")
    if comp is None:
        return False
    want_on = payload.get("state") == "ON"
    if want_on:
        return comp.get("value") != "DISABLED"
    return comp.get("value") == "DISABLED"


def verify_chromozone_power(state: dict[str, Any], payload: dict[str, Any]) -> bool:
    zones = state.get("tzlZones") or []
    if not zones:
        return False
    want_on = payload.get("state") == "ON"
    any_active = any(z.get("state") != "OFF" for z in zones)
    return any_active if want_on else not any_active


def verify_chromozone_state(state: dict[str, Any], payload: dict[str, Any]) -> bool:
    zone = _find_tzl_zone(state, payload.get("location"))
    if zone is None:
        return False
    return zone.get("state") == payload.get("state")


def verify_chromozone_color(state: dict[str, Any], payload: dict[str, Any]) -> bool:
    zone = _find_tzl_zone(state, payload.get("location"))
    if zone is None:
        return False
    color_index = payload.get("color")
    for color in state.get("tzlColors") or []:
        if color.get("colorId") == color_index + 1:
            return (
                zone.get("red") == color.get("red")
                and zone.get("green") == color.get("green")
                and zone.get("blue") == color.get("blue")
            )
    # color_id 0 / NORMAL — zóna aspoň aktivní
    if color_index == 0:
        return zone.get("state") not in (None, "OFF")
    return False


def verify_chromozone_intensity(state: dict[str, Any], payload: dict[str, Any]) -> bool:
    zone = _find_tzl_zone(state, payload.get("location"))
    if zone is None:
        return False
    return zone.get("intensity") == payload.get("intensity")


def verify_chromozone_speed(state: dict[str, Any], payload: dict[str, Any]) -> bool:
    zone = _find_tzl_zone(state, payload.get("location"))
    if zone is None:
        return False
    return zone.get("speed") == payload.get("speed")


def verify_c8zone_state(state: dict[str, Any], payload: dict[str, Any]) -> bool:
    c8z = state.get("c8zCurrentState") or {}
    if payload.get("heaterState") is not None:
        return c8z.get("c8zHeater") == payload.get("heaterState")
    if payload.get("modeState") is not None:
        return c8z.get("c8zMode") == payload.get("modeState")
    if payload.get("speedState") is not None:
        return c8z.get("c8zSpeed") == payload.get("speedState")
    return False


_ENDPOINT_VERIFIERS: dict[str, Verifier] = {
    "/spa-commands/component-state": verify_component_state,
    "/spa-commands/temperature/value": verify_temperature_value,
    "/spa-commands/temperature/range": verify_temperature_range,
    "/spa-commands/temperature/heater-mode": verify_heater_mode,
    "/spa-commands/panel/state": verify_panel_state,
    "/spa-commands/time": verify_time,
    "/spa-commands/filter-cycles/schedule": verify_filter_cycle,
    "/spa-commands/filter-cycles/toggle-filter2-state": verify_filter2_toggle,
    "/spa-commands/chromozone/power": verify_chromozone_power,
    "/spa-commands/chromozone/state": verify_chromozone_state,
    "/spa-commands/chromozone/color": verify_chromozone_color,
    "/spa-commands/chromozone/intensity": verify_chromozone_intensity,
    "/spa-commands/chromozone/speed": verify_chromozone_speed,
    "/spa-commands/c8zone/state": verify_c8zone_state,
}


def for_endpoint(endpoint: str, payload: dict[str, Any]) -> Verifier:
    """Vrátí verify funkci pro daný endpoint (vždy předá payload do volání)."""
    fn = _ENDPOINT_VERIFIERS.get(endpoint)
    if fn is None:

        def _unknown(_state: dict[str, Any], _payload: dict[str, Any]) -> bool:
            return False

        return _unknown
    return fn