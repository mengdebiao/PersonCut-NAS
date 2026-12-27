import logging
import os
import time

import uvicorn

from .app import create_app

if hasattr(time, "tzset"):
    time.tzset()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
uvicorn.run(
    create_app(),
    host="0.0.0.0",
    port=int(os.getenv("PORT", "8000")),
    workers=1,
    access_log=False,
    timeout_graceful_shutdown=15,
    proxy_headers=False,
)
