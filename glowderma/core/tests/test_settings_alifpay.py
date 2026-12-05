"""Alifpay settings (docs/integrations/alifpay.md): base validation, the local defaults, the production
live-only checks and the fake-mode guards."""

# ruff: noqa: F811 - the fixtures are imported from the settings tests and requested by name

from collections.abc import Callable
from types import ModuleType

import pytest
from django.core.exceptions import ImproperlyConfigured

from glowderma.core.tests.test_settings import (  # noqa: F401 - fixtures shared with the M1 settings tests
    load_fresh_production,
    production_env,
)
from glowderma.core.tests.test_settings_m2 import load_fresh_local  # noqa: F401

LIVE_ENV = {
    "ALIFPAY_MODE": "live",
    "ALIFPAY_API_BASE_URL": "https://api.alifpay.uz/v2",
    "ALIFPAY_CHECKOUT_BASE_URL": "https://checkout.alifpay.uz",
    "ALIFPAY_TOKEN": "alifpay-issued-token",
    "ALIFPAY_WEBHOOK_SECRET": "alifpay-issued-webhook-key",
    "ALIFPAY_WEBHOOK_BASE_URL": "https://api.glowderma.uz",
}


# --- base and local ---------------------------------------------------------------------------------------


def test_defaults(load_fresh_local: Callable[[], ModuleType]) -> None:
    local = load_fresh_local()
    assert local.ALIFPAY_MODE == "fake"
    assert local.ALIFPAY_API_BASE_URL == "https://api.alifpay.uz/v2"
    assert local.ALIFPAY_CHECKOUT_BASE_URL == "https://checkout.alifpay.uz"
    assert local.ALIFPAY_TOKEN == "" and local.ALIFPAY_WEBHOOK_BASE_URL == ""
    assert local.ALIFPAY_INVOICE_TIMEOUT_SECS == 900
    assert list(local.ALIFPAY_ALLOWED_IPS) == []
    assert local.ALIFPAY_WEBHOOK_SECRET == "local-alifpay-webhook-secret-at-least-32-characters"  # noqa: S105


def test_the_mode_never_inherits_integrations_mode(
    monkeypatch: pytest.MonkeyPatch, load_fresh_local: Callable[[], ModuleType]
) -> None:
    monkeypatch.setenv("INTEGRATIONS_MODE", "live")
    local = load_fresh_local()
    assert local.INTEGRATIONS_MODE == "live" and local.ALIFPAY_MODE == "fake"


def test_an_unknown_mode_is_refused(
    monkeypatch: pytest.MonkeyPatch, load_fresh_local: Callable[[], ModuleType]
) -> None:
    monkeypatch.setenv("ALIFPAY_MODE", "sandbox")
    with pytest.raises(ImproperlyConfigured, match="ALIFPAY_MODE"):
        load_fresh_local()


@pytest.mark.parametrize("value", ["599", "1801", "0", "-5", "soon"])
def test_the_invoice_timeout_is_bounded(
    monkeypatch: pytest.MonkeyPatch, load_fresh_local: Callable[[], ModuleType], value: str
) -> None:
    monkeypatch.setenv("ALIFPAY_INVOICE_TIMEOUT_SECS", value)
    with pytest.raises(ImproperlyConfigured, match="ALIFPAY_INVOICE_TIMEOUT_SECS"):
        load_fresh_local()


@pytest.mark.parametrize("value", ["600", "1800"])
def test_the_invoice_timeout_bounds_are_inclusive(
    monkeypatch: pytest.MonkeyPatch, load_fresh_local: Callable[[], ModuleType], value: str
) -> None:
    monkeypatch.setenv("ALIFPAY_INVOICE_TIMEOUT_SECS", value)
    assert load_fresh_local().ALIFPAY_INVOICE_TIMEOUT_SECS == int(value)


def test_base_urls_lose_their_trailing_slash_and_whitespace(
    monkeypatch: pytest.MonkeyPatch, load_fresh_local: Callable[[], ModuleType]
) -> None:
    monkeypatch.setenv("ALIFPAY_API_BASE_URL", "https://api.example.uz/v2/ \r")
    monkeypatch.setenv("ALIFPAY_WEBHOOK_BASE_URL", " https://api.glowderma.uz/")
    local = load_fresh_local()
    assert local.ALIFPAY_API_BASE_URL == "https://api.example.uz/v2"
    assert local.ALIFPAY_WEBHOOK_BASE_URL == "https://api.glowderma.uz"


