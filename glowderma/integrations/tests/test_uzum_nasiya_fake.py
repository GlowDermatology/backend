"""The fake Uzum Nasiya, the registry and the readiness probe (Uzum Nasiya Partner API 1.0.2)."""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from django.test import override_settings

from glowderma.integrations import readiness as probe_module
from glowderma.integrations.uzum_nasiya import fake, protocol
from glowderma.integrations.uzum_nasiya.fake import FakeUzumNasiya
from glowderma.integrations.uzum_nasiya.live import LiveUzumNasiya
from glowderma.integrations.uzum_nasiya.ports import (
    BUYER_NEEDS_REGISTRATION,
    BUYER_REFUSED,
    BUYER_VERIFIED,
    CalcLine,
    ContractLine,
    NasiyaNotProcessed,
    NasiyaRejected,
    NasiyaUnavailable,
)
from glowderma.integrations.uzum_nasiya.registry import get_uzum_nasiya

PHONE = "+998901234567"
CART = [ContractLine(name="Serum", price=250_000, amount=2)]  # origin 500 000 so'm


@pytest.fixture(autouse=True)
def clean_fake() -> Iterator[None]:
    fake.reset()
    yield
    fake.reset()


def create(adapter: FakeUzumNasiya, tariff: str = "3 Default") -> int:
    return adapter.create_contract(buyer_id=1, tariff=tariff, ext_order_id="gd-41-x", lines=CART).contract_id


# --- buyer ------------------------------------------------------------------------------------------------


def test_the_default_buyer_is_verified_with_a_limit() -> None:
    buyer = FakeUzumNasiya().check_buyer(PHONE)
    assert buyer.category == BUYER_VERIFIED and buyer.can_buy and buyer.has_limit
    assert buyer.buyer_id == 901234567 and buyer.balance == Decimal(fake.DEFAULT_BALANCE)
    assert buyer.webview is None


@pytest.mark.parametrize(
    ("status", "category"),
    [(1, BUYER_NEEDS_REGISTRATION), (0, BUYER_NEEDS_REGISTRATION), (9, BUYER_REFUSED), ("13", BUYER_REFUSED)],
)
def test_the_buyer_status_scenario(status: object, category: str) -> None:
    buyer = FakeUzumNasiya({"buyer": status}).check_buyer(PHONE)
    assert buyer.category == category and not buyer.can_buy and not buyer.has_limit
    assert (buyer.webview is not None) is (category == BUYER_NEEDS_REGISTRATION)
    assert (buyer.buyer_id is None) is (status == 0)


def test_the_balance_scenario_and_the_failure_scenarios() -> None:
    assert FakeUzumNasiya({"balance": 1_000}).check_buyer(PHONE).balance == Decimal(1_000)
    with pytest.raises(NasiyaNotProcessed):
        FakeUzumNasiya({"buyer": "down"}).check_buyer(PHONE)
    with pytest.raises(NasiyaUnavailable):
        FakeUzumNasiya({"buyer": "unknown"}).check_buyer(PHONE)


def test_a_phone_we_would_never_send_is_refused() -> None:
    with pytest.raises(ValueError):
        FakeUzumNasiya().check_buyer("998901234567")


# --- tariffs ----------------------------------------------------------------------------------------------


def test_default_tariffs_are_3_6_and_12_months_with_the_12_unavailable() -> None:
    tariffs = FakeUzumNasiya().calculate(1, [CalcLine(product_id=1, price=250_000, amount=2)])
    assert [(t.tariff, t.period_months, t.available) for t in tariffs] == [
        ("3 Default", 3, True),
        ("6 Default", 6, True),
        ("12 Default", 12, False),
    ]
    three = tariffs[0]
    assert three.origin == Decimal(500_000) and three.total == Decimal(545_000)
    assert three.month == Decimal(181_667)  # rounded up
    assert tariffs[2].status == 1 and tariffs[2].error_message


def test_a_tariff_above_the_balance_is_unavailable() -> None:
    tariffs = FakeUzumNasiya({"balance": 560_000}).calculate(1, [CalcLine(1, 250_000, 2)])
    assert [t.available for t in tariffs] == [True, False, False]  # 3 months 545 000; 6 months 590 000


def test_the_tariff_scenarios() -> None:
    with pytest.raises(NasiyaUnavailable):
        FakeUzumNasiya({"tariffs": "down"}).calculate(1, [CalcLine(1, 5, 1)])
    assert FakeUzumNasiya({"tariffs": "empty"}).calculate(1, [CalcLine(1, 5, 1)]) == []


# --- the contract -----------------------------------------------------------------------------------------


