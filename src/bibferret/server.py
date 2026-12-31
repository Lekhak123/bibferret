"""The web page as an ASGI app for uvicorn or gunicorn: bibferret.server:app. Settings come from BIBFERRET_* variables.

One worker only: Streamlit keeps the state of every open page in the memory of its process.
"""

import asyncio
import logging
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

log = logging.getLogger("bibferret.server")
yes = lambda name: os.environ.get(name, "").lower() in ("1", "true", "yes")
URL = urlsplit(os.environ.get("BIBFERRET_URL", ""))
BASE = URL.path.strip("/")
if URL.hostname:  # Streamlit accepts websockets only from hosts that it knows
    os.environ.setdefault("STREAMLIT_BROWSER_SERVER_ADDRESS", URL.hostname)
    os.environ.setdefault("STREAMLIT_SERVER_BASE_URL_PATH", BASE)
os.environ.setdefault("STREAMLIT_BROWSER_GATHER_USAGE_STATS", "false")
os.environ.setdefault("STREAMLIT_SERVER_MAX_UPLOAD_SIZE", "20")
os.environ.setdefault("STREAMLIT_CLIENT_SHOW_ERROR_DETAILS", "none")
os.environ.setdefault("STREAMLIT_CLIENT_TOOLBAR_MODE", "minimal")

import streamlit as st  # noqa: E402
from starlette.middleware import Middleware  # noqa: E402

from .index import default_path  # noqa: E402


async def keep_updated(days):
    """Looks for a new dump at the start and then every few days, in a process of its own."""
    while True:
        process = None
        try:
            process = await asyncio.create_subprocess_exec(sys.executable, "-m", "bibferret", "update", "--workers", "2", preexec_fn=lambda: os.nice(15), start_new_session=True)
            code = await process.wait()
            log.log(logging.INFO if code == 0 else logging.ERROR, "update ended with code %s", code)
            await asyncio.sleep(days * 86400 if code == 0 else 6 * 3600)
        except asyncio.CancelledError:
            if process and process.returncode is None:
                os.killpg(process.pid, 15)
                await process.wait()
            raise


@asynccontextmanager
async def lifespan(app):
    days = float(os.environ.get("BIBFERRET_UPDATE_DAYS") or 0)
    task = asyncio.create_task(keep_updated(days)) if days > 0 else None
    yield
    if task:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


middleware = []
if yes("BIBFERRET_LOGIN"):
    from .login import Login, signing_key

    key = signing_key(os.environ.get("BIBFERRET_KEY_FILE") or default_path().with_name("session.key"))
    middleware.append(Middleware(Login, key=key, group=os.environ.get("BIBFERRET_GROUP"), base="/" + BASE if BASE else "", service=os.environ.get("BIBFERRET_PAM_SERVICE", "login"), insecure=yes("BIBFERRET_INSECURE")))

app = st.App(Path(__file__).with_name("app.py"), lifespan=lifespan, middleware=middleware)
