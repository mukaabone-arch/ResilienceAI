"""Which site this instance is, and whether it may change anything.

ResilienceAI must keep working during the very outage it coordinates. The bank runs a second, standby stack at its
recovery site, reading a replica of the database and of the evidence store:

    READ_ONLY=on     this instance changes nothing: every transaction is read-only, the API refuses changes with a
                     clear message, the worker doesn't run, and audit entries for reads go to the log (SIEM) instead
    SITE_NAME        shown to everyone, e.g. "Primary (Mumbai)" or "Standby (Chennai)"
    SITE_ROLE        primary | standby

On the standby site people can still open every test, its plan, contacts, readiness and evidence, and download offline
packs. When the primary site is lost, the bank promotes the replica and restarts the standby stack with READ_ONLY=off
(docs/DEPLOYMENT.md, "Standby site and failover").
"""
from __future__ import annotations

import logging

from sqlalchemy import text

from . import config

log = logging.getLogger("resilienceai.site")

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
# POSTs that only read (nothing is stored on a read-only site), so they keep working on a standby
READ_ONLY_SAFE = {"/api/v1/help/ask", "/api/v1/dev/demo-sign-in"}


def read_only() -> bool:
    return config.settings.read_only_on


def message() -> str:
    where = f" ({config.settings.site_name})" if config.settings.site_name else ""
    return (f"ResilienceAI is read-only on this site{where}. You can view tests, plans, contacts and evidence, and "
            "download offline packs. Changes are made on the primary site.")


def database_state() -> dict:
    """Is the database a replica, and how far behind is it? Never raises."""
    from .db import engine
    try:
        with engine().connect() as c:
            r = c.execute(text("SELECT pg_is_in_recovery() AS replica, "
                               "pg_last_xact_replay_timestamp() AS replayed_at, now() AS at")).mappings().one()
        lag = (r["at"] - r["replayed_at"]).total_seconds() if r["replica"] and r["replayed_at"] else None
        return {"replica": bool(r["replica"]), "data_as_of": r["replayed_at"] if r["replica"] else r["at"],
                "lag_seconds": round(lag) if lag is not None else None}
    except Exception as e:  # noqa: BLE001 - a status read must not fail the request
        log.warning("couldn't read database replication state: %s", e)
        return {"replica": None, "data_as_of": None, "lag_seconds": None}


def info(with_database: bool = True) -> dict:
    out = {"name": config.settings.site_name or None, "role": config.settings.site_role, "read_only": read_only()}
    if with_database:
        out["database"] = database_state()
    return out
