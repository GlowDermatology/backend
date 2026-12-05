"""Uzum Nasiya settings: base validation, the production live-only checks and the fake-mode guards."""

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
    "UZUM_NASIYA_MODE": "live",
    "UZUM_NASIYA_BASE_URL": "https://merchants-api.uzumnasiya.uz",
    "UZUM_NASIYA_TOKEN": "nasiya-issued-token",
    "UZUM_NASIYA_CATEGORY_ID": "7",
    "UZUM_NASIYA_UNIT_ID": "3",
}


# --- base and local ---------------------------------------------------------------------------------------


def test_defaults(load_fresh_local: Callable[[], ModuleType]) -> None:
    local = load_fresh_local()
    assert local.UZUM_NASIYA_MODE == "fake"
    assert local.UZUM_NASIYA_BASE_URL == "https://merchants-api.uzumnasiya.uz"
    assert local.UZUM_NASIYA_TOKEN == ""
    assert local.UZUM_NASIYA_CATEGORY_ID == 0 and local.UZUM_NASIYA_UNIT_ID == 0
    assert local.UZUM_NASIYA_SIGN_TIMEOUT_SECS == 900
    assert local.UZUM_NASIYA_MIN_SIGN_SECS == 300
    assert local.UZUM_NASIYA_ORDER_PREFIX == "gd"


def test_the_mode_never_inherits_integrations_mode(
    monkeypatch: pytest.MonkeyPatch, load_fresh_local: Callable[[], ModuleType]
) -> None:
    monkeypatch.setenv("INTEGRATIONS_MODE", "live")
    local = load_fresh_local()
    assert local.INTEGRATIONS_MODE == "live" and local.UZUM_NASIYA_MODE == "fake"


def test_an_unknown_mode_is_refused(
    monkeypatch: pytest.MonkeyPatch, load_fresh_local: Callable[[], ModuleType]
) -> None:
    monkeypatch.setenv("UZUM_NASIYA_MODE", "sandbox")
    with pytest.raises(ImproperlyConfigured, match="UZUM_NASIYA_MODE"):
        load_fresh_local()


@pytest.mark.parametrize("value", ["599", "1801", "0", "-5", "soon"])
def test_the_sign_timeout_is_bounded(
    monkeypatch: pytest.MonkeyPatch, load_fresh_local: Callable[[], ModuleType], value: str
) -> None:
    monkeypatch.setenv("UZUM_NASIYA_SIGN_TIMEOUT_SECS", value)
    with pytest.raises(ImproperlyConfigured, match="UZUM_NASIYA_SIGN_TIMEOUT_SECS"):
        load_fresh_local()


@pytest.mark.parametrize("value", ["600", "1800"])
def test_the_sign_timeout_bounds_are_inclusive(
    monkeypatch: pytest.MonkeyPatch, load_fresh_local: Callable[[], ModuleType], value: str
) -> None:
    monkeypatch.setenv("UZUM_NASIYA_SIGN_TIMEOUT_SECS", value)
    assert load_fresh_local().UZUM_NASIYA_SIGN_TIMEOUT_SECS == int(value)


@pytest.mark.parametrize("value", ["-1", "seven"])
def test_the_category_and_unit_are_non_negative_integers(
    monkeypatch: pytest.MonkeyPatch, load_fresh_local: Callable[[], ModuleType], value: str
) -> None:
    monkeypatch.setenv("UZUM_NASIYA_CATEGORY_ID", value)
    with pytest.raises(ImproperlyConfigured, match="UZUM_NASIYA_CATEGORY_ID"):
        load_fresh_local()
    monkeypatch.delenv("UZUM_NASIYA_CATEGORY_ID")
    monkeypatch.setenv("UZUM_NASIYA_UNIT_ID", value)
    with pytest.raises(ImproperlyConfigured, match="UZUM_NASIYA_UNIT_ID"):
        load_fresh_local()


@pytest.mark.parametrize("value", ["", "GD", "gd-1", "toolongprefix"])
def test_the_order_prefix_is_short_lower_case_alphanumeric(
    monkeypatch: pytest.MonkeyPatch, load_fresh_local: Callable[[], ModuleType], value: str
) -> None:
    monkeypatch.setenv("UZUM_NASIYA_ORDER_PREFIX", value)
    if value == "":  # an empty variable falls back to the default
        assert load_fresh_local().UZUM_NASIYA_ORDER_PREFIX == "gd"
        return
    with pytest.raises(ImproperlyConfigured, match="UZUM_NASIYA_ORDER_PREFIX"):
        load_fresh_local()


