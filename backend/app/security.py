"""Demo users and server-side data access scopes.

Access is enforced in SQL (row filters on business unit / geography) and by domain
checks before any query runs. The language model never decides what a user may see.
The demo users live in users.json (edit names and access there, no code change).
Replace them with your identity provider / Flight Deck role lookup in production.
"""
import json
import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class UserScope:
    user_id: str
    name: str
    title: str
    domains: tuple[str, ...]                 # Sales / Revenue / Billing
    bu_codes: tuple[str, ...] | None = None  # None = all business units
    geographies: tuple[str, ...] | None = None
    description: str = ""
    bu_ids: tuple[int, ...] | None = field(default=None, compare=False)

    @property
    def restricted(self) -> bool:
        return self.bu_codes is not None or self.geographies is not None

    def scope_note(self, bu_names: dict[str, str]) -> str | None:
        parts = []
        if self.bu_codes:
            parts.append(", ".join(bu_names.get(c, c) for c in self.bu_codes))
        if self.geographies:
            parts.append(", ".join(self.geographies))
        return f"Showing only {' · '.join(parts)} (your access)." if parts else None


VALID_DOMAINS = {"Sales", "Revenue", "Billing"}
VALID_BU_CODES = {"DE", "CI", "DA", "EA", "CS"}
VALID_GEOGRAPHIES = {"India", "US", "UK", "Europe", "Middle East", "APAC"}
USERS_FILE = Path(os.getenv("USERS_FILE", Path(__file__).with_name("users.json")))


def _load_users(path: Path) -> tuple[dict[str, UserScope], str]:
    """Read the demo users from JSON and check them, so a typo stops start-up with a clear message
    instead of silently giving someone the wrong access."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise RuntimeError(f"Could not read the users file {path}: {e}") from e
    users: dict[str, UserScope] = {}
    for i, u in enumerate(data.get("users", []), 1):
        where = f"{path.name}, user {i} ({u.get('id', '?')})"
        for key in ("id", "name", "title", "domains"):
            if not u.get(key):
                raise RuntimeError(f"{where}: '{key}' is missing")
        bad = set(u["domains"]) - VALID_DOMAINS
        if bad:
            raise RuntimeError(f"{where}: unknown domain(s) {sorted(bad)}; use {sorted(VALID_DOMAINS)}")
        if u.get("bu_codes") is not None and set(u["bu_codes"]) - VALID_BU_CODES:
            raise RuntimeError(f"{where}: unknown bu_codes {sorted(set(u['bu_codes']) - VALID_BU_CODES)}; "
                               f"use {sorted(VALID_BU_CODES)} or null for all")
        if u.get("geographies") is not None and set(u["geographies"]) - VALID_GEOGRAPHIES:
            raise RuntimeError(f"{where}: unknown geographies {sorted(set(u['geographies']) - VALID_GEOGRAPHIES)}; "
                               f"use {sorted(VALID_GEOGRAPHIES)} or null for all")
        if u["id"] in users:
            raise RuntimeError(f"{where}: the id '{u['id']}' is used twice")
        users[u["id"]] = UserScope(
            u["id"], u["name"], u["title"], tuple(u["domains"]),
            bu_codes=tuple(u["bu_codes"]) if u.get("bu_codes") else None,
            geographies=tuple(u["geographies"]) if u.get("geographies") else None,
            description=u.get("description", ""))
    if not users:
        raise RuntimeError(f"{path.name}: no users defined")
    default = data.get("default_user") or next(iter(users))
    if default not in users:
        raise RuntimeError(f"{path.name}: default_user '{default}' is not one of the users")
    return users, default


DEMO_USERS, DEFAULT_USER = _load_users(USERS_FILE)


def get_user(user_id: str | None) -> UserScope:
    return DEMO_USERS.get(user_id or DEFAULT_USER, DEMO_USERS[DEFAULT_USER])