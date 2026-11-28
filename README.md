# FraudGuard — Real-Time UPI Fraud Detection System

FraudGuard is a Django, MySQL, and Machine Learning based fraud detection platform using a **2-Stage Hybrid Risk Engine** (XGBoost + TreeSHAP combined with real-time database behavioral context checks) to detect and explain fraudulent UPI transactions in real time.

> 👥 **Team Members:** Please check the [Team Member Onboarding & Setup Guide (TEAM_SETUP_GUIDE.md)](TEAM_SETUP_GUIDE.md) for full setup instructions, Git workflow, and troubleshooting.

---

## ⚙️ Hybrid Detection Architecture

1. **Stage 1 — XGBoost ML Model & TreeSHAP (`ml/predictor.py`):** Evaluates ledger pattern & engineered balance-error clues (`errorBalanceOrig`, `errorBalanceDest`) and generates local TreeSHAP explanations.
2. **Stage 2 — Banking Behavioral Context (`transactions/behavior.py`):** Evaluates historical MySQL patterns for the sender and receiver:
   - **Velocity / Smurfing Check:** Catches rapid split transfers within a 10-minute window.
   - **Personal Spending Baseline:** Flags unusual spend spikes compared to the sender's historical average.
   - **Trusted Payee & Mule Collector Check:** Rewards repeat safe payees and flags unverified multi-sender receivers or previously alerted accounts.
   - **Zero-Balance Habit Safeguard:** Prevents false positives on routine small transfers to trusted payees.

---

## 📁 Project Structure
```
fraudguard/
├── config/               # Django project settings & URL routing
├── core/                 # Auth, dashboard pages, analytics API & seed_demo
├── transactions/         # Transaction model, behavioral engine & scoring API
├── alerts/               # FraudAlert, ModelMetric & alert workflows
├── ml/
│   ├── predictor.py      # XGBoost + TreeSHAP inference pipeline
│   └── artifacts/        # Model artifacts (model.joblib, meta.json)
├── templates/            # HTML templates (Simulator, Alerts, Analytics, Settings)
├── static/               # CSS and UI assets
├── .env.example          # Environment variable template
├── manage.py
├── requirements.txt
└── TEAM_SETUP_GUIDE.md   # Step-by-step setup guide for team members
```

---

## Quick Start (Summary)

```bash
git clone https://github.com/Wasil728/fraudguard.git
cd fraudguard

# Virtual environment
python -m venv venv
venv\Scripts\activate   # Mac/Linux: source venv/bin/activate

# Install requirements
pip install -r requirements.txt

# Environment variables
copy .env.example .env  # Mac/Linux: cp .env.example .env

# Database & Migrations (Create DB 'fraudguard' in MySQL first)
python manage.py migrate
python manage.py seed_demo
python manage.py createsuperuser
python manage.py runserver
```

For full details, see **[TEAM_SETUP_GUIDE.md](TEAM_SETUP_GUIDE.md)**.
