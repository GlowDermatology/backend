"""Pure helpers of the Uzum Nasiya protocol (Uzum Nasiya Partner API 1.0.2): phones, wire prices, the
status / response-code vocabulary, the HTTP-200 envelope and the parsing of every answer.

Every parser raises :class:`.ports.NasiyaUnexpectedAnswer` for a shape it cannot read: an unreadable answer is
never a state. Each gap of the documentation is isolated here under an ``# OPEN QUESTION (Nasiya manager)``
comment so the decision is easy to change once Nasiya answers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlsplit

from .. import httpclient
from .ports import (
    BUYER_NEEDS_REGISTRATION,
    BUYER_REFUSED,
    BUYER_VERIFIED,
    Buyer,
    Confirmation,
    Contract,
    ContractStatus,
    NasiyaUnexpectedAnswer,
    SmsChallenge,
    SmsCheck,
    Tariff,
)

PATH_BUYER_CHECK = "/api/v1/buyers/check-status"
PATH_CALCULATE = "/api/v1/orders/calculate"
PATH_CREATE = "/api/v1/orders"
PATH_CONTRACT_STATUS = "/api/v1/contracts/check-status"
PATH_CONFIRM = "/api/v1/contracts/confirm"
PATH_CANCEL = "/api/v1/contracts/cancel"
PATH_SMS_SEND = "/v3/buyers/send-code-sms"
PATH_SMS_CHECK = "/v3/buyers/check-code-sms"

# --- buyer status -----------------------------------------------------------------------------------------

BUYER_NOT_FOUND = 0
BUYER_MUST_REGISTER = 1
BUYER_UNDER_REVIEW = 2
BUYER_OK = 4  # verified: the only status that can buy
BUYER_PASSPORT_PHOTO = 5
BUYER_BLACKLISTED = 8  # more than 60 days overdue
BUYER_BLOCKED = 9
BUYER_SELFIE = 10
BUYER_REGISTRATION_PAGE = 11
BUYER_CONTACT_PERSON = 12
BUYER_CALL_CENTRE = 13
BUYER_CALL_CENTRE_VENDOR = 14
BUYER_HAS_DEBT = 403

# Statuses a registration WebView can fix (Nasiya shows the missing step there).
NEEDS_REGISTRATION_STATUSES = frozenset(
    {
        BUYER_NOT_FOUND,
        BUYER_MUST_REGISTER,
        BUYER_UNDER_REVIEW,
        BUYER_PASSPORT_PHOTO,
        BUYER_SELFIE,
        BUYER_REGISTRATION_PAGE,
        BUYER_CONTACT_PERSON,
    }
)
# Statuses nothing in the WebView fixes (blocked, blacklisted, in debt, "call the centre").
REFUSED_STATUSES = frozenset(
    {BUYER_BLACKLISTED, BUYER_BLOCKED, BUYER_CALL_CENTRE, BUYER_CALL_CENTRE_VENDOR, BUYER_HAS_DEBT}
)


def classify_buyer_status(status: int) -> str:
    """Nasiya's buyer ``status`` → ``verified`` (4) | ``needs_registration`` | ``refused``. A status the
    documentation does not list is ``refused``: never ``verified``."""
    if status == BUYER_OK:
        return BUYER_VERIFIED
    if status in NEEDS_REGISTRATION_STATUSES:
        return BUYER_NEEDS_REGISTRATION
    return BUYER_REFUSED


# --- contract status --------------------------------------------------------------------------------------

CONTRACT_UNCONFIRMED = 0
CONTRACT_ACTIVE = 1
CONTRACT_MODERATION = 2
CONTRACT_OVERDUE_60 = 3
CONTRACT_OVERDUE_30 = 4
CONTRACT_CANCELLED = 5
CONTRACT_CLOSED = 9
CONTRACT_STATUSES = frozenset(
    {
        CONTRACT_UNCONFIRMED,
        CONTRACT_ACTIVE,
        CONTRACT_MODERATION,
        CONTRACT_OVERDUE_60,
        CONTRACT_OVERDUE_30,
        CONTRACT_CANCELLED,
        CONTRACT_CLOSED,
    }
)

# --- response codes ---------------------------------------------------------------------------------------

RC_OK = 0
RC_TECHNICAL_ERROR = 1000
RC_CONTRACT_NOT_FOUND = 4004
RC_INVALID_CONTRACT = 4005
RC_BAD_STATUS = 4009
RC_ALREADY_ACTIVATED = 4010
RC_ACCESS_DENIED = 5003
RC_INVALID_PARTNER = 5005
RC_LIMIT = 6001
# Retryable: Nasiya failed on its side (1000, the outcome is unknown) or limited us (6001, nothing happened).
RETRYABLE_CODES = frozenset({RC_TECHNICAL_ERROR, RC_LIMIT})
# Of those, the request was provably not processed.
NOT_PROCESSED_CODES = frozenset({RC_LIMIT})
# Definitive refusals of the request as sent.
DEFINITIVE_CODES = frozenset(
    {
        RC_CONTRACT_NOT_FOUND,
        RC_INVALID_CONTRACT,
        RC_BAD_STATUS,
        RC_ALREADY_ACTIVATED,
        RC_ACCESS_DENIED,
        RC_INVALID_PARTNER,
    }
)

# --- phones, prices, urls ---------------------------------------------------------------------------------

_E164_UZ = re.compile(r"\+998[0-9]{9}")


def is_uz_phone(phone: object) -> bool:
    """Our E.164 Uzbek mobile ``+998XXXXXXXXX`` (12 digits after the plus): the only phone shape sent."""
    return isinstance(phone, str) and _E164_UZ.fullmatch(phone) is not None


def phone_to_int(phone: str) -> int:
    """``+998901234567`` → ``998901234567``: the **integer** ``buyers/check-status`` takes. ``ValueError`` for
    anything that is not our E.164 Uzbek phone."""
    if not is_uz_phone(phone):
        raise ValueError("a phone is +998 followed by nine digits")
    return int(phone[1:])


def phone_to_str(phone: str) -> str:
    """``+998901234567`` → ``"998901234567"``: the **string** the SMS endpoints take."""
    if not is_uz_phone(phone):
        raise ValueError("a phone is +998 followed by nine digits")
    return phone[1:]


def to_wire_price(som: int) -> int:
    """Our price in whole so'm → the price Nasiya takes.

    # OPEN QUESTION (Nasiya manager): are ``price`` / ``total`` in so'm or in tiyin, and may they carry
    # decimals? Assumed: whole so'm as an integer. If it is tiyin, this function is the one line to change
    # (``return som * 100``); the answers' money is kept as Nasiya sends it (``Decimal``).
    """
    if isinstance(som, bool) or not isinstance(som, int) or som <= 0:
        raise ValueError("a price is a positive whole number of so'm")
    return som


def https_url(url: object) -> bool:
    """An https URL with a host and no credentials."""
    if not isinstance(url, str) or len(url) > 2083:
        return False
    parts = urlsplit(url)
    return parts.scheme == "https" and bool(parts.hostname) and not parts.username and not parts.password


# --- the envelope -----------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Envelope:
    """``{"status", "error": [{"type", "text", "sub_text"}], "data", "response_code"}`` of an answer.
    ``response_code`` is ``None`` when the body has none; ``code_readable`` is false when it has one that is
    not an integer. ``error_type`` / ``error_text`` are bounded and digit-masked
    (:func:`httpclient.safe_text`).
    """

    status: str | None
    response_code: int | None
    code_readable: bool
    error_type: str
    error_text: str
    data: Any


def read_envelope(body: Any) -> Envelope | None:
    """The envelope of a decoded answer, ``None`` when the body is not a JSON object. A 200 can carry
    ``status: "error"`` or a non-zero ``response_code``, so every answer goes through here first."""
    if not isinstance(body, dict):
        return None
    status = body.get("status")
    data = body.get("data")
    # OPEN QUESTION (Nasiya manager): ``response_code`` is documented beside ``data`` for confirm / cancel; if
    # it is absent there, a ``data.response_code`` is read as well.
    raw_code: object = body.get("response_code")
    if raw_code is None and isinstance(data, dict):
        raw_code = data.get("response_code")
    code = None if raw_code is None else httpclient.int_code(raw_code)
    errors = body.get("error")
    error_type = ""
    texts: list[str] = []
    for item in errors if isinstance(errors, list) else [errors]:
        if isinstance(item, dict):
            error_type = error_type or httpclient.safe_text(item.get("type"), 48)
            texts.extend(
                text
                for text in (httpclient.safe_text(item.get(key), 160) for key in ("text", "sub_text"))
                if text
            )
        elif isinstance(item, str):
            texts.append(httpclient.safe_text(item, 160))
    return Envelope(
        status=status.strip().lower() if isinstance(status, str) else None,
        response_code=code,
        code_readable=raw_code is None or code is not None,
        error_type=error_type,
        error_text=" ".join(texts)[:240],
        data=data,
    )


# --- answers ----------------------------------------------------------------------------------------------


def _unexpected(what: str, detail: str, *, contract_id: int | None = None) -> NasiyaUnexpectedAnswer:
    return NasiyaUnexpectedAnswer(f"{what}: {detail}", contract_id=contract_id)


def _int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _bool(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


def _text(value: object, limit: int = 160) -> str:
    return value[:limit] if isinstance(value, str) else ""


def _money(value: object) -> Decimal | None:
    """A number Nasiya sends as a number or as numeric text; never a bool, ``NaN`` or an exponent."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        text = repr(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        return None
    if not re.fullmatch(r"-?[0-9]{1,15}(\.[0-9]{1,6})?", text):
        return None
    try:
        return Decimal(text)
    except InvalidOperation:  # pragma: no cover - the pattern admits numbers only
        return None


