"""Pure helpers of the Alifpay protocol (docs/integrations/alifpay.md): amounts, the webhook signature,
payment statuses, the HTTP-200 error envelope and the parsing of invoice answers and webhook bodies."""

from __future__ import annotations

import base64
import hashlib
import hmac
import uuid
from datetime import datetime
from typing import Any
from urllib.parse import quote, urlsplit

from .. import httpclient
from .ports import Invoice, InvoiceStatus

PATH_INVOICE = "/invoice"
PATH_GET_INVOICE = "/getInvoice"
PATH_REFUND_INVOICE = "/refundInvoice"
SIGNATURE_HEADER = "Signature"
TOKEN_HEADER = "Token"  # noqa: S105 - a header name, not a secret

# Per-charge limits in tiyin (500 so'm .. 200 000 000 so'm; the sandbox allows less, which Alifpay enforces).
MIN_TIYIN = 50_000
MAX_TIYIN = 20_000_000_000
# The same limits in so'm (what the public settings show: ``payment_limits.alifpay``).
MIN_SOM = MIN_TIYIN // 100
MAX_SOM = MAX_TIYIN // 100

# Payment statuses (``payment.status`` of an invoice, and of a webhook body).
SUCCEEDED = "SUCCEEDED"
REVERTED = "REVERTED"
PENDING_REVERSAL = "PENDING_REVERSAL"
PENDING = "PENDING"
OTP_REQUIRED = "OTP_REQUIRED"
HELD = "HELD"
INSUFFICIENT_FUNDS = "INSUFFICIENT_FUNDS"
INVALID_CARD = "INVALID_CARD"
BLOCKED_CARD = "BLOCKED_CARD"
EXPIRED_CARD = "EXPIRED_CARD"
PIN_TRIES_EXCEEDED = "PIN_TRIES_EXCEEDED"
SMS_NOTIFICATION_IS_OFF = "SMS_NOTIFICATION_IS_OFF"
INCORRECT_OTP = "INCORRECT_OTP"
EXPIRED_OTP = "EXPIRED_OTP"
DECLINED = "DECLINED"
UNKNOWN_ERROR = "UNKNOWN_ERROR"
QR_EXPIRED = "QR_EXPIRED"
CREDIT_RESTRICTED_BY_CLIENT = "CREDIT_RESTRICTED_BY_CLIENT"

# The payment is still being worked on: neither money taken nor a verdict.
IN_PROGRESS_STATUSES = frozenset({PENDING, OTP_REQUIRED, HELD})
# One attempt failed. The invoice usually stays payable, so a failure is never final while it is alive.
FAILED_STATUSES = frozenset(
    {
        INSUFFICIENT_FUNDS,
        INVALID_CARD,
        BLOCKED_CARD,
        EXPIRED_CARD,
        PIN_TRIES_EXCEEDED,
        SMS_NOTIFICATION_IS_OFF,
        INCORRECT_OTP,
        EXPIRED_OTP,
        DECLINED,
        UNKNOWN_ERROR,
        QR_EXPIRED,
        CREDIT_RESTRICTED_BY_CLIENT,
    }
)
# The money is going back (or is back).
REVERSAL_STATUSES = frozenset({PENDING_REVERSAL, REVERTED})
PAYMENT_STATUSES = frozenset({SUCCEEDED}) | IN_PROGRESS_STATUSES | FAILED_STATUSES | REVERSAL_STATUSES

# Error codes of the ``{"error": {"code", "message"}}`` envelope (always sent with HTTP 200).
ERR_BAD_BODY = 1001
ERR_UNAUTHORIZED = 1002
ERR_INTERNAL = 1003
ERR_NOT_FOUND = 1004
ERR_INVALID_PARAMS = 1005
ERR_REFUSED = 1007
ERR_DUPLICATE = 1105
# Retryable: Alifpay failed on its side (1003) or has not (yet) got the invoice (1004).
RETRYABLE_CODES = frozenset({ERR_INTERNAL, ERR_NOT_FOUND})
# Definitive refusals of the request as sent.
REJECTED_CODES = frozenset({ERR_BAD_BODY, ERR_UNAUTHORIZED, ERR_INVALID_PARAMS, ERR_REFUSED, ERR_DUPLICATE})


def to_tiyin(som: int) -> int:
    """So'm (our ``Payment.amount``) → tiyin (Alifpay's amounts)."""
    if isinstance(som, bool) or not isinstance(som, int) or som <= 0:
        raise ValueError("an amount is a positive whole number of so'm")
    return som * 100


def matches_som(tiyin: object, som: int) -> bool:
    """Whether Alifpay's tiyin amount is exactly ``som`` so'm (never rounded: 1 tiyin off is a mismatch)."""
    return isinstance(tiyin, int) and not isinstance(tiyin, bool) and tiyin == som * 100


def amount_in_range(tiyin: object) -> bool:
    """Whether ``tiyin`` is a whole amount Alifpay accepts for one charge
    (:data:`MIN_TIYIN`..:data:`MAX_TIYIN`)."""
    return isinstance(tiyin, int) and not isinstance(tiyin, bool) and MIN_TIYIN <= tiyin <= MAX_TIYIN


def som_in_range(som: object) -> bool:
    """:func:`amount_in_range` of an amount in so'm."""
    return isinstance(som, int) and not isinstance(som, bool) and amount_in_range(som * 100)


# --- webhook signature ------------------------------------------------------------------------------------


