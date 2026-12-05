"""The fake-provider predicates of customer contract §6.14 over (mode, ``DEV_FEATURES_ALLOWED``)."""

import pytest
from django.test import override_settings

from glowderma.core import integration_modes

ALL = (
    "OAUTH",
    "BILLZ",
    "FCM",
    "CLICK",
    "PAYME",
    "UZUM",
    "ALIFPAY",
    "UZUM_NASIYA",
    "BTS",
    "DEVSMS",
    "EMAIL",
    "YANDEX_DELIVERY",
    "AI",
    "VAULT",
)


def modes(mode: str, **overrides: str) -> dict[str, str]:
    return {**{f"{name}_MODE": mode for name in ALL}, **overrides}


def test_devsms_is_reported_with_the_other_providers() -> None:
    assert integration_modes.PROVIDER_MODE_SETTINGS["devsms"] == "DEVSMS_MODE"
    with override_settings(**modes("fake", DEVSMS_MODE="live")):
        assert integration_modes.provider_modes()["devsms"] == "live"
        assert "devsms" not in integration_modes.fake_providers()


@pytest.mark.parametrize(
    ("mode", "dev", "fake_in_production"),
    [("fake", True, False), ("fake", False, True), ("live", True, False), ("live", False, False)],
)
def test_fake_in_production_matrix(mode: str, dev: bool, fake_in_production: bool) -> None:
    with override_settings(**modes(mode), DEV_FEATURES_ALLOWED=dev):
        for provider in integration_modes.PROVIDER_MODE_SETTINGS:
            assert integration_modes.fake_in_production(provider) is fake_in_production
        for provider in ("click", "payme", "uzum", "alifpay", "uzum_nasiya", "bts", "yandex"):
            assert integration_modes.callbacks_refused(provider) is fake_in_production
        assert integration_modes.payable_providers() == (
            [] if fake_in_production else ["click", "payme", "uzum", "alifpay", "uzum_nasiya"]
        )
        assert integration_modes.delivery_available() is not fake_in_production
        assert integration_modes.yandex_delivery_available() is not fake_in_production
        assert integration_modes.delivery_providers() == ([] if fake_in_production else ["yandex", "bts"])
        assert integration_modes.fulfilment_methods() == (
            ["pickup"] if fake_in_production else ["delivery", "pickup"]
        )
        assert integration_modes.online_sales_enabled() is not fake_in_production


def test_predicates_are_per_provider_when_modes_are_mixed() -> None:
    with override_settings(**modes("live", PAYME_MODE="fake", BILLZ_MODE="fake"), DEV_FEATURES_ALLOWED=False):
        assert integration_modes.payable_providers() == ["click", "uzum", "alifpay", "uzum_nasiya"]
        assert integration_modes.delivery_available() is True
        assert integration_modes.online_sales_enabled() is False
    with override_settings(**modes("live", CLICK_MODE="fake", BTS_MODE="fake"), DEV_FEATURES_ALLOWED=False):
        assert integration_modes.payable_providers() == ["payme", "uzum", "alifpay", "uzum_nasiya"]
        assert integration_modes.fulfilment_methods() == ["pickup"]
        assert integration_modes.online_sales_enabled() is True


def test_staging_active_fakes_exempt_only_the_listed_provider() -> None:
    with override_settings(**modes("fake"), DEV_FEATURES_ALLOWED=False, STAGING_ACTIVE_FAKES=["billz"]):
        assert integration_modes.fake_in_production("billz") is False
        assert integration_modes.online_sales_enabled() is True
        assert integration_modes.fake_in_production("bts") is True
        assert integration_modes.payable_providers() == []


@pytest.mark.parametrize(
    ("module", "facing"),
    [
        ("config.settings.production", True),
        ("config.settings.staging", True),
        ("config.settings.test", False),
    ],
)
def test_staging_counts_as_internet_facing(module: str, facing: bool) -> None:
    with override_settings(SETTINGS_MODULE=module):
        assert integration_modes.is_internet_facing() is facing


def test_unknown_providers_are_programming_errors() -> None:
    with pytest.raises(KeyError):
        integration_modes.fake_in_production("sms")
    with pytest.raises(KeyError):
        integration_modes.callbacks_refused("billz")


def test_test_settings_allow_dev_features() -> None:
    assert integration_modes.dev_features_allowed() is True
    with override_settings(DEV_FEATURES_ALLOWED=False):
        assert integration_modes.dev_features_allowed() is False
