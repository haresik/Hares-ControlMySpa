"""Offline regression tests for jet pump command verification."""

import importlib.util
import unittest
from pathlib import Path

path = (
    Path(__file__).resolve().parents[1]
    / "custom_components/control_my_spa/command_verify.py"
)

spec = importlib.util.spec_from_file_location("command_verify", path)
verify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify)


class PumpVerificationTests(unittest.TestCase):

    def setUp(self):
        self.payload = {
            "componentType": "jet",
            "deviceNumber": 0,
            "state": "OFF",
        }

    def dashboard(self, value, speeds=None, port="0", kind="PUMP"):
        return {
            "isOnline": True,
            "panelLock": False,
            "components": [{
                "componentType": kind,
                "port": port,
                "value": value,
                "availableValues": (
                    ["OFF", "LOW", "HIGH"]
                    if speeds is None else speeds
                ),
            }]
        }

    def test_normal_off(self):
        self.assertTrue(verify.verify_jet_high_speed_off(
            self.dashboard("OFF"), self.payload))

    def test_low_circulation(self):
        self.assertTrue(verify.verify_jet_high_speed_off(
            self.dashboard("LOW"), self.payload))

    def test_high_still_running(self):
        self.assertFalse(verify.verify_jet_high_speed_off(
            self.dashboard("HIGH"), self.payload))

    def test_explicit_off_remains_strict(self):
        self.assertFalse(verify.verify_component_state(
            self.dashboard("LOW"), self.payload))

    def test_wrong_port(self):
        self.assertFalse(verify.verify_jet_high_speed_off(
            self.dashboard("LOW", port="1"), self.payload))

    def test_wrong_component(self):
        self.assertFalse(verify.verify_jet_high_speed_off(
            self.dashboard("LOW", kind="LIGHT"), self.payload))

    def test_single_speed(self):
        self.assertFalse(verify.verify_jet_high_speed_off(
            self.dashboard("LOW", ["OFF", "HIGH"]), self.payload))

    def test_low_only_pump(self):
        self.assertFalse(verify.verify_jet_high_speed_off(
            self.dashboard("LOW", ["OFF", "LOW"]), self.payload))

    def test_three_speed_pump(self):
        self.assertFalse(verify.verify_jet_high_speed_off(
            self.dashboard("LOW", ["OFF", "LOW", "MED", "HIGH"]),
            self.payload))

    def test_missing_component(self):
        self.assertFalse(verify.verify_jet_high_speed_off(
            {"components": []}, self.payload))

    def test_missing_speed_metadata(self):
        self.assertFalse(verify.verify_jet_high_speed_off(
            self.dashboard("LOW", []), self.payload))

    def test_high_command_remains_strict(self):
        payload = dict(self.payload, state="HIGH")
        self.assertFalse(verify.verify_jet_high_speed_off(
            self.dashboard("LOW"), payload))

    def test_missing_port(self):
        payload = dict(self.payload)
        del payload["deviceNumber"]
        self.assertFalse(verify.verify_jet_high_speed_off(
            self.dashboard("LOW"), payload))


    def test_offline_spa(self):
        state = self.dashboard("LOW")
        state["isOnline"] = False
        self.assertFalse(verify.verify_jet_high_speed_off(
            state, self.payload))

    def test_locked_panel(self):
        state = self.dashboard("LOW")
        state["panelLock"] = True
        self.assertFalse(verify.verify_jet_high_speed_off(
            state, self.payload))

    def test_second_pump_low(self):
        payload = dict(self.payload, deviceNumber=1)
        self.assertFalse(verify.verify_jet_high_speed_off(
            self.dashboard("LOW", port="1"), payload))

    def test_second_pump_exact_off(self):
        payload = dict(self.payload, deviceNumber=1)
        self.assertTrue(verify.verify_jet_high_speed_off(
            self.dashboard("OFF", port="1"), payload))

    def test_missing_port_exact_off(self):
        payload = dict(self.payload)
        del payload["deviceNumber"]
        self.assertFalse(verify.verify_jet_high_speed_off(
            self.dashboard("OFF"), payload))

    def test_malformed_speed_metadata(self):
        self.assertFalse(verify.verify_jet_high_speed_off(
            self.dashboard("LOW", "OFF LOW HIGH"), self.payload))

    def test_missing_online_metadata(self):
        state = self.dashboard("LOW")
        del state["isOnline"]
        self.assertFalse(verify.verify_jet_high_speed_off(
            state, self.payload))

    def test_missing_panel_metadata(self):
        state = self.dashboard("LOW")
        del state["panelLock"]
        self.assertFalse(verify.verify_jet_high_speed_off(
            state, self.payload))


if __name__ == "__main__":
    unittest.main(verbosity=2)
