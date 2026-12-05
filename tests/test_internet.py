import json
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "team-kit/agent-example"))
from internet import internet_events, unpaid_fee


class InternetTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.profile = json.loads((HERE / "fixtures/internet_fee_unpaid.json").read_text())

    async def test_status_before_profile_and_exact_amount(self):
        stand = AsyncMock(return_value=self.profile)
        events = internet_events("Bearer local-fixture", stand)
        self.assertEqual((await anext(events))["type"], "status")
        stand.assert_not_awaited()
        reply = await anext(events)
        stand.assert_awaited_once_with("GET", "/profile", "Bearer local-fixture")
        self.assertIn("190,01 ₽", reply["text"])
        self.assertEqual(reply["buttons"][0]["amount"], 190.01)
        self.assertEqual(reply["buttons"][0]["kind"], "topup")

    def test_fee_status_required(self):
        del self.profile["roaming"]["status_id"]
        self.assertIsNone(unpaid_fee(self.profile))

    def test_higher_priority_conditions(self):
        self.profile["regional_restriction"] = True
        self.assertIsNone(unpaid_fee(self.profile))
        self.profile["regional_restriction"] = False
        self.profile["billing"]["services"]["ownTariffService"].append({"id": 2208})
        self.assertIsNone(unpaid_fee(self.profile))

    def test_topup_above_limit(self):
        self.profile["payment_limit"]["left_rub"] = "190"
        self.assertEqual(unpaid_fee(self.profile)["buttons"][0]["kind"], "handoff")