def _day(value: object) -> date | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def positive_id(value: object) -> int | None:
    """A Nasiya id: a positive integer, or text of ASCII digits."""
    code = httpclient.int_code(value)
    return code if code is not None and code > 0 else None


def parse_buyer(data: Any) -> Buyer:
    what = "Nasiya buyers/check-status"
    if not isinstance(data, dict):
        raise _unexpected(what, "answer without data")
    status = _int(data.get("status"))
    if status is None:
        raise _unexpected(what, "answer without a buyer status")
    category = classify_buyer_status(status)
    buyer_id = positive_id(data.get("buyer_id"))
    if category == BUYER_VERIFIED and buyer_id is None:
        raise _unexpected(what, "a verified buyer without an id")
    periods = data.get("available_periods")
    webview = data.get("webview")
    return Buyer(
        status=status,
        category=category,
        buyer_id=buyer_id,
        has_limit=_bool(data.get("has_limit")) is True,
        balance=_money(data.get("balance")),
        available_periods=tuple(
            str(item)[:32]
            for item in (periods if isinstance(periods, list) else [])
            if isinstance(item, str | int) and not isinstance(item, bool)
        ),
        is_in_black_list=_bool(data.get("is_in_black_list")) is True,
        has_overdue_contracts=_bool(data.get("has_overdue_contracts")) is True,
        custom_discount=_money(data.get("custom_discount")),
        webview=webview if https_url(webview) else None,
    )


