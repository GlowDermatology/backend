"""Deterministic Uzum Nasiya for tests, the demo seed and local end-to-end runs (``UZUM_NASIYA_MODE=fake``).

The fake keeps its "Nasiya database" (created contracts) in the Django cache
(``uzum_nasiya:fake:contract:<id>``), so the web process that creates a contract and the worker that asks for
its status see the same contract under the local settings (Redis). Scenario switches
(``Order.metadata["fake"]["uzum_nasiya"]``; integers may come as digit text):

* ``buyer``: an integer buyer status (default ``4``, verified); ``"down"`` -> :class:`NasiyaNotProcessed`;
  ``"unknown"`` -> :class:`NasiyaUnavailable`. ``balance``: the available limit in so'm (default
  :data:`DEFAULT_BALANCE`);
* ``tariffs``: ``"down"`` -> :class:`NasiyaUnavailable`; ``"empty"`` -> no tariff. By default 3, 6 and 12
  months are priced, the 12-month plan is never available, and a plan whose total exceeds the balance is not
  available either;
* ``create``: ``"down"`` -> :class:`NasiyaNotProcessed`; ``"unknown"`` -> the contract is made but
  :class:`NasiyaUnavailable` is raised (the answer was lost); ``"rejected"`` -> ``NasiyaRejected("4005")``;
* ``status``: ``"down"`` -> :class:`NasiyaUnavailable`; an integer -> that ``contract_status`` is reported
  whatever the contract's own state;
* ``confirm``: absent / ``"ok"``; ``"4009"`` / ``"4010"`` -> that refusal; ``"1000"`` ->
  :class:`NasiyaUnavailable` (technical error, nothing applied); ``"down"`` -> :class:`NasiyaNotProcessed`;
* ``cancel``: absent / ``"ok"``; ``"4009"`` -> that refusal; ``"unknown"`` -> applied, then
  :class:`NasiyaUnavailable`; ``"down"`` -> :class:`NasiyaNotProcessed`;
* ``sms``: ``"down"`` -> :class:`NasiyaUnavailable`; the code :data:`SMS_CODE` is the only one accepted.

:func:`sign` plays the customer signing in the WebView (tests, ``dev/.../simulate/``); a real confirm needs a
signed contract (4009 otherwise), a second confirm is 4010, and a cancelled contract can be neither confirmed
nor cancelled again (4009). Under the local/test settings every call is recorded in :data:`calls`; under the
production settings nothing is.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from django.core.cache import cache

from glowderma.core import integration_modes
from glowderma.integrations import httpclient

from . import protocol
from .ports import (
    BUYER_NEEDS_REGISTRATION,
    BUYER_VERIFIED,
    Buyer,
    CalcLine,
    Confirmation,
    Contract,
    ContractLine,
    ContractStatus,
    NasiyaNotProcessed,
    NasiyaRejected,
    NasiyaUnavailable,
    SmsChallenge,
    SmsCheck,
    Tariff,
)

KEY = "uzum_nasiya:fake:contract:{}"
SEQUENCE_KEY = "uzum_nasiya:fake:sequence"
TTL_SECONDS = 7 * 24 * 3600
DEFAULT_BALANCE = 50_000_000
SMS_CODE = "111111"
FIRST_CONTRACT_ID = 710_000_000
# Markup per month of the installment (percent of the origin) and the plans the fake prices.
MARKUP_PERCENT_PER_MONTH = 3
PERIODS = (3, 6, 12)
UNAVAILABLE_PERIOD = 12
calls: list[tuple[str, str]] = []
_keys: set[str] = set()


def reset() -> None:
    """Forget every fake contract and recorded call (tests)."""
    cache.delete_many([*_keys, SEQUENCE_KEY])
    _keys.clear()
    calls.clear()


def _record(method: str, ref: str) -> None:
    if integration_modes.dev_features_allowed():
        calls.append((method, ref))


def _load(contract_id: int) -> dict[str, Any] | None:
    value = cache.get(KEY.format(contract_id))
    return value if isinstance(value, dict) else None


def _save(contract: dict[str, Any]) -> None:
    key = KEY.format(contract["contract_id"])
    _keys.add(key)
    cache.set(key, contract, timeout=TTL_SECONDS)


def _next_id() -> int:
    cache.add(SEQUENCE_KEY, FIRST_CONTRACT_ID, timeout=TTL_SECONDS)
    _keys.add(SEQUENCE_KEY)
    return int(cache.incr(SEQUENCE_KEY))


def sign(contract_id: int) -> None:
    """The customer signed in the WebView: ``is_signed`` (a no-op for an unknown or cancelled contract)."""
    contract = _load(contract_id)
    if contract is None or contract["contract_status"] == protocol.CONTRACT_CANCELLED:
        return
    contract["is_signed"] = True
    _save(contract)


def set_status(contract_id: int, contract_status: int) -> None:
    """Move a contract to ``contract_status`` (overdue, closed, ... for a test)."""
    contract = _load(contract_id)
    if contract is None:
        return
    contract["contract_status"] = contract_status
    _save(contract)


def _code(value: object) -> int | None:
    return httpclient.int_code(value)


def _tariff(period: int, origin: int, balance: int) -> Tariff:
    total = origin + origin * MARKUP_PERCENT_PER_MONTH * period // 100
    month = -(-total // period)
    available = period != UNAVAILABLE_PERIOD and total <= balance
    return Tariff(
        tariff=f"{period} Default",
        tariff_name=f"{period} oy",
        period_months=period,
        available=available,
        status=0 if available else 1,
        total=Decimal(total),
        origin=Decimal(origin),
        month=Decimal(month),
        deposit=Decimal(0),
        total_without_promo=Decimal(total),
        origin_promo=Decimal(origin),
        balance=Decimal(balance),
        title_ru=f"{period} мес.",
        title_uz=f"{period} oy",
        error_message="" if available else "Tariff is not available for this buyer (fake)",
    )


class FakeUzumNasiya:
    name = "uzum_nasiya"

    def __init__(self, scenario: Mapping[str, Any] | None = None) -> None:
        self.scenario: Mapping[str, Any] = scenario or {}

    def is_configured(self) -> bool:
        return True

    def _balance(self) -> int:
        value = _code(self.scenario.get("balance"))
        return value if value is not None and value >= 0 else DEFAULT_BALANCE

    # --- buyer and tariffs ----------------------------------------------------------------------------------

    def check_buyer(self, phone: str) -> Buyer:
        _record("check_buyer", "buyer")
        outcome = self.scenario.get("buyer")
        if outcome == "down":
            raise NasiyaNotProcessed("Uzum Nasiya did not answer (fake: down)")
        if outcome == "unknown":
            raise NasiyaUnavailable("Uzum Nasiya did not answer (fake: unknown)")
        digits = protocol.phone_to_str(phone)  # ValueError for a phone we would never send
        status = _code(outcome)
        if status is None:
            status = protocol.BUYER_OK
        category = protocol.classify_buyer_status(status)
        buyer_id = None if status == protocol.BUYER_NOT_FOUND else int(digits[-9:])
        balance = self._balance() if category == BUYER_VERIFIED else 0
        return Buyer(
            status=status,
            category=category,
            buyer_id=buyer_id,
            has_limit=balance > 0,
            balance=Decimal(balance),
            available_periods=tuple(str(period) for period in PERIODS) if category == BUYER_VERIFIED else (),
            webview=(
                f"https://nasiya.test/register/{buyer_id or 0}"
                if category == BUYER_NEEDS_REGISTRATION
                else None
            ),
        )

    def calculate(self, buyer_id: int, lines: Sequence[CalcLine]) -> list[Tariff]:
        _record("calculate", str(buyer_id))
        outcome = self.scenario.get("tariffs")
        if outcome == "down":
            raise NasiyaUnavailable("Uzum Nasiya did not answer (fake: tariffs down)")
        if not lines:
            raise NasiyaRejected("invalid_request", "a calculation needs products")
        if outcome == "empty":
            return []
        origin = sum(protocol.to_wire_price(line.price) * line.amount for line in lines)
        balance = self._balance()
        return [_tariff(period, origin, balance) for period in PERIODS]

    # --- the contract ---------------------------------------------------------------------------------------

    def create_contract(
        self,
        *,
        buyer_id: int,
        tariff: str,
        ext_order_id: str,
        lines: Sequence[ContractLine],
        callback_url: str | None = None,
    ) -> Contract:
        _record("create_contract", ext_order_id)
        outcome = self.scenario.get("create")
        if outcome == "down":
            raise NasiyaNotProcessed("Uzum Nasiya did not answer (fake: down)")
        if outcome == "rejected":
            raise NasiyaRejected(
                str(protocol.RC_INVALID_CONTRACT), "Invalid contract data (fake)", response_code=4005
            )
        if not lines:
            raise NasiyaRejected("invalid_request", "a contract needs cart lines")
        origin = sum(protocol.to_wire_price(line.price) * line.amount for line in lines)
        plan = next(
            (
                t
                for t in (_tariff(period, origin, self._balance()) for period in PERIODS)
                if t.tariff == tariff
            ),
            None,
        )
        if plan is None or not plan.available:
            raise NasiyaRejected(
                str(protocol.RC_INVALID_CONTRACT), "Tariff is not available (fake)", response_code=4005
            )
        contract_id = _next_id()
        _save(
            {
                "contract_id": contract_id,
                "buyer_id": buyer_id,
                "ext_order_id": ext_order_id,
                "tariff": tariff,
                "total": int(plan.total),
                "contract_status": protocol.CONTRACT_UNCONFIRMED,
                "is_signed": False,
            }
        )
        if outcome == "unknown":
            raise NasiyaUnavailable("Uzum Nasiya did not answer after the contract was sent (fake: unknown)")
        return Contract(
            contract_id=contract_id,
            webview_path=f"https://nasiya.test/sign/{contract_id}/{uuid.uuid4().hex[:8]}",
            order_id=contract_id + 1_000_000,
        )

    def contract_status(self, contract_id: int) -> ContractStatus:
        _record("contract_status", str(contract_id))
        forced = self.scenario.get("status")
        if forced == "down":
            raise NasiyaUnavailable("Uzum Nasiya did not answer (fake: status down)")
        contract = _load(contract_id)
        if contract is None:
            raise NasiyaRejected(
                str(protocol.RC_CONTRACT_NOT_FOUND), "Contract not found (fake)", response_code=4004
            )
        status = _code(forced)
        return ContractStatus(
            contract_id=contract_id,
            contract_status=status if status is not None else int(contract["contract_status"]),
            is_signed=bool(contract["is_signed"]),
        )

    def confirm_contract(self, contract_id: int) -> Confirmation:
        _record("confirm_contract", str(contract_id))
        outcome = str(self.scenario.get("confirm") or "ok")
        if outcome == "down":
            raise NasiyaNotProcessed("Uzum Nasiya did not answer (fake: confirm down)")
        if outcome == "1000":
            raise NasiyaUnavailable("Uzum Nasiya technical error (fake: 1000)")
        if outcome in ("4009", "4010"):
            raise NasiyaRejected(
                outcome, f"Contract cannot be confirmed (fake: {outcome})", response_code=int(outcome)
            )
        contract = _load(contract_id)
        if contract is None:
            raise NasiyaRejected(
                str(protocol.RC_CONTRACT_NOT_FOUND), "Contract not found (fake)", response_code=4004
            )
        status = contract["contract_status"]
        if status == protocol.CONTRACT_ACTIVE:
            raise NasiyaRejected(
                str(protocol.RC_ALREADY_ACTIVATED), "Contract already activated (fake)", response_code=4010
            )
        if status != protocol.CONTRACT_UNCONFIRMED or not contract["is_signed"]:
            raise NasiyaRejected(
                str(protocol.RC_BAD_STATUS), "Contract is in an incorrect status (fake)", response_code=4009
            )
        contract["contract_status"] = protocol.CONTRACT_ACTIVE
        _save(contract)
        return Confirmation(
            contract_id=contract_id, client_act_pdf=f"https://nasiya.test/act/{contract_id}.pdf"
        )

    def cancel_contract(self, contract_id: int) -> None:
        _record("cancel_contract", str(contract_id))
        outcome = str(self.scenario.get("cancel") or "ok")
        if outcome == "down":
            raise NasiyaNotProcessed("Uzum Nasiya did not answer (fake: cancel down)")
        if outcome == "4009":
            raise NasiyaRejected(outcome, "Contract cannot be cancelled (fake: 4009)", response_code=4009)
        contract = _load(contract_id)
        if contract is None:
            raise NasiyaRejected(
                str(protocol.RC_CONTRACT_NOT_FOUND), "Contract not found (fake)", response_code=4004
            )
        if contract["contract_status"] in (protocol.CONTRACT_CANCELLED, protocol.CONTRACT_CLOSED):
            raise NasiyaRejected(
                str(protocol.RC_BAD_STATUS), "Contract is in an incorrect status (fake)", response_code=4009
            )
        contract["contract_status"] = protocol.CONTRACT_CANCELLED
        _save(contract)
        if outcome == "unknown":
            raise NasiyaUnavailable("Uzum Nasiya did not answer after the cancel was sent (fake: unknown)")

    # --- SMS ------------------------------------------------------------------------------------------------

    def send_sms_code(self, phone: str, contract_id: int) -> SmsChallenge:
        _record("send_sms_code", str(contract_id))
        protocol.phone_to_str(phone)
        if self.scenario.get("sms") == "down":
            raise NasiyaUnavailable("Uzum Nasiya did not answer (fake: sms down)")
        if _load(contract_id) is None:
            raise NasiyaRejected(
                str(protocol.RC_CONTRACT_NOT_FOUND), "Contract not found (fake)", response_code=4004
            )
        return SmsChallenge(hashed=uuid.uuid4().hex, is_registered=True)

    def check_sms_code(self, phone: str, contract_id: int, code: str) -> SmsCheck:
        _record("check_sms_code", str(contract_id))
        protocol.phone_to_str(phone)
        if self.scenario.get("sms") == "down":
            raise NasiyaUnavailable("Uzum Nasiya did not answer (fake: sms down)")
        if _load(contract_id) is None:
            raise NasiyaRejected(
                str(protocol.RC_CONTRACT_NOT_FOUND), "Contract not found (fake)", response_code=4004
            )
        if code != SMS_CODE:
            raise NasiyaRejected("invalid_code", "The code is wrong (fake)")
        return SmsCheck(contract_id=contract_id, message="OK")
