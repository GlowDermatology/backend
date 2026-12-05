"""The Uzum Nasiya port (Uzum Nasiya Partner API 1.0.2, developer.uzumbank.uz/en/nasiya).

Nasiya sells an order in installments: we check the **buyer** by phone, ask for the **tariffs**
(``calculate``) the cart qualifies for, create a **contract** (``POST /api/v1/orders``: the answer carries
the signing WebView) and send the customer there to sign. Once ``contract_status`` shows the contract signed
we **confirm** it (it becomes active and Nasiya pays us); a contract nobody signs is **cancelled** (full
cancel only). ``POST /api/v1/orders`` has no idempotency key: the adapter never resends a create that may
have left. Every call is a ``POST`` with a Bearer token; HTTP 200 can still carry ``status: "error"`` or a
non-zero ``response_code``, so the live adapter reads the body before it trusts an answer.

``registry.get_uzum_nasiya(scenario)`` picks the adapter from ``settings.UZUM_NASIYA_MODE`` (default ``fake``,
never ``INTEGRATIONS_MODE``). Amounts at this port are whole **so'm** (our money); the single place that
decides how they travel on the wire is :func:`.protocol.to_wire_price`. Phones are our E.164 ``+998XXXXXXXXX``
(:func:`.protocol.phone_to_int` / :func:`.protocol.phone_to_str` convert them for the wire).

Errors: :class:`NasiyaUnavailable`: no usable answer, the outcome is unknown (``sent`` is false only when the
request provably never left); :class:`NasiyaNotProcessed` (a subclass): Nasiya did not process the request,
nothing happened, safe to repeat; :class:`NasiyaUnexpectedAnswer` (a subclass): Nasiya answered but the answer
cannot be read (a create may then have made a contract: ``contract_id`` is set when the answer named it);
:class:`NasiyaRejected`: a definitive refusal with Nasiya's ``response_code`` as text (``"4009"``), its error
``type``, ``http_<status>`` or one of our own pre-send codes (``invalid_phone``, ``invalid_request``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Protocol

# Customer-facing calls wait for the answer: a shorter bound than the workers' calls.
CUSTOMER_TIMEOUT_SECONDS = 4.0
WORKER_TIMEOUT_SECONDS = 10.0

# How a buyer may proceed (see ``protocol.classify_buyer_status``).
BUYER_VERIFIED = "verified"  # status 4: the only one that can buy
BUYER_NEEDS_REGISTRATION = "needs_registration"  # show ``webview``: register, add a card, upload documents
BUYER_REFUSED = "refused"  # blocked, blacklisted, in debt or "call the centre": nothing to do here


@dataclass(frozen=True, slots=True)
class Buyer:
    """``buyers/check-status``. ``status`` is Nasiya's own integer and ``category`` our classification of it
    (an unknown status is never ``verified``); ``buyer_id`` is ``None`` for a buyer Nasiya does not know;
    ``balance`` is the available limit in so'm as Nasiya reports it; ``webview`` is the registration WebView
    (https only, else ``None``)."""

    status: int
    category: str
    buyer_id: int | None = None
    has_limit: bool = False
    balance: Decimal | None = None
    available_periods: tuple[str, ...] = ()
    is_in_black_list: bool = False
    has_overdue_contracts: bool = False
    custom_discount: Decimal | None = None
    webview: str | None = None

    @property
    def can_buy(self) -> bool:
        return (
            self.category == BUYER_VERIFIED
            and self.buyer_id is not None
            and not self.is_in_black_list
            and not self.has_overdue_contracts
        )


@dataclass(frozen=True, slots=True)
class CalcLine:
    """One product of ``orders/calculate``: our product id, the unit price in so'm and the quantity."""

    product_id: int
    price: int
    amount: int


@dataclass(frozen=True, slots=True)
class ContractLine:
    """One cart line of a contract: ``price`` is the unit price in so'm. The category and unit ids Nasiya
    wants on every line are configured, not ours (``UZUM_NASIYA_CATEGORY_ID`` / ``UZUM_NASIYA_UNIT_ID``)."""

    name: str
    price: int
    amount: int
    product_id: int | None = None
    imei: str | None = None


@dataclass(frozen=True, slots=True)
class Tariff:
    """One installment plan of ``orders/calculate`` (money as Nasiya reports it, ``Decimal``, so'm).
    ``tariff`` is the id ``create_contract`` takes as ``period``; ``available`` is true only for
    ``is_available`` with ``status`` 0."""

    tariff: str
    tariff_name: str
    period_months: int
    available: bool
    status: int
    total: Decimal
    origin: Decimal | None
    month: Decimal
    deposit: Decimal | None = None
    total_without_promo: Decimal | None = None
    origin_promo: Decimal | None = None
    balance: Decimal | None = None
    custom_discount: Decimal | None = None
    first_payment_date: date | None = None
    title_ru: str = ""
    title_uz: str = ""
    is_promo: bool = False
    is_mini_loan: bool = False
    client_photo_upload: bool = False
    error_message: str = ""