def _parse_tariff(item: object) -> Tariff | None:
    if not isinstance(item, dict):
        return None
    tariff = item.get("tariff")
    period = _int(item.get("period_months"))
    total = _money(item.get("total"))
    month = _money(item.get("month"))
    available = _bool(item.get("is_available"))
    if not isinstance(tariff, str) or not tariff.strip() or len(tariff) > 64:
        return None
    if period is None or period <= 0 or total is None or month is None or available is None:
        return None
    status = _int(item.get("status"))
    if status is None:
        status = 0 if available else 1
    return Tariff(
        tariff=tariff.strip(),
        tariff_name=_text(item.get("tariff_name"), 64),
        period_months=period,
        available=available and status == 0,
        status=status,
        total=total,
        origin=_money(item.get("origin")),
        month=month,
        deposit=_money(item.get("deposit")),
        total_without_promo=_money(item.get("total_without_promo")),
        origin_promo=_money(item.get("origin_promo")),
        balance=_money(item.get("balance")),
        custom_discount=_money(item.get("custom_discount")),
        first_payment_date=_day(item.get("first_payment_date")),
        title_ru=_text(item.get("title_ru")),
        title_uz=_text(item.get("title_uz")),
        is_promo=_bool(item.get("is_promo")) is True,
        is_mini_loan=_bool(item.get("is_mini_loan")) is True,
        client_photo_upload=_bool(item.get("client_photo_upload")) is True,
        error_message=httpclient.safe_text(item.get("error_message"), 160),
    )


