#!/usr/bin/env bash
# Build what gets deployed to Zoho Catalyst AppSail:
#   build/appsail/app-config.json   how Catalyst starts the app, plus its settings (from .env.catalyst)
#   build/appsail/bundle/           the app code, serve.py and every Python package, built for Linux
# Only bundle/ is uploaded as the app. .env and data/ are never copied.
set -euo pipefail
cd "$(dirname "$0")/.."

PY_VERSION="${PY_VERSION:-3.13}"  # must match the AppSail stack
SRC=build/appsail
OUT=$SRC/bundle

rm -rf "$OUT"
mkdir -p "$OUT"
cp -R app serve.py "$OUT"/
find "$OUT/app" -name __pycache__ -prune -exec rm -rf {} +

python3 -m pip install --quiet --target "$OUT" \
  --platform manylinux2014_x86_64 --implementation cp --python-version "$PY_VERSION" \
  --only-binary=:all: -r requirements-catalyst.txt

# For a linked AppSail app, Catalyst replaces ALL its environment variables with env_variables on
# every deploy. So .env.catalyst is the one place to change hosted settings, not the console.
python3 - "$SRC/app-config.json" "$PY_VERSION" <<'PY'
import json, os, sys
from pathlib import Path
out, py = sys.argv[1], sys.argv[2]
env = {}
if Path(".env.catalyst").exists():
    for line in Path(".env.catalyst").read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
else:
    print("Note: no .env.catalyst, so the deployed app gets no settings (it will stay locked).")
cfg = {"command": "python3 serve.py", "build_path": "./bundle", "stack": "python_" + py.replace(".", "_"),
       "memory": 512, "env_variables": env}
fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as f:
    json.dump(cfg, f, indent=2)
PY

if [ -e "$OUT/.env" ] || [ -e "$OUT/.env.catalyst" ] || [ -e "$OUT/data" ] || [ -e "$OUT/app-config.json" ]; then
  echo "Refusing: secrets ended up in the upload folder." >&2; exit 1
fi
echo "Built $OUT ($(du -sh "$OUT" | cut -f1))."