def test_a_created_contract_is_unsigned_and_unconfirmed_until_the_customer_signs() -> None:
    adapter = FakeUzumNasiya()
    contract_id = create(adapter)
    contract = adapter.create_contract(buyer_id=1, tariff="6 Default", ext_order_id="gd-42-y", lines=CART)
    assert contract.contract_id == contract_id + 1  # ids are sequential
    assert contract.webview_path.startswith("https://nasiya.test/sign/")
    status = adapter.contract_status(contract_id)
    assert (status.contract_status, status.is_signed) == (protocol.CONTRACT_UNCONFIRMED, False)
    fake.sign(contract_id)
    assert adapter.contract_status(contract_id).is_signed
    assert fake.calls[0] == ("create_contract", "gd-41-x")


def test_the_contract_state_is_shared_through_the_cache_not_the_instance() -> None:
    contract_id = create(FakeUzumNasiya())
    fake.sign(contract_id)
    assert FakeUzumNasiya().contract_status(contract_id).is_signed  # another "process"


def test_an_unavailable_tariff_or_an_unknown_one_is_refused_with_4005() -> None:
    for tariff in ("12 Default", "99 Default"):
        with pytest.raises(NasiyaRejected) as refused:
            create(FakeUzumNasiya(), tariff)
        assert refused.value.code == "4005" and refused.value.response_code == 4005


@pytest.mark.parametrize(
    ("scenario", "error"),
    [
        ({"create": "down"}, NasiyaNotProcessed),
        ({"create": "rejected"}, NasiyaRejected),
        ({"create": "unknown"}, NasiyaUnavailable),
    ],
)
def test_create_scenarios(scenario: dict[str, str], error: type[Exception]) -> None:
    with pytest.raises(error):
        create(FakeUzumNasiya(scenario))


def test_a_lost_create_answer_still_leaves_the_contract_behind() -> None:
    with pytest.raises(NasiyaUnavailable):
        create(FakeUzumNasiya({"create": "unknown"}))
    # the orphan exists at "Nasiya" although nobody holds its id: nothing is resent
    assert [key for key in fake._keys if key != fake.SEQUENCE_KEY] == [
        fake.KEY.format(fake.FIRST_CONTRACT_ID + 1)
    ]


def test_the_status_scenarios() -> None:
    contract_id = create(FakeUzumNasiya())
    with pytest.raises(NasiyaUnavailable):
        FakeUzumNasiya({"status": "down"}).contract_status(contract_id)
    assert FakeUzumNasiya({"status": 3}).contract_status(contract_id).contract_status == 3
    assert (
        FakeUzumNasiya().contract_status(contract_id).contract_status == 0
    )  # the forced status changed nothing
    with pytest.raises(NasiyaRejected) as missing:
        FakeUzumNasiya().contract_status(1)
    assert missing.value.response_code == 4004


# --- confirm ----------------------------------------------------------------------------------------------


def test_confirm_needs_a_signature_activates_and_a_second_confirm_is_4010() -> None:
    adapter = FakeUzumNasiya()
    contract_id = create(adapter)
    with pytest.raises(NasiyaRejected) as unsigned:
        adapter.confirm_contract(contract_id)
    assert unsigned.value.response_code == 4009
    fake.sign(contract_id)
    confirmation = adapter.confirm_contract(contract_id)
    assert confirmation.client_act_pdf and adapter.contract_status(contract_id).contract_status == 1
    with pytest.raises(NasiyaRejected) as again:
        adapter.confirm_contract(contract_id)
    assert again.value.response_code == 4010


@pytest.mark.parametrize(
    ("outcome", "error", "code"),
    [
        ("4009", NasiyaRejected, 4009),
        ("4010", NasiyaRejected, 4010),
        ("1000", NasiyaUnavailable, None),
        ("down", NasiyaNotProcessed, None),
    ],
)
def test_confirm_scenarios(outcome: str, error: type[Exception], code: int | None) -> None:
    contract_id = create(FakeUzumNasiya())
    fake.sign(contract_id)
    with pytest.raises(error) as failure:
        FakeUzumNasiya({"confirm": outcome}).confirm_contract(contract_id)
    assert getattr(failure.value, "response_code", None) == code
    assert FakeUzumNasiya().contract_status(contract_id).contract_status == 0  # nothing was applied


# --- cancel -----------------------------------------------------------------------------------------------


def test_cancel_cancels_once_and_a_cancelled_contract_can_be_neither_confirmed_nor_cancelled() -> None:
    adapter = FakeUzumNasiya()
    contract_id = create(adapter)
    adapter.cancel_contract(contract_id)
    assert adapter.contract_status(contract_id).contract_status == protocol.CONTRACT_CANCELLED
    with pytest.raises(NasiyaRejected) as again:
        adapter.cancel_contract(contract_id)
    assert again.value.response_code == 4009
    with pytest.raises(NasiyaRejected) as confirm:
        adapter.confirm_contract(contract_id)
    assert confirm.value.response_code == 4009
    fake.sign(contract_id)  # signing a cancelled contract changes nothing
    assert not adapter.contract_status(contract_id).is_signed


