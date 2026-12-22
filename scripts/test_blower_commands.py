#!/usr/bin/env python3
"""
Samostatný test ControlMySpa API — přihlášení, první spa, zap/vyp světla (LIGHT).

Časování příkazů: custom_components/control_my_spa/const.py (COMMAND_*).

Strategie ha = starší _postAndRefresh; poll = POST + COMMAND_POLL_* (issue #56).

Použití:
  set CONTROLMYSPA_EMAIL=...
  set CONTROLMYSPA_PASSWORD=...
  python scripts/test_blower_commands.py

Bearer token se ukládá do souboru vedle skriptu (nesdílet, necommitovat).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _import_integration_const():
    """Načte const.py bez importu homeassistant balíčku control_my_spa."""
    import importlib.util

    const_path = _REPO_ROOT / "custom_components" / "control_my_spa" / "const.py"
    spec = importlib.util.spec_from_file_location("control_my_spa_const", const_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Nelze načíst {const_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_const = _import_integration_const()
COMMAND_POLL_INITIAL_DELAY = _const.COMMAND_POLL_INITIAL_DELAY
COMMAND_POLL_INTERVAL = _const.COMMAND_POLL_INTERVAL
COMMAND_POLL_MAX = _const.COMMAND_POLL_MAX
COMMAND_POST_TIMEOUT = _const.COMMAND_POST_TIMEOUT
COMMAND_READ_TIMEOUT = _const.COMMAND_READ_TIMEOUT

BASE_URL = "https://iot.controlmyspa.com"
WAIT_BETWEEN_COMMANDS_S = 10
TOKEN_CACHE_FILE = Path(__file__).resolve().parent / ".cms_bearer_cache.json"
USER_AGENT = "cms/34 CFNetwork/3826.500.111.2.2 Darwin/24.4.0"
ENDPOINT_COMPONENT_STATE = "/spa-commands/component-state"

_LOGGER = logging.getLogger("test_light_commands")


@dataclass
class PostOutcome:
    elapsed_s: float
    http_status: int | None
    raw_body: str
    timed_out: bool


def _common_headers() -> dict[str, str]:
    return {
        "Accept": "*/*",
        "Accept-Encoding": "gzip, deflate, br",
        "Accept-Language": "en-GB,en;q=0.9",
        "User-Agent": USER_AGENT,
    }


def _ssl_context() -> ssl.SSLContext:
    return ssl.create_default_context()


def _truncate_body(text: str, max_len: int = 2000) -> str:
    if len(text) <= max_len:
        return text
    return text[:max_len] + f"... [zkráceno, celkem {len(text)} znaků]"


def _is_timeout_error(err: urllib.error.URLError) -> bool:
    reason = err.reason
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return True
    return "timed out" in str(reason).lower()


def _summarize_dashboard(parsed: dict[str, Any]) -> str:
    data = parsed.get("data") or {}
    lights = [
        f"port={c.get('port')}:{c.get('value')}"
        for c in (data.get("components") or [])
        if c.get("componentType") == "LIGHT"
    ]
    return (
        f"temp {data.get('currentTemp')}/{data.get('desiredTemp')} °C, "
        f"heater={data.get('heaterMode')}, "
        f"lights=[{', '.join(lights) if lights else '—'}]"
    )


def _summarize_command_post(parsed: dict[str, Any]) -> str:
    inner = parsed.get("data") or {}
    cmd = inner.get("command") or {}
    return (
        f"success={inner.get('success')}, "
        f"processedResult={cmd.get('processedResult')}, "
        f"message={parsed.get('message', '')!r}"
    )


def _log_http_response(
    method: str,
    path: str,
    status: int,
    elapsed: float,
    raw: str,
    parsed: dict[str, Any] | None,
) -> None:
    if parsed and "/dashboard" in path:
        detail = _summarize_dashboard(parsed)
    elif parsed and "spa-commands" in path:
        detail = _summarize_command_post(parsed)
    elif parsed and path.endswith("/auth/login"):
        detail = "login OK (token v odpovědi, nelogujeme)"
    elif parsed and path.endswith("/profile"):
        email = ((parsed.get("data") or {}).get("user") or {}).get("email", "?")
        detail = f"profile OK, user={email}"
    elif parsed and path.endswith("/owned"):
        n = len((parsed.get("data") or {}).get("spas") or [])
        detail = f"spas count={n}"
    elif status >= 400 and raw.lstrip().startswith("<"):
        detail = _truncate_body(raw, 200)
    else:
        detail = _truncate_body(raw, 400)
    _LOGGER.info("%s %s -> HTTP %s za %.2f s | %s", method, path, status, elapsed, detail)


def _http_request(
    method: str,
    path: str,
    *,
    bearer: str | None = None,
    json_body: dict[str, Any] | None = None,
    timeout_s: float = COMMAND_READ_TIMEOUT,
) -> tuple[float, int, str, dict[str, Any] | None]:
    """Vrátí (doba_s, status, raw_body, parsed_json_nebo_None)."""
    url = f"{BASE_URL}{path}"
    headers = {**_common_headers()}
    data = None
    if json_body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(json_body).encode("utf-8")
    if bearer:
        headers["Authorization"] = f"Bearer {bearer}"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout_s, context=_ssl_context()) as resp:
            elapsed = time.perf_counter() - start
            raw = resp.read().decode("utf-8", errors="replace")
            status = resp.status
    except urllib.error.HTTPError as err:
        elapsed = time.perf_counter() - start
        status = err.code
        raw = err.read().decode("utf-8", errors="replace")
    except TimeoutError:
        elapsed = time.perf_counter() - start
        _LOGGER.warning(
            "%s %s -> timeout klienta po %.2f s (limit %.0f s)",
            method,
            path,
            elapsed,
            timeout_s,
        )
        raise
    except urllib.error.URLError as err:
        elapsed = time.perf_counter() - start
        if _is_timeout_error(err):
            _LOGGER.warning(
                "%s %s -> timeout klienta po %.2f s (limit %.0f s)",
                method,
                path,
                elapsed,
                timeout_s,
            )
            raise
        _LOGGER.error("Síťová chyba %s %s po %.2f s: %s", method, path, elapsed, err.reason)
        raise

    parsed: dict[str, Any] | None = None
    if raw.strip().startswith("{"):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            pass

    _log_http_response(method, path, status, elapsed, raw, parsed)
    return elapsed, status, raw, parsed


def _load_token_cache() -> dict[str, Any] | None:
    if not TOKEN_CACHE_FILE.is_file():
        return None
    try:
        with TOKEN_CACHE_FILE.open(encoding="utf-8") as f:
            data = json.load(f)
        if not data.get("access_token"):
            return None
        return data
    except (OSError, json.JSONDecodeError) as exc:
        _LOGGER.warning("Nepodařilo se načíst cache tokenu %s: %s", TOKEN_CACHE_FILE, exc)
        return None


def _save_token_cache(access_token: str, expires_in: int = 3600) -> None:
    payload = {
        "access_token": access_token,
        "timestamp_ms": int(time.time() * 1000),
        "expires_in": expires_in,
    }
    try:
        with TOKEN_CACHE_FILE.open("w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        _LOGGER.info("Bearer uložen do %s", TOKEN_CACHE_FILE)
    except OSError as exc:
        _LOGGER.warning("Nepodařilo se uložit token: %s", exc)


def _cache_still_valid(cache: dict[str, Any], skew_ms: int = 120_000) -> bool:
    ts = int(cache.get("timestamp_ms", 0))
    exp = int(cache.get("expires_in", 3600))
    return ts + exp * 1000 > int(time.time() * 1000) + skew_ms


def _token_works(bearer: str, read_timeout: float) -> bool:
    _, status, _, parsed = _http_request(
        "GET", "/user-management/profile", bearer=bearer, timeout_s=read_timeout
    )
    if status == 200 and parsed and parsed.get("data", {}).get("user"):
        user = parsed["data"]["user"]
        _LOGGER.info("Profil OK: id=%s email=%s", user.get("id"), user.get("email"))
        return True
    _LOGGER.warning("Uložený token neplatný (HTTP %s)", status)
    return False


def login(email: str, password: str, read_timeout: float) -> str:
    _, status, _, parsed = _http_request(
        "POST",
        "/auth/login",
        json_body={"email": email, "password": password},
        timeout_s=read_timeout,
    )
    if status != 200 or not parsed:
        raise RuntimeError(f"Přihlášení selhalo, HTTP {status}")
    token = parsed.get("data", {}).get("accessToken")
    if not token:
        raise RuntimeError(f"Přihlášení bez accessToken: {parsed}")
    _save_token_cache(token)
    return token


def ensure_bearer(email: str, password: str, read_timeout: float) -> str:
    cache = _load_token_cache()
    if cache and _cache_still_valid(cache):
        bearer = str(cache["access_token"])
        _LOGGER.info("Zkouším uložený bearer z cache")
        if _token_works(bearer, read_timeout):
            return bearer
    _LOGGER.info("Nové přihlášení")
    return login(email, password, read_timeout)


def fetch_owned_spas(bearer: str, read_timeout: float) -> list[dict[str, Any]]:
    _, status, _, parsed = _http_request(
        "GET", "/spas/owned", bearer=bearer, timeout_s=read_timeout
    )
    if status != 200 or not parsed:
        raise RuntimeError(f"spas/owned selhalo, HTTP {status}")
    spas = parsed.get("data", {}).get("spas") or []
    _LOGGER.info("Počet van: %s", len(spas))
    return spas


def fetch_dashboard(bearer: str, spa_id: str, read_timeout: float) -> dict[str, Any]:
    _, status, _, parsed = _http_request(
        "GET",
        f"/spas/{spa_id}/dashboard",
        bearer=bearer,
        timeout_s=read_timeout,
    )
    if status != 200 or not parsed:
        raise RuntimeError(f"dashboard selhal, HTTP {status}")
    data = parsed.get("data")
    if not data:
        raise RuntimeError("dashboard bez data")
    return data


def _find_first_light(dashboard: dict[str, Any]) -> dict[str, Any] | None:
    for comp in dashboard.get("components") or []:
        if comp.get("componentType") == "LIGHT":
            return comp
    return None


def _light_value(dashboard: dict[str, Any], port: Any) -> str | None:
    for comp in dashboard.get("components") or []:
        if comp.get("componentType") == "LIGHT" and comp.get("port") == port:
            return comp.get("value")
    return None


def _pick_on_state(light: dict[str, Any]) -> str:
    values = light.get("availableValues") or []
    for candidate in ("HIGH", "ON", "HI"):
        if candidate in values:
            return candidate
    for v in values:
        if v != "OFF":
            return str(v)
    return "HIGH"


def post_component_state(
    bearer: str,
    payload: dict[str, Any],
    command_timeout_s: float,
) -> PostOutcome:
    _LOGGER.info("Odesílám příkaz: %s", json.dumps(payload, ensure_ascii=False))
    start = time.perf_counter()
    try:
        elapsed, status, raw, _ = _http_request(
            "POST",
            ENDPOINT_COMPONENT_STATE,
            bearer=bearer,
            json_body=payload,
            timeout_s=command_timeout_s,
        )
        return PostOutcome(elapsed, status, raw, timed_out=False)
    except (urllib.error.URLError, TimeoutError):
        elapsed = time.perf_counter() - start
        return PostOutcome(elapsed, None, "", timed_out=True)


def post_and_refresh_like_ha(
    bearer: str,
    spa_id: str,
    payload: dict[str, Any],
    *,
    command_timeout_s: float,
    read_timeout_s: float,
    post_refresh_sleep_s: float,
    target_state: str,
) -> dict[str, Any] | None:
    """Stejná logika jako ControlMySpa._postAndRefresh (+ logy entit při None)."""
    outcome = post_component_state(bearer, payload, command_timeout_s)

    if outcome.timed_out:
        _LOGGER.warning(
            "Command %s: timeout klienta (~%.0fs); odpověď nepřišla včas, příkaz může být "
            "na backendu rozpracovaný. Data: %s",
            ENDPOINT_COMPONENT_STATE,
            command_timeout_s,
            payload,
        )
        _LOGGER.warning(
            "HA entita by následně logovala: Function setLightState, parameter %s is not supported",
            target_state,
        )
        return None

    if outcome.http_status == 200:
        _LOGGER.info(
            "Command %s: HTTP 200 za %.2f s — čekám %.0f s před refresh dashboardu (jako HA)",
            ENDPOINT_COMPONENT_STATE,
            outcome.elapsed_s,
            post_refresh_sleep_s,
        )
        time.sleep(post_refresh_sleep_s)
        return fetch_dashboard(bearer, spa_id, read_timeout_s)

    if outcome.http_status == 504:
        _LOGGER.warning(
            "Command %s: HTTP 504 (gateway timeout); příkaz může být na vaně stejně zpracovaný — "
            "ověř stav refresh dashboardu, neposílej hned znovu. Data: %s",
            ENDPOINT_COMPONENT_STATE,
            payload,
        )
    else:
        _LOGGER.error(
            "Command %s: HTTP %s: %s Data: %s",
            ENDPOINT_COMPONENT_STATE,
            outcome.http_status,
            _truncate_body(outcome.raw_body),
            payload,
        )
    _LOGGER.warning(
        "HA entita by následně logovala: Function setLightState, parameter %s is not supported",
        target_state,
    )
    return None


def post_fire_and_forget(
    payload: dict[str, Any],
    *,
    bearer: str,
    command_timeout_s: float,
    label: str,
) -> PostOutcome:
    """
    Odešle POST a přestane čekat po timeoutu — jako web v DevTools (pending),
    jen klient spojení po X s zavře; server může dál zpracovávat.
    """
    outcome = post_component_state(bearer, payload, command_timeout_s)
    if outcome.timed_out:
        _LOGGER.warning(
            "[%s] POST %s: klient přestal čekat po %.2f s (limit %.0f s) — příkaz může běžet dál na cloudu",
            label,
            ENDPOINT_COMPONENT_STATE,
            outcome.elapsed_s,
            command_timeout_s,
        )
    elif outcome.http_status == 200:
        _LOGGER.info(
            "[%s] POST OK za %.2f s (nepoužívám tělo odpovědi pro UI, ověřím GET dashboard)",
            label,
            outcome.elapsed_s,
        )
    elif outcome.http_status == 504:
        _LOGGER.warning(
            "[%s] POST HTTP 504 za %.2f s — typické u visícího backendu; stav z GET",
            label,
            outcome.elapsed_s,
        )
    else:
        _LOGGER.warning(
            "[%s] POST HTTP %s za %.2f s — stejně ověřím stav GET pollem",
            label,
            outcome.http_status,
            outcome.elapsed_s,
        )
    return outcome


def poll_light_until(
    bearer: str,
    spa_id: str,
    port: Any,
    *,
    read_timeout_s: float,
    expected: str,
    baseline: str | None,
    poll_interval_s: float,
    poll_duration_s: float,
    label: str,
    poll_immediately: bool = False,
    poll_initial_delay_s: float = COMMAND_POLL_INITIAL_DELAY,
) -> float | None:
    """Poll dashboardu — kdy se LIGHT poprvé změní / dosáhne očekávaného stavu.

    Vrací sekundy do dosažení expected, nebo None.
    """
    _LOGGER.info(
        "Poll %s: každých %.0f s po %.0f s (očekávám %s, výchozí %s)",
        label,
        poll_interval_s,
        poll_duration_s,
        expected,
        baseline,
    )
    deadline = time.monotonic() + poll_duration_s
    first_change_at: float | None = None
    first_expected_at: float | None = None
    t0 = time.monotonic()
    first_sleep = (
        poll_initial_delay_s if poll_immediately else poll_interval_s
    )

    while time.monotonic() < deadline:
        if first_sleep > 0:
            time.sleep(first_sleep)
        first_sleep = poll_interval_s
        elapsed_poll = time.monotonic() - t0
        try:
            dash = fetch_dashboard(bearer, spa_id, read_timeout_s)
        except RuntimeError as exc:
            _LOGGER.warning("Poll %s: dashboard selhal po %.1f s: %s", label, elapsed_poll, exc)
            continue
        value = _light_value(dash, port)
        _LOGGER.info("Poll %s +%.1f s: LIGHT=%s", label, elapsed_poll, value)
        if baseline is not None and value != baseline and first_change_at is None:
            first_change_at = elapsed_poll
            _LOGGER.info(
                "Poll %s: první změna oproti výchozímu %s -> %s v +%.1f s",
                label,
                baseline,
                value,
                elapsed_poll,
            )
        if value == expected and first_expected_at is None:
            first_expected_at = elapsed_poll
            _LOGGER.info(
                "Poll %s: dosaženo očekávaného %s v +%.1f s",
                label,
                expected,
                elapsed_poll,
            )
            break

    if first_expected_at is None:
        _LOGGER.warning(
            "Poll %s: za %.0f s se LIGHT nedostal na %s (první změna: %s)",
            label,
            poll_duration_s,
            expected,
            f"+{first_change_at:.1f} s" if first_change_at is not None else "žádná",
        )
    return first_expected_at


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Test světla (LIGHT) — chování jako HA + diagnostický poll"
    )
    parser.add_argument("--email", default=os.environ.get("CONTROLMYSPA_EMAIL", ""))
    parser.add_argument("--password", default=os.environ.get("CONTROLMYSPA_PASSWORD", ""))
    parser.add_argument(
        "--command-timeout",
        type=float,
        default=float(os.environ.get("CONTROLMYSPA_COMMAND_TIMEOUT", COMMAND_POST_TIMEOUT)),
        help="Timeout POST (default z const.COMMAND_POST_TIMEOUT)",
    )
    parser.add_argument(
        "--read-timeout",
        type=float,
        default=float(os.environ.get("CONTROLMYSPA_READ_TIMEOUT", COMMAND_READ_TIMEOUT)),
        help="Timeout GET (default z const.COMMAND_READ_TIMEOUT)",
    )
    parser.add_argument(
        "--post-refresh-sleep",
        type=float,
        default=float(
            os.environ.get("CONTROLMYSPA_POST_REFRESH_SLEEP", COMMAND_POLL_INITIAL_DELAY)
        ),
        help="Legacy HA: sleep po HTTP 200 před GET (default COMMAND_POLL_INITIAL_DELAY)",
    )
    parser.add_argument(
        "--poll-initial-delay",
        type=float,
        default=float(
            os.environ.get("CONTROLMYSPA_POLL_INITIAL_DELAY", COMMAND_POLL_INITIAL_DELAY)
        ),
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=float(os.environ.get("CONTROLMYSPA_POLL_INTERVAL", COMMAND_POLL_INTERVAL)),
    )
    parser.add_argument(
        "--poll-duration",
        type=float,
        default=float(os.environ.get("CONTROLMYSPA_POLL_DURATION", COMMAND_POLL_MAX)),
    )
    parser.add_argument(
        "--wait",
        type=float,
        default=WAIT_BETWEEN_COMMANDS_S,
        help="Čekání před odesláním každého příkazu",
    )
    parser.add_argument(
        "--strategy",
        choices=("ha", "poll"),
        default=os.environ.get("CONTROLMYSPA_STRATEGY", "ha"),
        help="ha = jako dnešní integrace; poll = krátký POST + GET polling (navrhovaný fix)",
    )
    parser.add_argument(
        "--steps",
        choices=("both", "zap", "vyp"),
        default="both",
        help="Spustit jen ZAP, jen VYP, nebo obojí (default)",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    if args.strategy == "ha":
        _LOGGER.info(
            "Strategie HA: POST timeout=%.0fs, GET=%.0fs, po HTTP 200 sleep=%.0fs, pak poll",
            args.command_timeout,
            args.read_timeout,
            args.post_refresh_sleep,
        )
    else:
        _LOGGER.info(
            "Strategie poll: POST max %.0fs, první GET po %.0fs, pak každých %.0fs až %.0fs",
            args.command_timeout,
            args.poll_initial_delay,
            args.poll_interval,
            args.poll_duration,
        )

    if not args.email or not args.password:
        _LOGGER.error(
            "Chybí přihlašovací údaje — nastav CONTROLMYSPA_EMAIL a CONTROLMYSPA_PASSWORD "
            "nebo --email / --password"
        )
        return 1

    try:
        bearer = ensure_bearer(args.email, args.password, args.read_timeout)
        spas = fetch_owned_spas(bearer, args.read_timeout)
        if not spas:
            _LOGGER.error("Žádná spa v účtu")
            return 1

        spa = spas[0]
        spa_id = spa.get("_id") or spa.get("id")
        if not spa_id:
            _LOGGER.error("První spa nemá id: %s", spa)
            return 1
        spa_id_str = str(spa_id)
        _LOGGER.info(
            "První spa: id=%s serial=%s nickname=%s",
            spa_id,
            spa.get("serialNumber"),
            spa.get("nickname"),
        )

        dashboard = fetch_dashboard(bearer, spa_id_str, args.read_timeout)
        light = _find_first_light(dashboard)
        if not light:
            _LOGGER.error("Na dashboardu není komponenta LIGHT")
            _LOGGER.info(
                "Dostupné typy: %s",
                sorted({c.get("componentType") for c in (dashboard.get("components") or [])}),
            )
            return 1

        port = light.get("port")
        if port is None:
            _LOGGER.error("Světlo bez portu: %s", light)
            return 1
        device_number = int(port)
        values = light.get("availableValues") or []
        on_state = _pick_on_state(light)
        off_state = "OFF" if "OFF" in values else on_state
        if off_state == on_state:
            _LOGGER.warning("Světlo nemá OFF v availableValues, vypnutí může selhat")

        baseline = light.get("value")
        _LOGGER.info(
            "Světlo port=%s aktuálně=%s zapneme=%s vypneme=%s available=%s",
            device_number,
            baseline,
            on_state,
            off_state,
            values,
        )

        def make_payload(state: str) -> dict[str, Any]:
            return {
                "state": state,
                "spaId": spa_id_str,
                "via": "MOBILE",
                "componentType": "light",
                "deviceNumber": device_number,
            }

        steps_plan: list[tuple[str, str]] = []
        if args.steps in ("both", "zap"):
            steps_plan.append(("ZAP", on_state))
        if args.steps in ("both", "vyp"):
            steps_plan.append(("VYP", off_state))

        for step_label, target in steps_plan:
            _LOGGER.info("--- %s (%s) ---", step_label, target)
            _LOGGER.info("Čekám %.0f s před příkazem…", args.wait)
            time.sleep(args.wait)

            before = baseline if step_label == "ZAP" else _light_value(
                fetch_dashboard(bearer, spa_id_str, args.read_timeout), port
            )

            if args.strategy == "ha":
                refreshed = post_and_refresh_like_ha(
                    bearer,
                    spa_id_str,
                    make_payload(target),
                    command_timeout_s=args.command_timeout,
                    read_timeout_s=args.read_timeout,
                    post_refresh_sleep_s=args.post_refresh_sleep,
                    target_state=target,
                )
                if refreshed is not None:
                    _LOGGER.info(
                        "HA refresh po příkazu %s: LIGHT=%s",
                        step_label,
                        _light_value(refreshed, port),
                    )
                else:
                    _LOGGER.info("HA refresh po příkazu %s: _postAndRefresh -> None", step_label)
                poll_immediately = False
            else:
                post_fire_and_forget(
                    make_payload(target),
                    bearer=bearer,
                    command_timeout_s=args.command_timeout,
                    label=step_label,
                )
                poll_immediately = True

            reached = poll_light_until(
                bearer,
                spa_id_str,
                port,
                read_timeout_s=args.read_timeout,
                expected=target,
                baseline=before,
                poll_interval_s=args.poll_interval,
                poll_duration_s=args.poll_duration,
                label=step_label,
                poll_immediately=poll_immediately,
                poll_initial_delay_s=args.poll_initial_delay,
            )
            if reached is not None:
                _LOGGER.info(
                    "Shrnutí %s: cílový stav %s na dashboardu po +%.1f s od začátku pollu",
                    step_label,
                    target,
                    reached,
                )

        _LOGGER.info("Hotovo")
        return 0
    except Exception:
        _LOGGER.exception("Test spadl")
        return 1


if __name__ == "__main__":
    sys.exit(main())