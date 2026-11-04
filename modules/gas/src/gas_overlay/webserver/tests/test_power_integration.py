import importlib
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


WEB_SERVER_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_SERVER_DIR))

import power_integration  # noqa: E402


class GasPowerIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.power_integration = importlib.reload(power_integration)

    def test_telemetry_payload_uses_configured_gas_status_provider(self):
        self.power_integration.configure_power_integration(
            status_provider=lambda: ("ONLINE", 100.0, False),
        )

        payload = self.power_integration.build_power_telemetry_payload()

        self.assertEqual(payload["method"], "currentData")
        self.assertEqual(payload["params"]["gas0/Status"], "ONLINE")
        self.assertEqual(payload["params"]["gas0/AvailablePowerKw"], 100.0)
        self.assertFalse(payload["params"]["gas0/Faulted"])
        self.assertIn("gas0/LastUpdateTs", payload["params"])

    def test_pending_dispatch_accepts_then_applies_when_gas_has_capacity(self):
        self.power_integration.configure_power_integration(
            status_provider=lambda: ("ONLINE", 100.0, False),
        )
        ack_statuses = []

        def fake_dispatch_ack(dispatch_request_id, status):
            ack_statuses.append((dispatch_request_id, status))
            return {"acknowledged": True, "ack_status": status}

        channels = {
            "DispatchRequestId": "dispatch-1",
            "GasRequestedPowerKw": 80,
            "GasDispatchAckState": "PENDING",
        }

        with patch.object(self.power_integration, "POWER_INTEGRATION_ENABLED", True):
            with patch.object(self.power_integration, "send_dispatch_ack", fake_dispatch_ack):
                result = self.power_integration.handle_power_dispatch_if_needed(channels)

        self.assertTrue(result["ok"])
        self.assertEqual(result["selectedStatus"], "ACCEPTED")
        self.assertEqual(
            ack_statuses,
            [("dispatch-1", "ACCEPTED"), ("dispatch-1", "APPLIED")],
        )

    def test_pending_dispatch_rejects_when_requested_power_exceeds_capacity(self):
        self.power_integration.configure_power_integration(
            status_provider=lambda: ("DEGRADED", 50.0, False),
        )
        ack_statuses = []

        def fake_dispatch_ack(dispatch_request_id, status):
            ack_statuses.append((dispatch_request_id, status))
            return {"acknowledged": True, "ack_status": status}

        channels = {
            "DispatchRequestId": "dispatch-2",
            "GasRequestedPowerKw": 80,
            "GasDispatchAckState": "PENDING",
        }

        with patch.object(self.power_integration, "POWER_INTEGRATION_ENABLED", True):
            with patch.object(self.power_integration, "send_dispatch_ack", fake_dispatch_ack):
                result = self.power_integration.handle_power_dispatch_if_needed(channels)

        self.assertTrue(result["ok"])
        self.assertEqual(result["selectedStatus"], "REJECTED")
        self.assertEqual(ack_statuses, [("dispatch-2", "REJECTED")])


if __name__ == "__main__":
    unittest.main()
