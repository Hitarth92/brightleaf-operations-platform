"""Login, logout, current user and user management."""
from __future__ import annotations
from typing import Optional

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from .. import auth, config, db
from .common import J

router = APIRouter()


class LoginIn(BaseModel):
    username: str
    password: str


@router.post("/api/auth/login")
def login(b: LoginIn, response: Response):
    r = auth.login(b.username.strip(), b.password)
    if r is None:
        raise HTTPException(401, "wrong username or password")
    token, user = r
    response.set_cookie(auth.COOKIE, token, httponly=True, samesite="lax", max_age=config.SESSION_HOURS * 3600, path="/")
    return user


@router.post("/api/auth/logout")
def logout(request: Request, response: Response):
    auth.logout(request.cookies.get(auth.COOKIE))
    response.delete_cookie(auth.COOKIE, path="/")
    return {"ok": True}


@router.get("/api/auth/me")
def me(request: Request):
    """The web app asks this first: whether login is required, and who is signed in."""
    if not config.AUTH_ENABLED:
        return {"auth_enabled": False, "user": {"username": "local", "name": "Local (login off)", "role": "owner", "stores": ["*"]}}
    u = auth.user_for_token(request.cookies.get(auth.COOKIE))
    return {"auth_enabled": True, "user": u}


class UserIn(BaseModel):
    username: str
    role: str
    stores: list[str] = []
    password: str
    name: Optional[str] = None


@router.get("/api/users")
def users_list():
    with db.tx() as c:
        return J(c.execute("SELECT username,display_name,role,stores,active,created_at FROM app_users ORDER BY username").fetchall())


@router.post("/api/users")
def users_create(u: UserIn):
    try:
        auth.create_user(u.username.strip(), u.role, u.stores, u.password, u.name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}
