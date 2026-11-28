from datetime import timedelta

from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APITestCase

from alerts.models import FraudAlert
from transactions.models import Transaction


class CheckTransactionTests(APITestCase):
    def setUp(self):
        # Runs before every test: create a test user and log in as that user
        user = User.objects.create_user("tester", password="pass12345")
        self.client.force_authenticate(user)

        # A normal transaction we can reuse
        self.normal = {
            "sender_id": "C1",
            "receiver_id": "C2",
            "txn_type": "TRANSFER",
            "amount": 5000,
            "old_balance_org": 80000,
            "new_balance_org": 75000,
            "old_balance_dest": 20000,
            "new_balance_dest": 25000,
        }

    def test_login_is_required(self):
        self.client.force_authenticate(None)  # log out
        response = self.client.post("/api/transactions/", self.normal, format="json")
        self.assertIn(response.status_code, (401, 403))

    def test_negative_balance_is_rejected(self):
        bad = dict(self.normal)
        bad["new_balance_org"] = -1
        response = self.client.post("/api/transactions/", bad, format="json")
        self.assertEqual(response.status_code, 400)

    def test_score_and_reasons_are_returned(self):
        response = self.client.post("/api/transactions/", self.normal, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(0 <= response.data["risk_score"] <= 100)
        self.assertIn("ml_score", response.data)
        self.assertIn("behavior_delta", response.data)
        self.assertIn("behavior_checks", response.data)
        self.assertEqual(len(response.data["explanation"]), 5)

    def test_smurfing_velocity_detection(self):
        """Three rapid split transfers in 10 mins trigger fraud even when balance stays > 0."""
        now = timezone.now()
        for i in range(2):
            Transaction.objects.create(
                sender_id="smurf_sender@upi",
                receiver_id="smurf_mule@upi",
                txn_type="TRANSFER",
                amount=20000,
                old_balance_org=100000 - i * 20000,
                new_balance_org=80000 - i * 20000,
                old_balance_dest=i * 20000,
                new_balance_dest=(i + 1) * 20000,
                timestamp=now - timedelta(minutes=2 - i),
                risk_score=10.0,
                is_fraud=False,
            )

        third_split = {
            "sender_id": "smurf_sender@upi",
            "receiver_id": "smurf_mule@upi",
            "txn_type": "TRANSFER",
            "amount": 20000,
            "old_balance_org": 60000,
            "new_balance_org": 40000,
            "old_balance_dest": 40000,
            "new_balance_dest": 60000,
        }
        response = self.client.post("/api/transactions/", third_split, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertLess(response.data["ml_score"], 50)
        self.assertGreaterEqual(response.data["behavior_delta"], 85)
        self.assertGreaterEqual(response.data["risk_score"], 85)
        self.assertTrue(response.data["is_fraud"])
        alert = FraudAlert.objects.latest("id")
        self.assertTrue(len(alert.behavior_notes) > 0)

    def test_zero_balance_trusted_payee_safeguard(self):
        """Regular small transfer emptying balance to a trusted payee avoids false block."""
        now = timezone.now()
        for days_ago in (10, 7, 4, 2):
            Transaction.objects.create(
                sender_id="student_zero@upi",
                receiver_id="canteen@upi",
                txn_type="TRANSFER",
                amount=3000,
                old_balance_org=15000,
                new_balance_org=12000,
                old_balance_dest=10000,
                new_balance_dest=13000,
                timestamp=now - timedelta(days=days_ago),
                risk_score=0.0,
                is_fraud=False,
            )

        routine_zero_out = {
            "sender_id": "student_zero@upi",
            "receiver_id": "canteen@upi",
            "txn_type": "TRANSFER",
            "amount": 4000,
            "old_balance_org": 4000,
            "new_balance_org": 0,
            "old_balance_dest": 13000,
            "new_balance_dest": 17000,
        }
        response = self.client.post("/api/transactions/", routine_zero_out, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertGreater(response.data["ml_score"], 90)
        self.assertLess(response.data["behavior_delta"], -50)
        self.assertLess(response.data["risk_score"], 50)
        self.assertFalse(response.data["is_fraud"])

    def test_multiple_small_routine_clicks_do_not_trigger_smurfing(self):
        """Three small routine payments in 10 mins to a trusted payee stay safe (<40k burst)."""
        now = timezone.now()
        for days_ago in (10, 7, 4):
            Transaction.objects.create(
                sender_id="repeat_buyer@upi",
                receiver_id="chai_shop@upi",
                txn_type="TRANSFER",
                amount=3000,
                old_balance_org=20000,
                new_balance_org=17000,
                old_balance_dest=5000,
                new_balance_dest=8000,
                timestamp=now - timedelta(days=days_ago),
                risk_score=0.0,
                is_fraud=False,
            )
        for mins_ago in (3, 2, 1):
            Transaction.objects.create(
                sender_id="repeat_buyer@upi",
                receiver_id="chai_shop@upi",
                txn_type="TRANSFER",
                amount=2000,
                old_balance_org=15000,
                new_balance_org=13000,
                old_balance_dest=8000,
                new_balance_dest=10000,
                timestamp=now - timedelta(minutes=mins_ago),
                risk_score=0.0,
                is_fraud=False,
            )

        fourth_small = {
            "sender_id": "repeat_buyer@upi",
            "receiver_id": "chai_shop@upi",
            "txn_type": "TRANSFER",
            "amount": 4000,
            "old_balance_org": 4000,
            "new_balance_org": 0,
            "old_balance_dest": 10000,
            "new_balance_dest": 14000,
        }
        response = self.client.post("/api/transactions/", fourth_small, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertLess(response.data["risk_score"], 50)
        self.assertFalse(response.data["is_fraud"])
