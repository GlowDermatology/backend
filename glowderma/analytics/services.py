"""Recording visitor events (`POST events/`): the collector's rules in one place.

Lenient on purpose: analytics must never break a page, so an unknown event name or a ``props`` document that
breaks the rules drops that one event (counted) instead of failing the batch. What the collector never
stores is personal data: an event whose ``props`` (or path) looks like a phone number or an e-mail address is
dropped whole. All kept rows go in with one ``bulk_create``.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from django.db import connection

from glowderma.analytics.models import AnalyticsEvent
from glowderma.core import enums, timeutils
from glowderma.core.db import PURGEABLE_TABLES, purge_window

PAST_WINDOW: Final = timedelta(hours=24)
FUTURE_WINDOW: Final = timedelta(minutes=5)
MAX_PROPS_KEYS: Final = 20
MAX_PROPS_BYTES: Final = 2048
MAX_PROP_STRING: Final = 200
PROP_KEY = re.compile(r"^[a-z_]{1,40}$")
_PHONE_SEPARATORS = re.compile(r"[\s+\-()]")
_PHONE_DIGITS = re.compile(r"\d{7,}")
EVENT_NAMES: Final = frozenset(enums.AnalyticsEventName.values)


@dataclass(frozen=True, slots=True)
class Recorded:
    accepted: int
    dropped: int


def looks_personal(text: str) -> bool:
    """A phone number (seven or more digits in a row once spaces, ``+``, ``-`` and brackets are removed) or
    an e-mail address (an ``@`` followed by a dot)."""
    if _PHONE_DIGITS.search(_PHONE_SEPARATORS.sub("", text)):
        return True
    at = text.find("@")
    return at != -1 and "." in text[at + 1 :]


def clean_props(props: object) -> dict[str, Any] | None:
    """The ``props`` document to store, or ``None`` when the event must be dropped: a flat object of at most
    20 keys named ``[a-z_]{1,40}`` whose values are strings (≤ 200 characters), numbers, booleans or null,
    without personal data, and at most 2 KB serialized."""
    if props is None:
        return {}
    if not isinstance(props, Mapping) or len(props) > MAX_PROPS_KEYS:
        return None
    for key, value in props.items():
        if not isinstance(key, str) or not PROP_KEY.fullmatch(key):
            return None
        if isinstance(value, str):
            if len(value) > MAX_PROP_STRING or looks_personal(value):
                return None
        elif value is not None and not isinstance(value, bool | int | float):
            return None
    if len(json.dumps(props, ensure_ascii=False, separators=(",", ":")).encode()) > MAX_PROPS_BYTES:
        return None
    return dict(props)


def clamp_occurred_at(value: datetime | None, now: datetime) -> datetime:
    """``value`` inside ``[now − 24 h, now + 5 min]``, else ``now`` (a wrong device clock skews nothing)."""
    if value is None or value < now - PAST_WINDOW or value > now + FUTURE_WINDOW:
        return now
    return value


def record_events(
    session_id: uuid.UUID, customer_id: int | None, events: Sequence[Mapping[str, Any]]
) -> Recorded:
    """Store the valid ``events`` (already shaped by the request serializer) in one INSERT."""
    now = timeutils.now()
    rows: list[AnalyticsEvent] = []
    for event in events:
        props = clean_props(event.get("props"))
        path = str(event["path"])
        if event["name"] not in EVENT_NAMES or props is None or ("@" in path and looks_personal(path)):
            continue
        rows.append(
            AnalyticsEvent(
                name=event["name"],
                session_id=session_id,
                customer_id=customer_id,
                path=path,
                product_id=event.get("product_id"),
                props=props,
                occurred_at=clamp_occurred_at(event.get("occurred_at"), now),
                received_at=now,
            )
        )
    if rows:
        AnalyticsEvent.objects.bulk_create(rows)
    return Recorded(accepted=len(rows), dropped=len(events) - len(rows))


PURGE_MAX_SECONDS: Final = 300.0


def purge_events(before: datetime, *, batch_size: int, max_seconds: float = PURGE_MAX_SECONDS) -> int:
    """Delete the events that occurred before ``before``, ``batch_size`` rows per transaction (oldest first),
    each batch inside ``core.db.purge_window()``; returns how many went."""
    table = AnalyticsEvent._meta.db_table
    if table not in PURGEABLE_TABLES:
        raise RuntimeError(f"{table} must be listed in core.db.PURGEABLE_TABLES")
    sql = (
        f"DELETE FROM {table} WHERE id IN ("  # noqa: S608 - the table name is a model constant
        f"SELECT id FROM {table} WHERE occurred_at < %s ORDER BY occurred_at LIMIT %s)"
    )
    total = 0
    deadline = time.monotonic() + max_seconds
    while time.monotonic() < deadline:
        with purge_window(), connection.cursor() as cursor:
            cursor.execute(sql, [before, batch_size])
            deleted = max(cursor.rowcount, 0)
        total += deleted
        if deleted < batch_size:
            break
    return total
