"""Login with roles and per-store access.

Roles (a higher role can do everything a lower one can):
  staff    read-only: dashboard, transactions, reconciliation, loss prevention, imports, price list, questions. Own store(s) only.
  manager  + prices and price changes, invoices and purchases, margins, CSV export. Own store(s) only.
  owner    + business accounts and payments, user management. All stores.

Passwords: scrypt with a random salt (standard library). Sessions: a random 256-bit token in an HttpOnly, SameSite=Lax
cookie; only its SHA-256 is stored. Create users with:  python -m app.auth create-user <name> <role> [store,store] """
from __future__ import annotations
import base64
import getpass
import hashlib
import hmac
import secrets
import sys
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from . import config, db

RANK = {"staff": 1, "manager": 2, "owner": 3}
COOKIE = "bl_session"
EXEMPT = ("/api/health", "/api/auth/login", "/api/auth/logout", "/api/auth/me")
# scrypt parameters: n=2**14 is the commonly recommended interactive minimum
_N, _R, _P = 2 ** 14, 8, 1


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${base64.b64encode(salt).decode()}${base64.b64encode(h).decode()}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, h = stored.split("$")
        calc = hashlib.scrypt(pw.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(calc, base64.b64decode(h))
    except Exception:  # noqa: BLE001 - a malformed hash never authenticates
        return False


def create_user(username: str, role: str, stores: list[str], password: str, display_name: str | None = None) -> None:
    if role not in RANK:
        raise ValueError("role must be owner, manager or staff")
    if len(password) < 8:
        raise ValueError("password must be at least 8 characters")
    if role != "owner" and not stores:
        raise ValueError("managers and staff need at least one store")
    with db.tx() as c:
        c.execute("""INSERT INTO app_users(username,display_name,role,stores,password_hash) VALUES (%s,%s,%s,%s,%s)
                     ON CONFLICT (username) DO UPDATE SET role=EXCLUDED.role,stores=EXCLUDED.stores,password_hash=EXCLUDED.password_hash,
                     display_name=COALESCE(EXCLUDED.display_name,app_users.display_name),active=true""",
                  (username, display_name or username, role, stores, hash_password(password)))


def login(username: str, password: str) -> tuple[str, dict] | None:
    with db.tx() as c:
        u = c.execute("SELECT * FROM app_users WHERE username=%s AND active", (username,)).fetchone()
        # verify against a dummy hash for unknown users so timing does not reveal which usernames exist
        ok = verify_password(password, u["password_hash"] if u else _DUMMY)
        if not (u and ok):
            return None
        token = secrets.token_urlsafe(32)
        c.execute("INSERT INTO app_sessions(token_hash,username,expires_at) VALUES (%s,%s,%s)",
                  (hashlib.sha256(token.encode()).hexdigest(), username, datetime.now(timezone.utc) + timedelta(hours=config.SESSION_HOURS)))
        c.execute("DELETE FROM app_sessions WHERE expires_at < now()")
    return token, public(u)


_DUMMY = hash_password("not-a-real-password")


def public(u: dict) -> dict:
    return {"username": u["username"], "name": u["display_name"], "role": u["role"], "stores": ["*"] if u["role"] == "owner" else list(u["stores"])}


def user_for_token(token: str | None) -> dict | None:
    if not token:
        return None
    with db.tx() as c:
        u = c.execute("""SELECT u.* FROM app_sessions s JOIN app_users u USING (username)
                         WHERE s.token_hash=%s AND s.expires_at > now() AND u.active""", (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
    return public(u) if u else None


def logout(token: str | None) -> None:
    if token:
        with db.tx() as c:
            c.execute("DELETE FROM app_sessions WHERE token_hash=%s", (hashlib.sha256(token.encode()).hexdigest(),))


# ------------------------------------------------------------------ policy
def required_role(method: str, path: str) -> str:
    """Minimum role for an API call. Anything not listed needs a manager for writes and a staff login for reads."""
    if path.startswith("/api/users"):
        return "owner"
    if path.startswith("/api/accounts"):
        return "owner"                       # business-account balances and payments
    if path == "/api/ask":
        return "staff"                       # a read-only question, answered from fixed queries
    if method != "GET":
        return "manager"
    if path.startswith(("/api/invoices", "/api/purchases", "/api/margins", "/api/export", "/api/imports", "/api/quarantine", "/api/flags/summary")):
        return "manager"
    return "staff"


def allowed_stores(user: dict) -> set[str] | None:
    """None = all stores."""
    return None if user["role"] == "owner" else set(user["stores"])


def can_see(user: dict | None, store: str | None) -> bool:
    if not config.AUTH_ENABLED:
        return True
    if user is None or store is None:
        return user is not None and allowed_stores(user) is None
    s = allowed_stores(user)
    return s is None or store in s


def current(request: Request) -> dict | None:
    return getattr(request.state, "user", None)


def require_store(request: Request, store: str | None) -> None:
    """Call from an endpoint that learns the store only from a body or a record."""
    if config.AUTH_ENABLED and not can_see(current(request), store):
        raise HTTPException(403, "you do not have access to this store")


def scope_store(request: Request, store: str | None) -> str | None:
    """For list endpoints: a restricted user is pinned to their store when none is asked for (they have exactly one in practice)."""
    if not config.AUTH_ENABLED:
        return store
    u = current(request)
    s = allowed_stores(u) if u else set()
    if s is None:
        return store
    if store is not None:
        if store not in s:
            raise HTTPException(403, "you do not have access to this store")
        return store
    if len(s) == 1:
        return next(iter(s))
    raise HTTPException(400, "choose a store")


async def middleware(request: Request, call_next):
    path = request.url.path
    if not config.AUTH_ENABLED or not path.startswith("/api/") or path in EXEMPT:
        return await call_next(request)
    user = user_for_token(request.cookies.get(COOKIE))
    if user is None:
        return JSONResponse({"detail": "login required"}, status_code=401)
    request.state.user = user
    if RANK[user["role"]] < RANK[required_role(request.method, path)]:
        return JSONResponse({"detail": f"your role ({user['role']}) cannot do this"}, status_code=403)
    # store named in the query string or in /transactions/{store}/{seq}
    named = request.query_params.get("store")
    parts = path.split("/")
    if len(parts) > 4 and parts[2] == "transactions":
        named = parts[3]
    if named and not can_see(user, named):
        return JSONResponse({"detail": "you do not have access to this store"}, status_code=403)
    return await call_next(request)


def _cli() -> None:
    if len(sys.argv) >= 4 and sys.argv[1] == "create-user":
        name, role = sys.argv[2], sys.argv[3]
        stores = [s for s in (sys.argv[4].split(",") if len(sys.argv) > 4 else []) if s]
        pw = getpass.getpass("password: ")
        db.migrate()
        create_user(name, role, stores, pw)
        print(f"user {name} ({role}, stores: {','.join(stores) or 'all'}) saved")
    else:
        print(__doc__)


if __name__ == "__main__":
    _cli()
