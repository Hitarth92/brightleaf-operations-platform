"""Tests run in their OWN schema (brightleaf_test) of the same database, so running them never touches live data."""
import os
import psycopg
from dotenv import dotenv_values

_url = os.environ.get("TEST_DATABASE_URL") or dotenv_values(os.path.join(os.path.dirname(__file__), "..", ".env")).get("DATABASE_URL", "")
if "search_path" not in _url:
    with psycopg.connect(_url, autocommit=True) as _c:
        _c.execute("CREATE SCHEMA IF NOT EXISTS brightleaf_test")
    _url += ("&" if "?" in _url else "?") + "options=-csearch_path%3Dbrightleaf_test"
os.environ["DATABASE_URL"] = _url          # must be set before the app package is imported
import tempfile
_tmp = tempfile.mkdtemp(prefix="brightleaf-test-hub-")      # tests never watch (or write to) the live hub folders
os.environ["HUB_OUTBOX"] = os.path.join(_tmp, "outbox")
os.environ["HUB_INBOX"] = os.path.join(_tmp, "inbox")
os.environ["AI_PROVIDER"] = "local"            # tests never call a live AI service, whatever .env says
os.environ["UPLOAD_DIR"] = os.path.join(_tmp, "uploads")

import glob
from pathlib import Path
import pytest
from app import bootstrap, db, reset
from app.importer import Importer

PKG = Path(__file__).resolve().parents[2] / "data_package" / "outbox"


@pytest.fixture(scope="module")
def full_db():
    """Database loaded with the whole package, once per test session."""
    db.migrate()
    with db.tx() as c:
        bootstrap.load_master(c)
    reset.reset_imported()
    im = Importer()
    for f in sorted(glob.glob(str(PKG / "*"))):
        im.import_path(Path(f))
    yield
