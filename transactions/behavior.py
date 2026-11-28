"""
Stage 2: Behavioral Context Engine (Real-World Banking Safeguards)

Stage 1 (ml/predictor.py) evaluates single-transaction balance patterns with XGBoost.
Stage 2 checks the sender and receiver's historical behavior in MySQL so the system:
  1. Catches Smurfing (rapid split transfers that avoid draining balance to zero).
  2. Compares spending against the user's personal average baseline.
  3. Distinguishes trusted repeat payees from new accounts / mule collectors.
  4. Avoids false-blocking routine small zero-balance payments to trusted payees.
"""

from datetime import timedelta

from django.db.models import Avg, Count, Sum
from django.utils import timezone

from alerts.models import FraudAlert
from .models import Transaction


def evaluate_behavior(
    sender_id: str,
    receiver_id: str,
    amount: float,
    old_org: float,
    new_org: float,
    ml_score: float,
    now=None,
) -> tuple[float, list[dict]]:
    """
    Evaluate historical banking context using MySQL transaction history.

    Must be called BEFORE saving the current Transaction so queries reflect
    strictly prior behavior. Returns (score_adjustment, list_of_check_dicts).
    """
    now = now or timezone.now()
    ten_mins_ago = now - timedelta(minutes=10)
    last_24h = now - timedelta(hours=24)

    delta = 0.0
    checks = []

    # 1. Velocity / Smurfing Check (rapid bursts in last 10 minutes)
    recent_qs = Transaction.objects.filter(
        sender_id=sender_id,
        timestamp__gte=ten_mins_ago,
    )
    recent_agg = recent_qs.aggregate(cnt=Count("id"), total=Sum("amount"))
    recent_count = recent_agg["cnt"] or 0
    recent_total = float(recent_agg["total"] or 0.0)
    burst_total = recent_total + amount
    velocity_triggered = False

    if recent_count >= 5:
        delta += 92.0
        velocity_triggered = True
        checks.append({
            "check": "Velocity / Bot Burst Check",
            "detail": f"{recent_count} prior transactions in last 10 mins (burst total ₹{burst_total:,.0f})",
            "impact": 92,
            "status": "risk",
        })
    elif recent_count >= 2 and burst_total >= 40000:
        delta += 92.0
        velocity_triggered = True
        checks.append({
            "check": "Split Transfer Burst (Smurfing)",
            "detail": f"{recent_count + 1} rapid transfers in 10 mins totaling ₹{burst_total:,.0f}",
            "impact": 92,
            "status": "risk",
        })
    else:
        checks.append({
            "check": "Velocity Check (10-min Window)",
            "detail": f"Normal transfer pace ({recent_count} prior in last 10 mins)",
            "impact": 0,
            "status": "neutral",
        })

    # 2. Personal Spending Baseline (average safe spend spike)
    # Prefer established history (>24h old) so rapid same-day bursts cannot
    # artificially inflate the user's normal average mid-attack.
    safe_sender_qs = Transaction.objects.filter(sender_id=sender_id, is_fraud=False)
    established_qs = safe_sender_qs.filter(timestamp__lt=last_24h)
    baseline_qs = established_qs if established_qs.count() >= 3 else safe_sender_qs
    hist_agg = baseline_qs.aggregate(cnt=Count("id"), avg=Avg("amount"))
    history_count = hist_agg["cnt"] or 0
    avg_amount = float(hist_agg["avg"] or 0.0)

    if history_count >= 3:
        baseline = max(avg_amount, 500.0)
        spike_ratio = amount / baseline
        if spike_ratio >= 5.0 and amount >= 10000:
            delta += 25.0
            checks.append({
                "check": "Personal Spending Spike",
                "detail": f"₹{amount:,.0f} is {spike_ratio:.1f}x above user's ₹{avg_amount:,.0f} normal average",
                "impact": 25,
                "status": "risk",
            })
        else:
            checks.append({
                "check": "Personal Spending Baseline",
                "detail": f"Consistent with user's ₹{avg_amount:,.0f} average ({history_count} prior safe txns)",
                "impact": 0,
                "status": "safe",
            })
    else:
        checks.append({
            "check": "Personal Spending Baseline",
            "detail": f"Limited history ({history_count} prior safe txns — Cold Start mode)",
            "impact": 0,
            "status": "neutral",
        })

    # 3. Trusted Payee vs First-Time Receiver & Mule Collector Check
    # Only count payments older than 24h as an established trusted payee so
    # rapid same-day attack bursts cannot falsely build "trust".
    established_paid_count = safe_sender_qs.filter(
        receiver_id=receiver_id,
        timestamp__lt=last_24h,
    ).count()
    receiver_flagged = (
        FraudAlert.objects.filter(transaction__receiver_id=receiver_id)
        .exclude(status="dismissed")
        .exists()
    )
    prior_senders_24h = (
        Transaction.objects.filter(receiver_id=receiver_id, timestamp__gte=last_24h)
        .exclude(sender_id=sender_id)
        .values("sender_id")
        .distinct()
        .count()
    )
    distinct_senders_24h = prior_senders_24h + 1

    if receiver_flagged:
        delta += 35.0
        checks.append({
            "check": "Flagged Receiver History",
            "detail": f"Receiver {receiver_id} is linked to prior active fraud alerts",
            "impact": 35,
            "status": "risk",
        })
    elif distinct_senders_24h >= 3 and established_paid_count == 0:
        delta += 30.0
        checks.append({
            "check": "Mule Collector Pattern",
            "detail": f"{distinct_senders_24h} distinct senders transferred to {receiver_id} in 24h",
            "impact": 30,
            "status": "risk",
        })
    elif established_paid_count >= 2 and not velocity_triggered:
        delta -= 10.0
        checks.append({
            "check": "Trusted Repeat Payee",
            "detail": f"Sender safely paid {receiver_id} {established_paid_count} times prior to last 24h",
            "impact": -10,
            "status": "safe",
        })
    elif established_paid_count == 0 and amount >= 15000:
        delta += 10.0
        checks.append({
            "check": "First-Time High-Value Receiver",
            "detail": f"No established safe history between sender and {receiver_id}",
            "impact": 10,
            "status": "risk",
        })
    else:
        checks.append({
            "check": "Receiver Verification",
            "detail": f"{established_paid_count} established safe transfers to {receiver_id}",
            "impact": 0,
            "status": "neutral",
        })

    # 4. Zero-Balance / Low-Balance Routine Habit Safeguard
    # Prevents false blocks when regular small-balance users empty their account
    # legitimately to a known repeat payee (e.g. student/zero-balance accounts).
    sender_has_active_fraud = (
        FraudAlert.objects.filter(transaction__sender_id=sender_id)
        .exclude(status="dismissed")
        .exists()
    )
    is_ledger_consistent = abs((new_org + amount) - old_org) < 1.0
    if (
        ml_score >= 50
        and is_ledger_consistent
        and history_count >= 3
        and not sender_has_active_fraud
        and established_paid_count >= 2
        and not receiver_flagged
        and not velocity_triggered
        and amount <= max(avg_amount * 2.5, 5000.0)
        and amount <= 15000.0
        and recent_count < 4
    ):
        delta -= 65.0
        checks.append({
            "check": "Zero-Balance Habit Safeguard",
            "detail": "Routine small payment matching personal habit to trusted payee (avoids false alarm)",
            "impact": -65,
            "status": "safe",
        })

    return delta, checks
