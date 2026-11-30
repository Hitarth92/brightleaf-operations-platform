-- Login with roles (owner, manager, staff) and per-store access. Passwords are stored as scrypt hashes only.
CREATE TABLE app_users (
  username      TEXT PRIMARY KEY,
  display_name  TEXT,
  role          TEXT NOT NULL CHECK (role IN ('owner','manager','staff')),
  stores        TEXT[] NOT NULL DEFAULT '{}',          -- store ids this user may see; owners always see all
  password_hash TEXT NOT NULL,
  active        BOOLEAN NOT NULL DEFAULT TRUE,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE app_sessions (
  token_hash TEXT PRIMARY KEY,                         -- sha256 of the cookie value; the raw token is never stored
  username   TEXT NOT NULL REFERENCES app_users ON DELETE CASCADE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  expires_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX app_sessions_user ON app_sessions (username);
