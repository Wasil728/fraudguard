import json
import random
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from alerts.models import FraudAlert, ModelMetric
from core.models import RiskSetting
from ml.predictor import ARTIFACTS, build_features, predict
from transactions.models import Transaction


PERSONA_HISTORY = [
    # Rahul Sharma: regular small transfers to grocery store & ATM cash-outs
    ("rahul_sharma@upi", "grocery_store@upi", "TRANSFER", 1200, 45000, 15000, 12),
    ("rahul_sharma@upi", "grocery_store@upi", "TRANSFER", 2800, 43800, 16200, 9),
    ("rahul_sharma@upi", "grocery_store@upi", "TRANSFER", 3500, 41000, 19000, 6),
    ("rahul_sharma@upi", "grocery_store@upi", "TRANSFER", 4200, 37500, 22500, 3),
    ("rahul_sharma@upi", "sbi_atm_kiosk",     "CASH_OUT", 1500, 55000, 12000, 8),
    ("rahul_sharma@upi", "sbi_atm_kiosk",     "CASH_OUT", 2000, 53500, 10500, 4),
    # Arjun Patel: regular ~Rs 3,000 baseline (used for Smurfing velocity demo)
    ("arjun_patel@upi",  "rent_landlord@upi", "TRANSFER", 2000, 112000, 30000, 11),
    ("arjun_patel@upi",  "rent_landlord@upi", "TRANSFER", 3500, 110000, 32000, 8),
    ("arjun_patel@upi",  "grocery_mart@upi",  "TRANSFER", 2500, 106500, 40000, 5),
    ("arjun_patel@upi",  "electricity@upi",   "TRANSFER", 4000, 104000, 50000, 2),
    # Victim User: normal ~Rs 1,500 habit before sudden drain attack
    ("victim_user@upi",  "grocery_mart@upi",  "TRANSFER",  950, 256000, 18000, 13),
    ("victim_user@upi",  "electricity@upi",   "TRANSFER", 1800, 255050, 25000, 10),
    ("victim_user@upi",  "grocery_mart@upi",  "TRANSFER", 2200, 253250, 18950, 7),
    ("victim_user@upi",  "pharmacy_plus@upi", "TRANSFER", 1400, 251050, 12000, 4),
]


def seed_persona_histories():
    """Ensure demo simulator personas have realistic safe baseline histories."""
    now = timezone.now()
    created = 0
    for sender_id, receiver_id, txn_type, amount, old_org, old_dest, days_ago in PERSONA_HISTORY:
        if Transaction.objects.filter(sender_id=sender_id, receiver_id=receiver_id, is_fraud=False).count() >= 4:
            continue
        # Only add if this specific seeded row isn't already present around that baseline
        if Transaction.objects.filter(sender_id=sender_id, receiver_id=receiver_id, amount=amount, is_fraud=False).exists():
            continue
        new_org = old_org - amount
        new_dest = old_dest - amount if txn_type == "CASH_OUT" else old_dest + amount
        when = now - timedelta(days=days_ago)
        features = build_features(txn_type, amount, old_org, new_org, old_dest, new_dest)
        score, _ = predict(features)
        Transaction.objects.create(
            sender_id=sender_id,
            receiver_id=receiver_id,
            txn_type=txn_type,
            amount=amount,
            old_balance_org=old_org,
            new_balance_org=new_org,
            old_balance_dest=old_dest,
            new_balance_dest=new_dest,
            timestamp=when,
            risk_score=score,
            is_fraud=False,
        )
        created += 1
    return created


class Command(BaseCommand):
    help = "Create demo data and realistic persona histories so charts and behavioral checks work"

    def handle(self, *args, **options):
        # 1. Save the model's test results (precision, recall ...) in the database
        meta = json.loads((ARTIFACTS / "meta.json").read_text())
        m = meta["metrics"]
        ModelMetric.objects.create(
            model_version=meta["version"],
            precision=m["precision"],
            recall=m["recall"],
            f1_score=m["f1"],
            pr_auc=m["pr_auc"],
        )

        # 2. Use the recommended threshold from meta.json
        setting = RiskSetting.get_setting()
        setting.threshold = meta["recommended_threshold"]
        setting.save()

        # 3. Seed realistic safe persona baselines for simulator scenarios
        persona_count = seed_persona_histories()

        # 4. Create 200 demo transactions
        random.seed(7)
        for i in range(200):
            when    = timezone.now() - timedelta(days=random.randint(0, 13))
            balance = random.choice([5000, 20000, 80000, 300000])

            if random.random() < 0.12:
                # fraud-like: the whole balance is sent away
                txn_type = "TRANSFER"
                amount   = balance
                new_org  = 0
                old_dest = 0
                new_dest = 0
            else:
                # normal: a small part of the balance goes to an active account
                txn_type = random.choice(["TRANSFER", "CASH_OUT"])
                amount   = round(balance * random.uniform(0.02, 0.4), 2)
                new_org  = balance - amount
                old_dest = random.choice([10000, 50000, 250000])
                new_dest = old_dest + amount

            features          = build_features(txn_type, amount, balance, new_org, old_dest, new_dest)
            score, reasons    = predict(features)
            is_fraud          = score >= setting.threshold

            txn = Transaction.objects.create(
                sender_id=     "C" + str(random.randint(100000000, 999999999)),
                receiver_id=   "C" + str(random.randint(100000000, 999999999)),
                txn_type=      txn_type,
                amount=        amount,
                old_balance_org=balance,
                new_balance_org=new_org,
                old_balance_dest=old_dest,
                new_balance_dest=new_dest,
                timestamp=     when,
                risk_score=    score,
                is_fraud=      is_fraud,
            )

            if is_fraud:
                FraudAlert.objects.create(
                    transaction=    txn,
                    shap_explanation=reasons,
                    created_at=     when,
                )

        self.stdout.write(f"Demo data created (+{persona_count} persona baseline transactions).")