@pytest.mark.parametrize(
    ("outcome", "error"),
    [("4009", NasiyaRejected), ("down", NasiyaNotProcessed), ("unknown", NasiyaUnavailable)],
)
def test_cancel_scenarios(outcome: str, error: type[Exception]) -> None:
    contract_id = create(FakeUzumNasiya())
    with pytest.raises(error):
        FakeUzumNasiya({"cancel": outcome}).cancel_contract(contract_id)
    expected = protocol.CONTRACT_CANCELLED if outcome == "unknown" else protocol.CONTRACT_UNCONFIRMED
    assert (
        FakeUzumNasiya().contract_status(contract_id).contract_status == expected
    )  # unknown: applied, then lost


def test_set_status_moves_a_contract_for_a_test() -> None:
    contract_id = create(FakeUzumNasiya())
    fake.set_status(contract_id, protocol.CONTRACT_CLOSED)
    assert FakeUzumNasiya().contract_status(contract_id).contract_status == 9
    with pytest.raises(NasiyaRejected):  # a closed contract cannot be cancelled
        FakeUzumNasiya().cancel_contract(contract_id)


# --- SMS --------------------------------------------------------------------------------------------------


def test_the_sms_code_is_checked_against_the_one_fake_code() -> None:
    adapter = FakeUzumNasiya()
    contract_id = create(adapter)
    assert adapter.send_sms_code(PHONE, contract_id).is_registered
    assert adapter.check_sms_code(PHONE, contract_id, fake.SMS_CODE).contract_id == contract_id
    with pytest.raises(NasiyaRejected) as wrong:
        adapter.check_sms_code(PHONE, contract_id, "000000")
    assert wrong.value.code == "invalid_code"
    with pytest.raises(NasiyaUnavailable):
        FakeUzumNasiya({"sms": "down"}).send_sms_code(PHONE, contract_id)
    with pytest.raises(NasiyaRejected):
        adapter.send_sms_code(PHONE, 1)  # unknown contract


def test_calls_are_recorded_only_under_the_local_and_test_settings() -> None:
    with override_settings(DEV_FEATURES_ALLOWED=False):
        create(FakeUzumNasiya())
    assert fake.calls == []


# --- registry and readiness -------------------------------------------------------------------------------


def test_the_registry_follows_uzum_nasiya_mode_and_ignores_integrations_mode() -> None:
    with override_settings(UZUM_NASIYA_MODE="fake", INTEGRATIONS_MODE="live"):
        adapter = get_uzum_nasiya({"create": "down"})
        assert isinstance(adapter, FakeUzumNasiya) and adapter.scenario == {"create": "down"}
    with override_settings(
        UZUM_NASIYA_MODE="live",
        INTEGRATIONS_MODE="fake",
        UZUM_NASIYA_BASE_URL="https://nasiya.example.uz/",
        UZUM_NASIYA_CATEGORY_ID=7,
        UZUM_NASIYA_UNIT_ID=3,
    ):
        live = get_uzum_nasiya({"create": "down"})
        assert isinstance(live, LiveUzumNasiya) and live.base_url == "https://nasiya.example.uz"
        assert (live.category_id, live.unit_id) == (7, 3)
    with override_settings(UZUM_NASIYA_MODE="sandbox"), pytest.raises(ValueError):
        get_uzum_nasiya()


def test_the_nasiya_settings_default_in_the_test_settings() -> None:
    from django.conf import settings

    assert settings.UZUM_NASIYA_MODE == "fake"
    assert settings.UZUM_NASIYA_BASE_URL == "https://merchants-api.uzumnasiya.uz"
    assert 600 <= settings.UZUM_NASIYA_SIGN_TIMEOUT_SECS <= 1800
    assert settings.UZUM_NASIYA_ORDER_PREFIX == "gd"


def test_readiness_probes_a_live_nasiya_by_token_https_base_category_and_unit() -> None:
    assert "uzum_nasiya" in probe_module.BUILDERS
    live: dict[str, Any] = {
        "UZUM_NASIYA_MODE": "live",
        "UZUM_NASIYA_BASE_URL": "https://nasiya.example.uz",
        "UZUM_NASIYA_CATEGORY_ID": 7,
        "UZUM_NASIYA_UNIT_ID": 3,
    }
    with override_settings(**live, UZUM_NASIYA_TOKEN=""):
        assert probe_module.adapter_configured("uzum_nasiya") is False
    with override_settings(**live, UZUM_NASIYA_TOKEN="tok"):  # noqa: S106
        assert probe_module.adapter_configured("uzum_nasiya") is True
    with override_settings(**{**live, "UZUM_NASIYA_UNIT_ID": 0}, UZUM_NASIYA_TOKEN="tok"):  # noqa: S106
        assert probe_module.adapter_configured("uzum_nasiya") is False
    with override_settings(**{**live, "UZUM_NASIYA_BASE_URL": "http://x"}, UZUM_NASIYA_TOKEN="tok"):  # noqa: S106
        assert probe_module.adapter_configured("uzum_nasiya") is False
