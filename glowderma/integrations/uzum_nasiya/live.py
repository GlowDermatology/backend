"""Live Uzum Nasiya adapter (``UZUM_NASIYA_MODE=live``; Uzum Nasiya Partner API 1.0.2).

Every call is ``POST {UZUM_NASIYA_BASE_URL}<path>`` with a JSON body and ``Authorization: Bearer <token>``.
Nasiya can report a failure **with HTTP 200** (``status: "error"`` or a non-zero ``response_code``), so the
body is read before an answer is trusted. Failure mapping:

* the request provably never left, or Nasiya says it did not process it (a redirect, never followed;
  401/403/408/425/429; ``response_code`` 6001, the request limit) -> :class:`NasiyaNotProcessed`;
* no usable answer after the request may have left (timeout, broken body), HTTP 5xx or ``response_code`` 1000
  (technical error) -> :class:`NasiyaUnavailable` (outcome unknown); a body or an answer the adapter cannot
  read -> :class:`NasiyaUnexpectedAnswer` (also unknown);
* any other error (4004, 4005, 4009, 4010, 5003, 5005, an unknown code, ``status: "error"`` without a code,
  another 4xx) -> :class:`NasiyaRejected` (``str(response_code)``, Nasiya's error ``type`` or
  ``http_<status>``; the message has its digit runs masked).

Nothing is ever resent after the request may have left (``POST /api/v1/orders`` has no idempotency key).
Nothing secret is logged: not the token, not a body (``httpclient`` logs the path and the status only).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

import httpx
from django.conf import settings

from .. import httpclient
from . import protocol
from .ports import (
    CUSTOMER_TIMEOUT_SECONDS,
    WORKER_TIMEOUT_SECONDS,
    Buyer,
    CalcLine,
    Confirmation,
    Contract,
    ContractLine,
    ContractStatus,
    NasiyaNotProcessed,
    NasiyaRejected,
    NasiyaUnavailable,
    NasiyaUnexpectedAnswer,
    SmsChallenge,
    SmsCheck,
    Tariff,
)

logger = logging.getLogger(__name__)
PROVIDER = "uzum_nasiya"
MAX_LINES = 50
MAX_TEXT = 255


class LiveUzumNasiya:
    name = "uzum_nasiya"

    def __init__(
        self,
        *,
        base_url: str,
        token: str,
        category_id: int,
        unit_id: int,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.category_id = category_id
        self.unit_id = unit_id
        self.transport = transport

    @classmethod
    def from_settings(cls) -> LiveUzumNasiya:
        return cls(
            base_url=str(settings.UZUM_NASIYA_BASE_URL),
            token=str(settings.UZUM_NASIYA_TOKEN),
            category_id=int(settings.UZUM_NASIYA_CATEGORY_ID),
            unit_id=int(settings.UZUM_NASIYA_UNIT_ID),
        )

    def is_configured(self) -> bool:
        return bool(
            self.base_url.startswith("https://")
            and self.token.strip()
            and self.category_id > 0
            and self.unit_id > 0
        )

    # --- helpers --------------------------------------------------------------------------------------------

    def _headers(self) -> dict[str, str]:
        return {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.token}",
        }

    def _post(self, path: str, body: dict[str, Any], *, what: str, seconds: float) -> Any:
        """The ``data`` of a successful answer (see the module docstring for every other outcome)."""
        deadline = httpclient.Deadline(seconds)
        try:
            with httpclient.new_client(self.transport) as http:
                answer = httpclient.send(
                    http,
                    "POST",
                    f"{self.base_url}{path}",
                    provider=PROVIDER,
                    deadline=deadline,
                    json=body,
                    headers=self._headers(),
                )
        except httpclient.TransportFailure as exc:
            if not exc.sent:
                raise NasiyaNotProcessed(f"{what}: {exc}") from exc
            raise NasiyaUnavailable(f"{what}: {exc}") from exc
        if answer.status in (401, 403):
            logger.error("uzum_nasiya.auth_failed status=%s (check UZUM_NASIYA_TOKEN)", answer.status)
        if answer.not_processed:
            raise NasiyaNotProcessed(f"{what}: HTTP {answer.status} (not processed)")
        if answer.status >= 500:
            raise NasiyaUnavailable(f"{what}: HTTP {answer.status}")
        envelope = protocol.read_envelope(answer.data)
        if envelope is None:
            if answer.ok:
                raise NasiyaUnexpectedAnswer(f"{what}: answer that is not a JSON object")
            raise NasiyaRejected(f"http_{answer.status}")
        if not envelope.code_readable:
            raise NasiyaUnexpectedAnswer(f"{what}: response_code we cannot read")
        code = envelope.response_code
        failed = envelope.status == "error" or code not in (None, protocol.RC_OK)
        if failed:
            self._raise_failure(what, envelope)
        if not answer.ok:
            raise NasiyaRejected(f"http_{answer.status}")
        if envelope.status != "success":
            raise NasiyaUnexpectedAnswer(f"{what}: answer without a success status")
        return envelope.data

    @staticmethod
    def _raise_failure(what: str, envelope: protocol.Envelope) -> None:
        code = envelope.response_code
        if code in protocol.NOT_PROCESSED_CODES:
            raise NasiyaNotProcessed(f"{what}: Nasiya response_code {code} (request limit)")
        if code in protocol.RETRYABLE_CODES:
            raise NasiyaUnavailable(f"{what}: Nasiya response_code {code}")
        if code == protocol.RC_ACCESS_DENIED:
            logger.error("uzum_nasiya.auth_failed response_code=5003 (partner access denied)")
        label = str(code) if code not in (None, protocol.RC_OK) else (envelope.error_type or "error")
        raise NasiyaRejected(label, envelope.error_text, response_code=code)

    @staticmethod
    def _phone(phone: str) -> str:
        if not protocol.is_uz_phone(phone):
            raise NasiyaRejected("invalid_phone", "a phone is +998 followed by nine digits")
        return phone

    @staticmethod
    def _contract_id(contract_id: int) -> int:
        if isinstance(contract_id, bool) or not isinstance(contract_id, int) or contract_id <= 0:
            raise NasiyaRejected("invalid_request", "not a Nasiya contract id")
        return contract_id

    # --- port -----------------------------------------------------------------------------------------------

    def check_buyer(self, phone: str) -> Buyer:
        body = {"phone": protocol.phone_to_int(self._phone(phone))}  # an integer, not text
        data = self._post(
            protocol.PATH_BUYER_CHECK,
            body,
            what="Nasiya buyers/check-status",
            seconds=CUSTOMER_TIMEOUT_SECONDS,
        )
        return protocol.parse_buyer(data)

    def calculate(self, buyer_id: int, lines: Sequence[CalcLine]) -> list[Tariff]:
        if isinstance(buyer_id, bool) or not isinstance(buyer_id, int) or buyer_id <= 0:
            raise NasiyaRejected("invalid_request", "not a Nasiya buyer id")
        if not lines or len(lines) > MAX_LINES:
            raise NasiyaRejected("invalid_request", f"a calculation needs 1-{MAX_LINES} products")
        try:
            products = [
                {
                    "product_id": line.product_id,
                    "price": protocol.to_wire_price(line.price),
                    "amount": self._amount(line.amount),
                }
                for line in lines
            ]
        except ValueError as exc:
            raise NasiyaRejected("invalid_request", str(exc)) from exc
        data = self._post(
            protocol.PATH_CALCULATE,
            {"user_id": buyer_id, "products": products},
            what="Nasiya orders/calculate",
            seconds=CUSTOMER_TIMEOUT_SECONDS,
        )
        return protocol.parse_tariffs(data)

    def create_contract(
        self,
        *,
        buyer_id: int,
        tariff: str,
        ext_order_id: str,
        lines: Sequence[ContractLine],
        callback_url: str | None = None,
    ) -> Contract:
        if not self.is_configured():
            raise NasiyaNotProcessed("Uzum Nasiya is not configured (token, https base URL, category, unit)")
        if isinstance(buyer_id, bool) or not isinstance(buyer_id, int) or buyer_id <= 0:
            raise NasiyaRejected("invalid_request", "not a Nasiya buyer id")
        if not tariff.strip() or not ext_order_id.strip() or len(ext_order_id) > MAX_TEXT:
            raise NasiyaRejected("invalid_request", "a contract needs a tariff and our order reference")
        if not lines or len(lines) > MAX_LINES:
            raise NasiyaRejected("invalid_request", f"a contract needs 1-{MAX_LINES} cart lines")
        if callback_url is not None and not protocol.https_url(callback_url):
            raise NasiyaRejected("invalid_url", "the return URL must be https")
        try:
            products = [self._contract_line(line) for line in lines]
        except ValueError as exc:
            raise NasiyaRejected("invalid_request", str(exc)) from exc
        body: dict[str, Any] = {
            "user_id": buyer_id,
            "period": tariff.strip(),
            "ext_order_id": ext_order_id.strip(),
            "products": products,
        }
        if callback_url is not None:
            body["callback"] = callback_url
        data = self._post(protocol.PATH_CREATE, body, what="Nasiya orders", seconds=CUSTOMER_TIMEOUT_SECONDS)
        return protocol.parse_contract(data)

    def contract_status(self, contract_id: int) -> ContractStatus:
        contract_id = self._contract_id(contract_id)
        data = self._post(
            protocol.PATH_CONTRACT_STATUS,
            {"contract_id": contract_id},
            what="Nasiya contracts/check-status",
            seconds=WORKER_TIMEOUT_SECONDS,
        )
        return protocol.parse_contract_status(data, contract_id)

    def confirm_contract(self, contract_id: int) -> Confirmation:
        contract_id = self._contract_id(contract_id)
        data = self._post(
            protocol.PATH_CONFIRM,
            {"contract_id": contract_id},
            what="Nasiya contracts/confirm",
            seconds=WORKER_TIMEOUT_SECONDS,
        )
        return protocol.parse_confirmation(data, contract_id)

    def cancel_contract(self, contract_id: int) -> None:
        contract_id = self._contract_id(contract_id)
        self._post(
            protocol.PATH_CANCEL,
            {"contract_id": contract_id},
            what="Nasiya contracts/cancel",
            seconds=WORKER_TIMEOUT_SECONDS,
        )

    def send_sms_code(self, phone: str, contract_id: int) -> SmsChallenge:
        body = {
            "phone": protocol.phone_to_str(self._phone(phone)),
            "contract_id": self._contract_id(contract_id),
        }
        data = self._post(
            protocol.PATH_SMS_SEND, body, what="Nasiya send-code-sms", seconds=CUSTOMER_TIMEOUT_SECONDS
        )
        return protocol.parse_sms_challenge(data)

    def check_sms_code(self, phone: str, contract_id: int, code: str) -> SmsCheck:
        if not code.isascii() or not code.isdigit() or not 3 <= len(code) <= 8:
            raise NasiyaRejected("invalid_request", "a code is three to eight digits")
        body = {
            "phone": protocol.phone_to_str(self._phone(phone)),
            "contract_id": self._contract_id(contract_id),
            "code": code,
        }
        data = self._post(
            protocol.PATH_SMS_CHECK, body, what="Nasiya check-code-sms", seconds=CUSTOMER_TIMEOUT_SECONDS
        )
        return protocol.parse_sms_check(data)

    # --- request lines --------------------------------------------------------------------------------------

    @staticmethod
    def _amount(amount: int) -> int:
        if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
            raise ValueError("a quantity is a positive whole number")
        return amount

    def _contract_line(self, line: ContractLine) -> dict[str, Any]:
        name = line.name.strip()
        if not name:
            raise ValueError("a cart line needs a name")
        product: dict[str, Any] = {
            "amount": self._amount(line.amount),
            "name": name[:MAX_TEXT],
            "price": protocol.to_wire_price(line.price),
            # OPEN QUESTION (Nasiya manager): a category and a unit are mandatory on every line and we have
            # none per Product yet: one configured pair (UZUM_NASIYA_CATEGORY_ID / UZUM_NASIYA_UNIT_ID) is
            # applied to every line.
            "category": self.category_id,
            "unit_id": self.unit_id,
        }
        if line.product_id is not None:
            product["product_id"] = line.product_id
        if line.imei:
            product["imei"] = line.imei
        return product
