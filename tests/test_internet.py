import json
from pathlib import Path
import unittest
from agent.rules.internet import diagnose_internet, unpaid_fee

HERE = Path(__file__).resolve().parent


class InternetTests(unittest.TestCase):
    def setUp(self):
        self.profile = json.loads((HERE / "fixtures/internet_fee_unpaid.json").read_text())

    def test_exact_amount(self):
        reply = diagnose_internet(self.profile)
        self.assertIn("190,01 ₽", reply.template_text)
        self.assertEqual(reply.buttons[0]["amount"], 190.01)
        self.assertEqual(reply.buttons[0]["kind"], "topup")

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
        self.assertEqual(unpaid_fee(self.profile).buttons[0]["kind"], "handoff")
