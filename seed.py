"""Create the sample suppliers in your connected Xero org (Demo Company) via the API.

Run after connecting Xero at http://localhost:8000/login :
    python seed.py

Supplier 1 (Sparky) and 3 (Metro) are created so the demo shows "matched existing
contact". Coastal Plumbing is left out on purpose so the demo also shows a new
supplier being created on approval. Pass --all to create all three.
"""
import json
import sys
from pathlib import Path

from app.xero_client import get_client

suppliers = json.loads((Path(__file__).parent / "samples" / "suppliers.json").read_text())
if "--all" not in sys.argv:
    suppliers = [s for s in suppliers if "Coastal" not in s["name"]]

xc = get_client()
for s in suppliers:
    existing = xc.find_contact(s["name"], s["abn"])
    if existing:
        print(f"exists   {s['name']}  ({existing['ContactID']})")
        continue
    c = xc.create_contact(s["name"], s["abn"], s["email"])
    print(f"created  {s['name']}  ABN {s['abn']}  ({c['ContactID']})")
