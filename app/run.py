"""Single-worker app entry point with safe, repeatable pre-start initialization."""
from __future__ import annotations

import uvicorn

from app.core.config import settings
from app.init_data import initialize_database


def main() -> int:
    settings.validate()
    initialize_database()
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
        workers=1,
        log_level="info",
        proxy_headers=True,
        forwarded_allow_ips="127.0.0.1",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
