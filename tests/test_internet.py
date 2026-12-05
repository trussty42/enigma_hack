import json
from pathlib import Path
import unittest
from agent.rules.internet import diagnose_internet, diagnose_profile

HERE = Path(__file__).resolve().parent


class InternetTests(unittest.TestCase):
    def setUp(self):
        self.profile = json.loads((HERE / "fixtures/internet_fee_unpaid.json").read_text(encoding="utf-8"))

    def test_exact_amount(self):
        reply = diagnose_internet(self.profile)
        self.assertIn("190,01 ₽", reply.template_text)
        self.assertEqual(reply.buttons[0]["amount"], 190.01)
        self.assertEqual(reply.buttons[0]["kind"], "topup")

    def test_fee_status_required(self):
        del self.profile["roaming"]["status_id"]
        self.assertIn("Пакет интернета исчерпан", diagnose_internet(self.profile).template_text)

    def test_higher_priority_conditions(self):
        self.profile["regional_restriction"] = True
        self.assertEqual(diagnose_profile(self.profile).topic, "regional")
        self.profile["regional_restriction"] = False
        self.profile["billing"]["services"]["ownTariffService"].append({"id": 2208})
        self.assertEqual(diagnose_profile(self.profile).topic, "cooling")

    def test_topup_above_limit(self):
        self.profile["payment_limit"]["left_rub"] = "190"
        self.assertEqual(diagnose_profile(self.profile).buttons[0]["kind"], "handoff")

    def test_exhausted_package_uses_only_available_offers(self):
        profile = json.loads((HERE / "fixtures/internet_exhausted.json").read_text(encoding="utf-8"))
        reply = diagnose_internet(profile)
        self.assertIn("12.12.2026", reply.template_text)
        self.assertEqual([b["service_id"] for b in reply.buttons], [1249, 1740])
        self.assertIn("230", reply.buttons[1]["label"])
        profile["available_services"][1]["can_activate"] = False
        self.assertEqual([b["service_id"] for b in diagnose_internet(profile).buttons], [1249])
        profile["billing"]["resourcePack"].append({"unit_name": "Гб", "volume": "1"})
        self.assertEqual(diagnose_internet(profile).buttons[0]["amount"], 35.40)

    def test_negative_balance(self):
        profile = json.loads((HERE / "fixtures/internet_negative_balance.json").read_text(encoding="utf-8"))
        reply = diagnose_internet(profile)
        self.assertIn("35,40 ₽", reply.template_text)
        self.assertEqual(reply.buttons[0]["amount"], 35.40)
        profile["payment_limit"]["left_rub"] = "35.39"
        self.assertEqual(diagnose_internet(profile).buttons[0]["kind"], "handoff")
        profile["billing"]["balance"] = [{"sum": "0"}]
        self.assertEqual(diagnose_profile(profile).topic, "apn")

    def test_blocked_cooling_service_and_missing_restriction(self):
        del self.profile["regional_restriction"]
        self.profile["billing"]["services"]["service"].append({"id": 2207, "is_blocked": True})
        self.assertEqual(diagnose_internet(self.profile).buttons[0]["kind"], "topup")
