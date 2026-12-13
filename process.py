"""CLI: run one or more PDFs through extraction + checks without the web UI.

    python process.py samples/*.pdf
"""
import sys
from pathlib import Path

from app import pipeline

ICON = {"pass": "✓", "warn": "!", "fail": "✗"}

for arg in sys.argv[1:]:
    p = Path(arg)
    item = pipeline.ingest(p.read_bytes(), p.name)
    print(f"\n{p.name} -> {item['status'].upper()}  (review: http://localhost:8000/review/{item['id']})")
    if item["status"] == "error":
        print("  ", item["error"])
        continue
    for c in item["checks"]:
        print(f"  {ICON[c['status']]} {c['name']}: {c['detail']}")
