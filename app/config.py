import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")



def env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


# --- Storage (see app/store.py). Keys below are file names under data/, or object keys in Stratus.
STORAGE = env("STORAGE", "local").lower()  # local | stratus
STRATUS_BUCKET = env("STRATUS_BUCKET")
DATA_DIR = ROOT / "data"
if STORAGE == "local":
    (DATA_DIR / "inbox").mkdir(parents=True, exist_ok=True)

# Running on Zoho Catalyst AppSail? It sets this variable for every app it runs.
ON_CATALYST = bool(os.getenv("X_ZOHO_CATALYST_LISTEN_PORT"))

# --- Login. Required whenever the app is on the internet; the app refuses to serve without it there.
APP_USERNAME = env("APP_USERNAME", "admin")
APP_PASSWORD = env("APP_PASSWORD")
# Signs the OAuth "state" so any copy of the app can check it. Set a long random value when hosted.
APP_SECRET = env("APP_SECRET")
# Lets a scheduler call /tasks/gmail-check without the password (sent as the X-Task-Token header).
TASK_TOKEN = env("TASK_TOKEN")


XERO_CLIENT_ID = env("XERO_CLIENT_ID")
XERO_CLIENT_SECRET = env("XERO_CLIENT_SECRET")
XERO_REDIRECT_URI = env("XERO_REDIRECT_URI", "http://localhost:8000/callback")
XERO_TENANT_ID = env("XERO_TENANT_ID")
XERO_DEFAULT_ACCOUNT_CODE = env("XERO_DEFAULT_ACCOUNT_CODE", "429")

# Apps created on/after 2 March 2026 must request granular scopes only
# (accounting.transactions is rejected for new apps).
XERO_SCOPES = " ".join([
    "openid", "profile", "email", "offline_access",
    "accounting.invoices",       # bills (ACCPAY invoices)
    "accounting.contacts",       # supplier lookup / create
    "accounting.attachments",    # attach the PDF to the bill
    "accounting.settings.read",  # chart of accounts / tax rates
])

LLM_PROVIDER = env("LLM_PROVIDER", "openai").lower()
OPENAI_API_KEY = env("OPENAI_API_KEY")
OPENAI_MODEL = env("OPENAI_MODEL", "gpt-5.5")
ANTHROPIC_API_KEY = env("ANTHROPIC_API_KEY")
CLAUDE_MODEL = env("CLAUDE_MODEL", "claude-sonnet-5-5")

ABN_LOOKUP_GUID = env("ABN_LOOKUP_GUID")  # free key for the government ABN register

GMAIL_CLIENT_ID = env("GMAIL_CLIENT_ID")
GMAIL_CLIENT_SECRET = env("GMAIL_CLIENT_SECRET")
GMAIL_REDIRECT_URI = env("GMAIL_REDIRECT_URI", "http://localhost:8000/gmail/callback")
# Same syntax as Gmail's search box. Every PDF it matches is sent to the AI model, so keep it narrow.
GMAIL_QUERY = env("GMAIL_QUERY") or "label:invoices has:attachment filename:pdf newer_than:30d"
GMAIL_POLL_MINUTES = int(env("GMAIL_POLL_MINUTES") or "5")  # 0 = only when the button is clicked

SLACK_WEBHOOK_URL = env("SLACK_WEBHOOK_URL")
PUBLIC_BASE_URL = env("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")

MOCK_XERO = env("MOCK_XERO") == "1"
# MOCK_LLM=1: read the answer key next to the sample PDFs instead of calling an AI model.
# (MOCK_CLAUDE is the old name, still accepted.)
MOCK_LLM = env("MOCK_LLM") == "1" or env("MOCK_CLAUDE") == "1"