def test_fake_payments_and_the_scenario_header_need_a_fake_alifpay(
    monkeypatch: pytest.MonkeyPatch, load_fresh_local: Callable[[], ModuleType]
) -> None:
    monkeypatch.setenv("ALIFPAY_MODE", "live")
    monkeypatch.setenv("FAKE_PAYMENTS_ENABLED", "true")
    with pytest.raises(ImproperlyConfigured, match="FAKE_PAYMENTS_ENABLED.*ALIFPAY_MODE=fake"):
        load_fresh_local()
    monkeypatch.delenv("FAKE_PAYMENTS_ENABLED")
    monkeypatch.setenv("FAKE_SCENARIO_HEADER_ENABLED", "true")
    with pytest.raises(ImproperlyConfigured, match="FAKE_SCENARIO_HEADER_ENABLED.*ALIFPAY_MODE"):
        load_fresh_local()


def test_the_dev_routes_need_a_fake_alifpay() -> None:
    from django.test import override_settings

    from config.urls import dev_routes_enabled

    with override_settings(
        DEV_FEATURES_ALLOWED=True,
        FAKE_PAYMENTS_ENABLED=True,
        CLICK_MODE="fake",
        PAYME_MODE="fake",
        UZUM_MODE="fake",
        ALIFPAY_MODE="fake",
    ):
        assert dev_routes_enabled() is True
    with override_settings(
        DEV_FEATURES_ALLOWED=True,
        FAKE_PAYMENTS_ENABLED=True,
        CLICK_MODE="fake",
        PAYME_MODE="fake",
        UZUM_MODE="fake",
        ALIFPAY_MODE="live",
    ):
        assert dev_routes_enabled() is False


# --- production -------------------------------------------------------------------------------------------


def test_production_boots_with_a_fake_alifpay_and_none_of_its_keys(
    production_env: None, load_fresh_production: Callable[[], ModuleType]
) -> None:
    production = load_fresh_production()  # deployments that predate Alifpay have none of these variables
    assert production.ALIFPAY_MODE == "fake"
    assert production.ALIFPAY_TOKEN == "" and production.ALIFPAY_WEBHOOK_SECRET == ""
    assert "ALIFPAY_WEBHOOK_SECRET" not in production.PROVIDER_SECRETS
    assert "ALIFPAY_TOKEN" not in production.PROVIDER_SECRETS


def test_production_refuses_the_committed_local_webhook_secret(
    production_env: None, load_fresh_production: Callable[[], ModuleType], monkeypatch: pytest.MonkeyPatch
) -> None:
    committed = "local-alifpay-webhook-secret-at-least-32-characters"
    for name, value in {**LIVE_ENV, "ALIFPAY_WEBHOOK_SECRET": committed}.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(ImproperlyConfigured, match="ALIFPAY_WEBHOOK_SECRET is a committed placeholder"):
        load_fresh_production()


def test_production_boots_with_a_complete_live_alifpay(
    production_env: None, load_fresh_production: Callable[[], ModuleType], monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, value in LIVE_ENV.items():
        monkeypatch.setenv(name, value)
    production = load_fresh_production()
    assert production.ALIFPAY_MODE == "live"
    assert production.ALIFPAY_WEBHOOK_BASE_URL == "https://api.glowderma.uz"


@pytest.mark.parametrize(
    ("variable", "value", "match"),
    [
        ("ALIFPAY_TOKEN", "", "ALIFPAY_TOKEN is required"),
        ("ALIFPAY_TOKEN", "change-me-token", "ALIFPAY_TOKEN is a placeholder"),
        ("ALIFPAY_WEBHOOK_SECRET", "   ", "ALIFPAY_WEBHOOK_SECRET is required"),
        ("ALIFPAY_API_BASE_URL", "http://api.alifpay.uz/v2", "ALIFPAY_API_BASE_URL must be an https URL"),
        (
            "ALIFPAY_CHECKOUT_BASE_URL",
            "checkout.alifpay.uz",
            "ALIFPAY_CHECKOUT_BASE_URL must be an https URL",
        ),
        ("ALIFPAY_WEBHOOK_BASE_URL", "", "ALIFPAY_WEBHOOK_BASE_URL must be an https URL"),
        (
            "ALIFPAY_WEBHOOK_BASE_URL",
            "http://api.glowderma.uz",
            "ALIFPAY_WEBHOOK_BASE_URL must be an https URL",
        ),
    ],
)
def test_a_live_alifpay_needs_every_value(
    production_env: None,
    load_fresh_production: Callable[[], ModuleType],
    monkeypatch: pytest.MonkeyPatch,
    variable: str,
    value: str,
    match: str,
) -> None:
    for name, current in {**LIVE_ENV, variable: value}.items():
        monkeypatch.setenv(name, current)
    with pytest.raises(ImproperlyConfigured, match=match):
        load_fresh_production()
