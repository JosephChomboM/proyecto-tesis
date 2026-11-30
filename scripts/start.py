"""Render entrypoint: the FastAPI web by default, Streamlit when MISE_UI=streamlit."""

import os
import runpy
import sys
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    # Use the checked-out commit even if a platform reuses an installed package cache.
    sys.path.insert(0, str(root / "src"))
    print(f"Mise: código {os.environ.get('RENDER_GIT_COMMIT', 'local')}", flush=True)
    port = int(os.environ.get("PORT", "8000"))
    if not 1 <= port <= 65535:
        raise ValueError("PORT debe ser un puerto válido.")
    if os.environ.get("MISE_UI", "web").lower() == "streamlit":
        sys.argv = [
            "streamlit", "run", "app.py",
            "--server.address", "0.0.0.0", "--server.port", str(port),
            "--server.headless", "true", "--server.fileWatcherType", "none",
            "--browser.gatherUsageStats", "false",
        ]
        runpy.run_module("streamlit", run_name="__main__")
        return
    import uvicorn

    uvicorn.run("restaurante.web.app:app", host="0.0.0.0", port=port, proxy_headers=True,
                forwarded_allow_ips="*", workers=1, log_level="info")


if __name__ == "__main__":
    main()
