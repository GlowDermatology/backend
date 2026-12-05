"""Alifpay webhook bodies as Alifpay would post them, signed (the offline sandbox suite and
``dev/…/simulate/``). Pure helpers: the body is serialised once and signed as those exact bytes, because the
receiver verifies the **raw** body."""

from __future__ import annotations

import json
from typing import Any

from . import protocol


def invoice_body(
    *,
    invoice_id: str,
    price: int,
    payment_id: str | None = None,
    status: str = protocol.SUCCEEDED,
    amount: int | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """The invoice shape: ``{id, price, payment: {id, amount, status}}`` (``payment`` is ``null`` without a
    ``payment_id``). ``extra`` fields are added to the invoice (tests use it to prove they are dropped)."""
    payment = (
        None
        if payment_id is None
        else {"id": payment_id, "amount": price if amount is None else amount, "status": status}
    )
    return {"id": invoice_id, "price": price, "payment": payment, **extra}


def payment_body(
    *,
    invoice_id: str,
    payment_id: str,
    amount: int,
    status: str = protocol.SUCCEEDED,
    **extra: Any,
) -> dict[str, Any]:
    """The payment shape: ``{id, invoice_id, amount, status}``."""
    return {"id": payment_id, "invoice_id": invoice_id, "amount": amount, "status": status, **extra}


def signed(body: dict[str, Any], secret: str) -> tuple[bytes, dict[str, str]]:
    """``(raw body bytes, {"Signature": …})`` of ``body`` under ``secret``."""
    raw = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return raw, {protocol.SIGNATURE_HEADER: protocol.sign(secret, raw)}
