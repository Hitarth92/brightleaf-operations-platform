"""Application entry point: startup, middleware, the route modules in app/routes/, and the built web app."""
from __future__ import annotations
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import auth, bootstrap, config, db, prices, runtime
from .routes import accounts, ask, invoices, monitoring, users
from .routes import prices as price_routes
from .watcher import Watcher

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.migrate()
    with db.tx() as c:
        bootstrap.load_master(c)
    config.HUB_OUTBOX.mkdir(parents=True, exist_ok=True)
    config.HUB_INBOX.mkdir(parents=True, exist_ok=True)
    prices.recover_sending()
    runtime.watcher = Watcher()
    runtime.watcher.start()
    yield
    runtime.watcher.stop()


app = FastAPI(title="Brightleaf Operations Platform", version="0.1.0", lifespan=lifespan)
app.middleware("http")(auth.middleware)
# Same-origin web app: no cross-origin access is needed. (With login on, wildcard CORS plus cookies would be unsafe, so it is not enabled.)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"], allow_methods=["*"], allow_headers=["*"], allow_credentials=True)
for module in (monitoring, price_routes, accounts, invoices, ask, users):
    app.include_router(module.router)

# built web app (npm run build in web/); mounted last so it never shadows /api
_dist = Path(__file__).resolve().parent.parent / "web" / "dist"
if _dist.exists():
    from fastapi.staticfiles import StaticFiles
    app.mount("/", StaticFiles(directory=_dist, html=True), name="web")