def test_the_base_url_loses_its_trailing_slash_and_whitespace(
    monkeypatch: pytest.MonkeyPatch, load_fresh_local: Callable[[], ModuleType]
) -> None:
    monkeypatch.setenv("UZUM_NASIYA_BASE_URL", "https://nasiya.example.uz/ \r")
    assert load_fresh_local().UZUM_NASIYA_BASE_URL == "https://nasiya.example.uz"


def test_fake_payments_and_the_scenario_header_need_a_fake_nasiya(
    monkeypatch: pytest.MonkeyPatch, load_fresh_local: Callable[[], ModuleType]
) -> None:
    monkeypatch.setenv("UZUM_NASIYA_MODE", "live")
    monkeypatch.setenv("FAKE_PAYMENTS_ENABLED", "true")
    with pytest.raises(ImproperlyConfigured, match="FAKE_PAYMENTS_ENABLED.*UZUM_NASIYA_MODE=fake"):
        load_fresh_local()
    monkeypatch.delenv("FAKE_PAYMENTS_ENABLED")
    monkeypatch.setenv("FAKE_SCENARIO_HEADER_ENABLED", "true")
    with pytest.raises(ImproperlyConfigured, match="FAKE_SCENARIO_HEADER_ENABLED.*UZUM_NASIYA_MODE"):
        load_fresh_local()


def test_the_dev_routes_need_a_fake_nasiya() -> None:
    from django.test import override_settings

    from config.urls import dev_routes_enabled

    fakes: dict[str, object] = {
        "DEV_FEATURES_ALLOWED": True,
        "FAKE_PAYMENTS_ENABLED": True,
        "CLICK_MODE": "fake",
        "PAYME_MODE": "fake",
        "UZUM_MODE": "fake",
        "ALIFPAY_MODE": "fake",
    }
    with override_settings(**fakes, UZUM_NASIYA_MODE="fake"):
        assert dev_routes_enabled() is True
    with override_settings(**fakes, UZUM_NASIYA_MODE="live"):
        assert dev_routes_enabled() is False


# --- production -------------------------------------------------------------------------------------------


def test_production_boots_with_a_fake_nasiya_and_none_of_its_keys(
    production_env: None, load_fresh_production: Callable[[], ModuleType]
) -> None:
    production = load_fresh_production()  # deployments that predate Nasiya have none of these variables
    assert production.UZUM_NASIYA_MODE == "fake"
    assert production.UZUM_NASIYA_TOKEN == ""
    assert "UZUM_NASIYA_TOKEN" not in production.PROVIDER_SECRETS


def test_production_boots_with_a_complete_live_nasiya(
    production_env: None, load_fresh_production: Callable[[], ModuleType], monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, value in LIVE_ENV.items():
        monkeypatch.setenv(name, value)
    production = load_fresh_production()
    assert production.UZUM_NASIYA_MODE == "live"
    assert (production.UZUM_NASIYA_CATEGORY_ID, production.UZUM_NASIYA_UNIT_ID) == (7, 3)


@pytest.mark.parametrize(
    ("variable", "value", "match"),
    [
        ("UZUM_NASIYA_TOKEN", "", "UZUM_NASIYA_TOKEN is required"),
        ("UZUM_NASIYA_TOKEN", "change-me-token", "UZUM_NASIYA_TOKEN is a placeholder"),
        (
            "UZUM_NASIYA_BASE_URL",
            "http://merchants-api.uzumnasiya.uz",
            "UZUM_NASIYA_BASE_URL must be an https URL",
        ),
        ("UZUM_NASIYA_BASE_URL", "merchants-api.uzumnasiya.uz", "UZUM_NASIYA_BASE_URL must be an https URL"),
        ("UZUM_NASIYA_CATEGORY_ID", "0", "UZUM_NASIYA_CATEGORY_ID is required"),
        ("UZUM_NASIYA_UNIT_ID", "0", "UZUM_NASIYA_UNIT_ID is required"),
    ],
)
def test_a_live_nasiya_needs_every_value(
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


@pytest.mark.parametrize("value", ["119", "901", "abc", "-1"])
def test_min_sign_secs_out_of_bounds_is_refused(
    monkeypatch: pytest.MonkeyPatch, load_fresh_local: Callable[[], ModuleType], value: str
) -> None:
    monkeypatch.setenv("UZUM_NASIYA_MIN_SIGN_SECS", value)
    with pytest.raises(ImproperlyConfigured, match="UZUM_NASIYA_MIN_SIGN_SECS"):
        load_fresh_local()


@pytest.mark.parametrize("value", ["120", "300", "900"])
def test_min_sign_secs_in_bounds_is_read(
    monkeypatch: pytest.MonkeyPatch, load_fresh_local: Callable[[], ModuleType], value: str
) -> None:
    monkeypatch.setenv("UZUM_NASIYA_MIN_SIGN_SECS", value)
    assert load_fresh_local().UZUM_NASIYA_MIN_SIGN_SECS == int(value)