def sign(secret: str, body: bytes) -> str:
    """``Signature`` of a webhook: ``base64(HMAC-SHA256(key=secret, msg=raw body bytes))`` as text (Alifpay's
    own Python example returns bytes and misnames a variable; this is what it means)."""
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


def verify(secret: str, body: bytes, header: str | None) -> bool:
    """Whether ``header`` is the signature of the **raw** ``body`` under ``secret`` (constant-time). An empty
    secret or a missing header never verifies."""
    if not secret or not header:
        return False
    return hmac.compare_digest(sign(secret, body).encode("ascii"), header.strip().encode("utf-8"))


# --- ids, urls --------------------------------------------------------------------------------------------


def is_uuid(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return str(uuid.UUID(value)) == value.lower()
    except ValueError:
        return False


def https_url(url: object) -> bool:
    """An https URL with a host and no credentials: Alifpay refuses any other ``redirect_url`` /
    ``cancel_url`` / ``webhook_url``."""
    if not isinstance(url, str) or len(url) > 2083:
        return False
    parts = urlsplit(url)
    return parts.scheme == "https" and bool(parts.hostname) and not parts.username and not parts.password


def checkout_url(base: str, invoice_id: str) -> str:
    """The hosted checkout page of an invoice: ``<checkout base>/?invoice=<id>``."""
    return f"{base.rstrip('/')}/?invoice={quote(invoice_id, safe='')}"


# --- answers ----------------------------------------------------------------------------------------------


def _int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _text(value: object, limit: int = 64) -> str:
    return value[:limit] if isinstance(value, str) else ""


def _instant(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def error_envelope(data: Any) -> tuple[int | None, str] | None:
    """The ``{"error": {"code", "message"}}`` envelope of an answer: ``None`` when the body has none
    (``"error": null`` counts as none), else ``(code, message)`` with ``code`` ``None`` when it is not a
    readable integer. Alifpay sends these with HTTP 200, so every answer is checked before it is trusted."""
    if not isinstance(data, dict):
        return None
    error = data.get("error")
    if error is None:
        return None
    if not isinstance(error, dict):
        return None, httpclient.safe_text(error, 160)
    return httpclient.int_code(error.get("code")), httpclient.safe_text(error.get("message"), 160)


def parse_invoice(data: Any) -> Invoice | None:
    """``POST /invoice`` answer → :class:`Invoice`; ``None`` when ``id`` is not a UUID (the caller treats that
    as "no usable answer")."""
    if not isinstance(data, dict) or not is_uuid(data.get("id")):
        return None
    timeout = _int(data.get("timeout"))
    return Invoice(
        id=str(data["id"]).lower(),
        created_at=_instant(data.get("created_at")),
        timeout=timeout if timeout is not None and timeout > 0 else 0,
    )


def parse_invoice_status(data: Any) -> InvoiceStatus | None:
    """``getInvoice`` / ``refundInvoice`` answer → :class:`InvoiceStatus`; ``None`` when a required field is
    missing or of the wrong type (the caller treats that as "status unknown", never as a state). ``payment``
    is an object or ``null``; its amount is optional (``None`` when absent)."""
    if not isinstance(data, dict) or not is_uuid(data.get("id")):
        return None
    price = _int(data.get("price"))
    if price is None:
        return None
    payment = data.get("payment")
    if payment is None:
        return InvoiceStatus(id=str(data["id"]).lower(), price=price)
    if not isinstance(payment, dict):
        return None
    status = payment.get("status")
    if not isinstance(status, str) or not status.strip():
        return None
    amount = payment.get("amount")
    if amount is not None and _int(amount) is None:
        return None
    payment_id = payment.get("id")
    return InvoiceStatus(
        id=str(data["id"]).lower(),
        price=price,
        payment_status=status.strip()[:64],
        payment_id=_text(payment_id) if isinstance(payment_id, str) else None,
        payment_amount=_int(amount),
    )


# --- webhook bodies ---------------------------------------------------------------------------------------

# The webhook body is described both as the invoice and as the payment: read both shapes, keep only these
# (never a PAN, phone number, receipt or any other field the body carries).
WEBHOOK_FIELDS = ("invoice_id", "invoice_price", "payment_id", "payment_status", "payment_amount")


def webhook_fields(payload: Any) -> dict[str, str]:
    """The allow-listed fields of a webhook body as bounded text (what the inbox stores): ``invoice_id``,
    ``invoice_price``, ``payment_id``, ``payment_status``, ``payment_amount``. Reads the invoice shape
    (``{id, price, payment: {id, amount, status}}``) and the payment shape (``{id, amount, status,
    invoice_id}``)."""
    if not isinstance(payload, dict):
        return {}
    found: dict[str, str] = {}

    def put(name: str, value: object) -> None:
        if isinstance(value, bool):
            return
        if isinstance(value, int):
            found[name] = str(value)
        elif isinstance(value, str) and value:
            found[name] = _text(value)

    payment = payload.get("payment")
    if isinstance(payment, dict):  # the invoice shape
        put("invoice_id", payload.get("id"))
        put("invoice_price", payload.get("price"))
        put("payment_id", payment.get("id"))
        put("payment_status", payment.get("status"))
        put("payment_amount", payment.get("amount"))
    elif "status" in payload:  # the payment shape
        put("invoice_id", payload.get("invoice_id"))
        put("payment_id", payload.get("id"))
        put("payment_status", payload.get("status"))
        put("payment_amount", payload.get("amount"))
    else:  # an invoice without a payment
        put("invoice_id", payload.get("id"))
        put("invoice_price", payload.get("price"))
    return found