def parse_tariffs(data: Any) -> list[Tariff]:
    """``orders/calculate`` data → the readable tariffs. An entry that cannot be read is skipped (a stray
    promo must not break checkout); a non-empty list with no readable entry is an unreadable answer."""
    what = "Nasiya orders/calculate"
    if not isinstance(data, list):
        raise _unexpected(what, "data is not a list of tariffs")
    tariffs = [t for t in (_parse_tariff(item) for item in data) if t is not None]
    if data and not tariffs:
        raise _unexpected(what, "no readable tariff")
    return tariffs


def contract_id_of(paymart_client: Any) -> int | None:
    """The contract id inside ``paymart_client`` of ``POST /api/v1/orders``.

    # OPEN QUESTION (Nasiya manager): the documentation does not describe ``paymart_client``; the contract id
    # is "somewhere in it". Assumed: ``paymart_client["contract_id"]``, else ``paymart_client["id"]``;
    # confirm / check-status / cancel all take that same id.
    """
    if not isinstance(paymart_client, dict):
        return None
    for key in ("contract_id", "id"):
        found = positive_id(paymart_client.get(key))
        if found is not None:
            return found
    return None


def parse_contract(data: Any) -> Contract:
    """``POST /api/v1/orders`` data → :class:`Contract`; :class:`NasiyaUnexpectedAnswer` when the contract id
    (see :func:`contract_id_of`) or the https signing link is missing."""
    what = "Nasiya orders"
    if not isinstance(data, dict):
        raise _unexpected(what, "answer without data")
    client = data.get("paymart_client")
    contract_id = contract_id_of(client)
    if contract_id is None:
        raise _unexpected(what, "no contract id in paymart_client")
    webview = data.get("webview_path")
    if not https_url(webview):
        raise _unexpected(what, "no https signing link", contract_id=contract_id)
    # OPEN QUESTION (Nasiya manager): ``paymart_client`` may also carry Nasiya's own order id; kept as
    # ``order_id`` when it is there and differs in name (``order_id``), never used as the contract id.
    pdf = data.get("client_act_pdf")
    return Contract(
        contract_id=contract_id,
        webview_path=str(webview),
        order_id=positive_id(client.get("order_id")) if isinstance(client, dict) else None,
        client_act_pdf=_text(pdf, 2083) or None,
    )


def parse_contract_status(data: Any, contract_id: int) -> ContractStatus:
    """``contracts/check-status`` data → :class:`ContractStatus` for ``contract_id``."""
    what = "Nasiya contracts/check-status"
    if not isinstance(data, dict):
        raise _unexpected(what, "answer without data")
    status = _int(data.get("contract_status"))
    signed = _bool(data.get("is_signed"))
    if status is None or signed is None:
        raise _unexpected(what, "answer without contract_status / is_signed")
    # OPEN QUESTION (Nasiya manager): the answer has both ``id`` and ``contract_id``. ``contract_id`` is read
    # as the echo of the id we asked for; ``id`` (probably Nasiya's own row id) is ignored.
    echoed = data.get("contract_id")
    if echoed is not None and positive_id(echoed) != contract_id:
        raise _unexpected(what, "answer for another contract")
    return ContractStatus(contract_id=contract_id, contract_status=status, is_signed=signed)


def parse_confirmation(data: Any, contract_id: int) -> Confirmation:
    """``contracts/confirm`` data → :class:`Confirmation`; the act link is optional (``data`` may be
    empty)."""
    pdf = data.get("client_act_pdf") if isinstance(data, dict) else None
    return Confirmation(contract_id=contract_id, client_act_pdf=_text(pdf, 2083) or None)


def parse_sms_challenge(data: Any) -> SmsChallenge:
    what = "Nasiya send-code-sms"
    if not isinstance(data, dict):
        raise _unexpected(what, "answer without data")
    hashed = data.get("hashed")
    registered = _bool(data.get("is_registered"))
    if not isinstance(hashed, str) or not hashed.strip() or registered is None:
        raise _unexpected(what, "answer without hashed / is_registered")
    return SmsChallenge(hashed=hashed.strip()[:512], is_registered=registered)


def parse_sms_check(data: Any) -> SmsCheck:
    what = "Nasiya check-code-sms"
    if not isinstance(data, dict):
        raise _unexpected(what, "answer without data")
    contract_id = positive_id(data.get("contract_id"))
    if contract_id is None:
        raise _unexpected(what, "answer without a contract id")
    return SmsCheck(contract_id=contract_id, message=httpclient.safe_text(data.get("message"), 160))
