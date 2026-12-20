"""Start the web app on Zoho Catalyst AppSail.

AppSail tells the app which port to listen on through X_ZOHO_CATALYST_LISTEN_PORT, and runs the
start command without a shell (so "$PORT" in the command would not work). Hence this file.
Locally it falls back to port 8000:  python serve.py
"""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # the build bundles the Python packages next to this file

import uvicorn  # noqa: E402

if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=int(os.getenv("X_ZOHO_CATALYST_LISTEN_PORT") or os.getenv("PORT") or 8000),
        proxy_headers=True,  # Catalyst's front door handles HTTPS and forwards the request
        forwarded_allow_ips="*",
    )