@dataclass(frozen=True, slots=True)
class Contract:
    """A created contract. ``contract_id`` is what confirm / status / cancel take (see the OPEN QUESTION in
    :mod:`.protocol`); ``order_id`` is Nasiya's own order id when the answer has one; ``webview_path`` is the
    signing WebView (https); ``client_act_pdf`` the act when already given."""

    contract_id: int
    webview_path: str
    order_id: int | None = None
    client_act_pdf: str | None = None


@dataclass(frozen=True, slots=True)
class ContractStatus:
    """``contracts/check-status``. ``contract_status``: 0 unconfirmed, 1 active, 2 moderation, 3 overdue 60+,
    4 overdue 30+, 5 cancelled, 9 closed (an unknown integer is passed on, never read as active)."""

    contract_id: int
    contract_status: int
    is_signed: bool


@dataclass(frozen=True, slots=True)
class Confirmation:
    """``contracts/confirm``: the contract is active; ``client_act_pdf`` is the act (a link) when given."""

    contract_id: int
    client_act_pdf: str | None = None


@dataclass(frozen=True, slots=True)
class SmsChallenge:
    """``send-code-sms``: ``hashed`` is Nasiya's token for the code, ``is_registered`` whether the phone is a
    registered buyer."""

    hashed: str
    is_registered: bool


@dataclass(frozen=True, slots=True)
class SmsCheck:
    """``check-code-sms``: the contract the code was accepted for and Nasiya's message."""

    contract_id: int
    message: str


class NasiyaError(Exception):
    """Base class of the typed Uzum Nasiya failures."""


class NasiyaUnavailable(NasiyaError):
    """No usable answer; the outcome of a call in flight is unknown unless ``sent`` is false."""

    def __init__(self, message: str, *, sent: bool = True) -> None:
        super().__init__(message)
        self.sent = sent


class NasiyaNotProcessed(NasiyaUnavailable):
    """Nasiya did not process the request (a redirect, 401/403/408/425/429, ``response_code`` 6001) or it
    never left: repeat later."""

    def __init__(self, message: str) -> None:
        super().__init__(message, sent=False)


class NasiyaUnexpectedAnswer(NasiyaUnavailable):
    """Nasiya answered, but the answer cannot be read (a missing id, a wrong type, an unknown envelope). The
    request left, so the outcome is unknown; ``contract_id`` is set when a create's answer named the contract
    it made but lacked something else (the caller can cancel that contract)."""

    def __init__(self, message: str, *, contract_id: int | None = None) -> None:
        super().__init__(message, sent=True)
        self.contract_id = contract_id


class NasiyaRejected(NasiyaError):
    """A definitive refusal. ``code`` is Nasiya's ``response_code`` as text (``"4009"``), its error ``type``,
    ``http_<status>`` or one of our own pre-send codes; ``response_code`` is the integer when there is
    one."""

    def __init__(self, code: str, message: str = "", *, response_code: int | None = None) -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.response_code = response_code


class UzumNasiya(Protocol):
    name: str

    def is_configured(self) -> bool:
        """Settings only, nothing is sent (the readiness probe)."""
        ...

    def check_buyer(self, phone: str) -> Buyer:
        """``buyers/check-status`` of ``phone`` (E.164 ``+998XXXXXXXXX``)."""
        ...

    def calculate(self, buyer_id: int, lines: Sequence[CalcLine]) -> list[Tariff]:
        """``orders/calculate``: the tariffs the cart qualifies for (some may be ``available=False``)."""
        ...

    def create_contract(
        self,
        *,
        buyer_id: int,
        tariff: str,
        ext_order_id: str,
        lines: Sequence[ContractLine],
        callback_url: str | None = None,
    ) -> Contract:
        """``POST /api/v1/orders``: a contract on ``tariff`` (a :attr:`Tariff.tariff` id) for ``lines``;
        ``ext_order_id`` is our order reference, ``callback_url`` the https URL the browser returns to after
        signing. No idempotency key: a lost answer is never resent by the adapter."""
        ...

    def contract_status(self, contract_id: int) -> ContractStatus:
        """``contracts/check-status``: the one source of truth for signing and activation."""
        ...

    def confirm_contract(self, contract_id: int) -> Confirmation:
        """``contracts/confirm``: activate a signed contract (4009 / 4010 are definitive refusals)."""
        ...

    def cancel_contract(self, contract_id: int) -> None:
        """``contracts/cancel``: cancel the contract in full."""
        ...

    def send_sms_code(self, phone: str, contract_id: int) -> SmsChallenge:
        """``send-code-sms``: Nasiya texts the buyer a confirmation code for the contract."""
        ...

    def check_sms_code(self, phone: str, contract_id: int, code: str) -> SmsCheck:
        """``check-code-sms``: verify the code the buyer typed."""
        ...
