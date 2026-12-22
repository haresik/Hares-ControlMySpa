#!/usr/bin/env python3
"""
Test produkčního ControlMySpa klienta (aiohttp + POST/poll) proti cloudu.

Vyžaduje: pip install aiohttp aiofiles

  set CONTROLMYSPA_EMAIL=...
  set CONTROLMYSPA_PASSWORD=...
  python scripts/test_control_my_spa_client.py --steps both
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import time
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
_PKG_DIR = _REPO / "custom_components" / "control_my_spa"
_PKG = "control_my_spa"


def _load_control_my_spa():
    """Načte ControlMySpa bez homeassistant __init__.py (voluptuous)."""
    import importlib.util
    import types

    if _PKG not in sys.modules:
        pkg = types.ModuleType(_PKG)
        pkg.__path__ = [str(_PKG_DIR)]
        sys.modules[_PKG] = pkg

    def load(name: str, filename: str):
        full = f"{_PKG}.{name}"
        if full in sys.modules:
            return sys.modules[full]
        spec = importlib.util.spec_from_file_location(full, _PKG_DIR / filename)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Nelze načíst {filename}")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[full] = mod
        spec.loader.exec_module(mod)
        return mod

    load("const", "const.py")
    load("command_verify", "command_verify.py")
    load("test_simulator", "test_simulator.py")
    cms = load("ControlMySpa", "ControlMySpa.py")
    return cms.ControlMySpa, sys.modules[f"{_PKG}.const"].COMMAND_POLL_MAX


def _ensure_deps() -> bool:
    missing = []
    for pkg in ("aiohttp", "aiofiles"):
        try:
            __import__(pkg)
        except ImportError:
            missing.append(pkg)
    if missing:
        print(
            "Chybí balíčky pro tento test (HA je nepotřebuješ):\n"
            f"  pip install {' '.join(missing)}\n"
            "Nebo testuj přímo v HA po reload integrace; urllib test:\n"
            "  python scripts\\test_blower_commands.py"
        )
        return False
    return True


_LOGGER = logging.getLogger("test_control_my_spa_client")
WAIT_S = 10


def _light_value(state, port) -> str | None:
    if not state:
        return None
    for comp in state.get("components") or []:
        if comp.get("componentType") == "LIGHT" and comp.get("port") == port:
            return comp.get("value")
    return None


async def run(email: str, password: str, steps: str, client_cls, poll_max: int) -> int:
    client = client_cls(email, password)
    try:
        await client.init_session()
        if not await client.login():
            _LOGGER.error("Login selhal")
            return 1
        spas = await client.getSpaOwner()
        if not spas:
            _LOGGER.error("Žádná spa")
            return 1
        spa = spas[0]
        client.spaId = spa.get("_id") or spa.get("id")
        _LOGGER.info("Spa id=%s", client.spaId)

        dash = await client.getSpa()
        if not dash:
            _LOGGER.error("Dashboard selhal")
            return 1
        light = next(
            (c for c in dash["components"] if c.get("componentType") == "LIGHT"),
            None,
        )
        if not light:
            _LOGGER.error("Žádné LIGHT")
            return 1
        port = int(light["port"])
        on_state = "HIGH" if "HIGH" in light.get("availableValues", []) else "ON"
        off_state = "OFF"

        plan = []
        if steps in ("both", "zap"):
            plan.append(("ZAP", on_state))
        if steps in ("both", "vyp"):
            plan.append(("VYP", off_state))

        for label, target in plan:
            _LOGGER.info("--- %s %s ---", label, target)
            _LOGGER.info("Čekám %ss…", WAIT_S)
            await asyncio.sleep(WAIT_S)
            t0 = time.perf_counter()
            result = await client.setLightState(port, target)
            elapsed = time.perf_counter() - t0
            if result is None:
                _LOGGER.warning(
                    "setLightState -> None po %.2fs (poll max %ss)",
                    elapsed,
                    poll_max,
                )
            else:
                _LOGGER.info(
                    "setLightState OK za %.2fs, LIGHT=%s",
                    elapsed,
                    _light_value(result, str(port)),
                )
        return 0
    finally:
        await client.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Test ControlMySpa.setLightState")
    parser.add_argument("--email", default=os.environ.get("CONTROLMYSPA_EMAIL", ""))
    parser.add_argument("--password", default=os.environ.get("CONTROLMYSPA_PASSWORD", ""))
    parser.add_argument("--steps", choices=("both", "zap", "vyp"), default="both")
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    if not args.email or not args.password:
        _LOGGER.error("Chybí CONTROLMYSPA_EMAIL / PASSWORD")
        return 1
    if not _ensure_deps():
        return 1
    client_cls, poll_max = _load_control_my_spa()
    return asyncio.run(run(args.email, args.password, args.steps, client_cls, poll_max))


if __name__ == "__main__":
    sys.exit(main())