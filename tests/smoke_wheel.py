"""Serve one request from an installed texai, with whatever its dependencies
resolve to today.

The test suite runs against the versions in uv.lock, which is not what
``uvx texai`` installs: that takes the newest release of everything. A release
of a dependency that breaks the server (as opentelemetry-api 1.46 did under
FastAPI 0.165, turning every request into a 500) is invisible to the suite and
total for a new user. The release workflow runs this against the built wheel
in a fresh environment, so such a break stops the release instead.

    uv run --no-project --isolated --with dist/texai-X.whl --with httpx \\
        python tests/smoke_wheel.py
"""

from __future__ import annotations

import sys
import tempfile
from importlib import metadata
from pathlib import Path

from fastapi.testclient import TestClient

from texai.config import AppConfig
from texai.server import create_app


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        (root / "main.tex").write_text("\\documentclass{article}\n\\begin{document}x\\end{document}\n")
        (root / "main.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
        app = create_app(AppConfig.create(root, root / "main.pdf"))
        with TestClient(app, base_url="http://127.0.0.1") as client:
            for path in ("/", "/api/status", "/api/info", "/static/app.js"):
                response = client.get(path)
                if response.status_code != 200:
                    print(f"FAIL  GET {path} -> {response.status_code}", file=sys.stderr)
                    return 1
    versions = ", ".join(
        f"{name} {metadata.version(name)}" for name in ("texai", "fastapi", "starlette", "uvicorn")
    )
    print(f"ok    served four requests ({versions})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
