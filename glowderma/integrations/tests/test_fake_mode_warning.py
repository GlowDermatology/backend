"""Fake providers are allowed in production (product owner decision 2026-10-26): one startup WARNING line
(logger ``glowderma.integrations``) lists them, from ``IntegrationsConfig.ready`` — never a system check.

The condition is ``not DEV_FEATURES_ALLOWED`` (the production settings, staging included), the same as
``core.integration_modes.fake_in_production`` (customer contract §6.14)."""

import logging

import pytest
from django.apps import apps as django_apps
from django.core import checks
from django.test import override_settings

from glowderma.core import integration_modes
from glowderma.integrations import apps as integrations_apps

PRODUCTION = {"DEV_FEATURES_ALLOWED": False}
ALL_FAKE = {
    f"{name}_MODE": "fake"
    for name in (
        "OAUTH",
        "BILLZ",
        "FCM",
        "CLICK",
        "UZUM",
        "ALIFPAY",
        "UZUM_NASIYA",
        "PAYME",
        "BTS",
        "DEVSMS",
        "EMAIL",
        "YANDEX_DELIVERY",
        "AI",
        "VAULT",
    )
}


@pytest.fixture(autouse=True)
def fresh_process(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(integrations_apps, "_fake_mode_warned", False)
    monkeypatch.setattr(integrations_apps, "_sandbox_warned", False)


def test_a_live_provider_on_a_sandbox_warns_once(caplog: pytest.LogCaptureFixture) -> None:
    """R9 / nit: a staging-like deployment against BTS's test host or Payme's sandbox says so at startup."""
    sandboxes = {"BTS_MODE": "live", "BTS_BASE_URL": "https://apitest.bts.uz:28345", "PAYME_MODE": "live"}
    with (
        override_settings(**PRODUCTION, **sandboxes, PAYME_TEST_MODE=True),
        caplog.at_level(logging.WARNING, logger="glowderma.integrations"),
    ):
        assert integrations_apps.warn_sandbox_providers() is True
        assert integrations_apps.warn_sandbox_providers() is False
    assert ("WARNING", "integrations running against a sandbox: bts, payme") in _lines(caplog)


def _lines(caplog: pytest.LogCaptureFixture) -> list[tuple[str, str]]:
    return [(r.levelname, r.getMessage()) for r in caplog.records if r.name == "glowderma.integrations"]


def test_production_warns_once_per_process_listing_the_fake_providers(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with (
        override_settings(**PRODUCTION, **{**ALL_FAKE, "BTS_MODE": "live", "OAUTH_MODE": "live"}),
        caplog.at_level(logging.WARNING, logger="glowderma.integrations"),
    ):
        assert integrations_apps.warn_fake_providers() is True
        assert integrations_apps.warn_fake_providers() is False
        django_apps.get_app_config("integrations").ready()  # a second ready() in the process stays silent
    assert _lines(caplog) == [
        (
            "WARNING",
            "integrations running in fake mode in production: billz, fcm, click, payme, uzum, alifpay, "
            "uzum_nasiya, devsms, email, yandex, ai, vault",
        )
    ]


def test_no_warning_outside_production_or_without_fakes(caplog: pytest.LogCaptureFixture) -> None:
    all_live = dict.fromkeys(ALL_FAKE, "live")
    with caplog.at_level(logging.WARNING, logger="glowderma.integrations"):
        with override_settings(DEV_FEATURES_ALLOWED=True, **ALL_FAKE):
            assert integrations_apps.warn_fake_providers() is False
        with override_settings(**PRODUCTION, **all_live):
            assert integrations_apps.warn_fake_providers() is False
    assert _lines(caplog) == []


def test_ready_emits_the_warning_and_no_system_check_reports_fake_mode(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with (
        override_settings(**PRODUCTION, **ALL_FAKE),
        caplog.at_level(logging.WARNING, logger="glowderma.integrations"),
    ):
        django_apps.get_app_config("integrations").ready()
        messages = checks.run_checks(databases=[])  # static checks: no connection outside a db test
    assert _lines(caplog) == [
        (
            "WARNING",
            "integrations running in fake mode in production: oauth, billz, fcm, click, payme, uzum, "
            "alifpay, uzum_nasiya, bts, devsms, email, yandex, ai, vault",
        )
    ]
    assert not [m for m in messages if "fake" in str(m.msg).lower()]


def test_provider_modes_cover_every_mode_setting() -> None:
    with override_settings(**{**ALL_FAKE, "PAYME_MODE": "live"}):
        assert integration_modes.provider_modes() == {
            "oauth": "fake",
            "billz": "fake",
            "fcm": "fake",
            "click": "fake",
            "payme": "live",
            "uzum": "fake",
            "alifpay": "fake",
            "uzum_nasiya": "fake",
            "bts": "fake",
            "devsms": "fake",
            "email": "fake",
            "yandex": "fake",
            "ai": "fake",
            "vault": "fake",
        }
        assert integration_modes.fake_providers() == [
            "oauth",
            "billz",
            "fcm",
            "click",
            "uzum",
            "alifpay",
            "uzum_nasiya",
            "bts",
            "devsms",
            "email",
            "yandex",
            "ai",
            "vault",
        ]
    with override_settings(EMAIL_MODE="smtp"):
        assert integration_modes.provider_mode("email") == "live"
