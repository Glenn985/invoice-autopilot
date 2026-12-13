import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DATA_DIR = ROOT / "data"
INBOX_DIR = DATA_DIR / "inbox"
TOKENS_FILE = DATA_DIR / "tokens.json"
LEDGER_FILE = DATA_DIR / "ledger.json"
for d in (DATA_DIR, INBOX_DIR):
    d.mkdir(parents=True, exist_ok=True)


def env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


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

SLACK_WEBHOOK_URL = env("SLACK_WEBHOOK_URL")
PUBLIC_BASE_URL = env("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")

MOCK_XERO = env("MOCK_XERO") == "1"
# MOCK_LLM=1: read the answer key next to the sample PDFs instead of calling an AI model.
# (MOCK_CLAUDE is the old name, still accepted.)
MOCK_LLM = env("MOCK_LLM") == "1" or env("MOCK_CLAUDE") == "1"
