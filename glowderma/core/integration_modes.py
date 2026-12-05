"""Provider adapter modes (``*_MODE`` settings, ``fake`` | ``live``): one place that lists them.

``core`` sits below ``integrations``, so the health check and the settings screen read the modes here, from
Django settings only. Fake providers are allowed in production (product owner decision 2026-10-26): the
process logs one warning at startup (``integrations`` ``AppConfig.ready``) and never refuses to start.

What a fake may do there is customer contract §6.14, decided by one predicate, :func:`fake_in_production`
(mode ``fake`` while ``settings.DEV_FEATURES_ALLOWED`` is false, i.e. under ``config.settings.production``,
which staging runs too); the other predicates derive from it.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from django.conf import settings

from glowderma.core import enums

# API provider name → the Django setting holding its mode (each defaults to INTEGRATIONS_MODE).
PROVIDER_MODE_SETTINGS: dict[str, str] = {
    "oauth": "OAUTH_MODE",
    "billz": "BILLZ_MODE",
    "fcm": "FCM_MODE",
    "click": "CLICK_MODE",
    "payme": "PAYME_MODE",
    "uzum": "UZUM_MODE",
    "alifpay": "ALIFPAY_MODE",
    "uzum_nasiya": "UZUM_NASIYA_MODE",
    "bts": "BTS_MODE",
    "devsms": "DEVSMS_MODE",
    "email": "EMAIL_MODE",
    "yandex": "YANDEX_DELIVERY_MODE",
    "ai": "AI_MODE",  # the AI assistant's content model (integrations.llm)
    "vault": "VAULT_MODE",  # KV v2 store of the AI provider keys (integrations.vault)
}
# Setting values that name the live adapter of a provider with its own vocabulary (``EMAIL_MODE=smtp``).
LIVE_MODE_ALIASES: dict[str, str] = {"smtp": "live"}
# Payment providers in the order ``settings/public/`` lists them (customer contract §2.4).
# Uzum Nasiya comes last: released clients that pick the first listed provider keep picking Click.
PAYMENT_PROVIDERS: tuple[str, ...] = (
    enums.PaymentProvider.CLICK.value,
    enums.PaymentProvider.PAYME.value,
    enums.PaymentProvider.UZUM.value,
    enums.PaymentProvider.ALIFPAY.value,
    enums.PaymentProvider.UZUM_NASIYA.value,
)
# Providers whose callbacks (webhooks) are refused while they are fake under the production settings
# (§2.13.0). Uzum Nasiya has no inbound callback, but it is listed so that ``callbacks_refused`` (the one
# fake-in-production predicate ``payable_providers`` uses) answers for it too.
CALLBACK_PROVIDERS: frozenset[str] = frozenset(
    {"click", "payme", "uzum", "alifpay", "uzum_nasiya", "bts", "yandex"}
)
# Home-delivery providers in the order checkout prefers them (plan §3.4: Yandex, else BTS).
DELIVERY_PROVIDERS: tuple[str, ...] = ("yandex", "bts")
PRODUCTION_SETTINGS_MODULE = "config.settings.production"
# Settings modules of internet-facing deployments: production, and staging (which extends it).
INTERNET_FACING_SETTINGS_MODULES = frozenset({PRODUCTION_SETTINGS_MODULE, "config.settings.staging"})


def provider_modes() -> dict[str, str]:
    """``{provider: "fake" | "live"}`` for every provider with a ``*_MODE`` setting, in a fixed order."""
    return {provider: provider_mode(provider) for provider in PROVIDER_MODE_SETTINGS}


def fake_providers() -> list[str]:
    """The providers whose mode is ``fake``, in :data:`PROVIDER_MODE_SETTINGS` order."""
    return [provider for provider, mode in provider_modes().items() if mode == enums.IntegrationMode.FAKE]


def is_production() -> bool:
    """Whether the process runs the production settings module."""
    return str(getattr(settings, "SETTINGS_MODULE", "")) == PRODUCTION_SETTINGS_MODULE


def is_internet_facing() -> bool:
    """Whether the process runs the production or the staging settings module (demo-data safety checks)."""
    return str(getattr(settings, "SETTINGS_MODULE", "")) in INTERNET_FACING_SETTINGS_MODULES


def dev_features_allowed() -> bool:
    """``settings.DEV_FEATURES_ALLOWED``: ``True`` only under the local/test settings modules."""
    return bool(getattr(settings, "DEV_FEATURES_ALLOWED", False))


def provider_mode(provider: str) -> str:
    """The mode of one provider (``fake`` | ``live``; ``EMAIL_MODE=smtp`` reads ``live``); an unknown name
    is a programming error (``KeyError``)."""
    value = str(getattr(settings, PROVIDER_MODE_SETTINGS[provider]))
    return LIVE_MODE_ALIASES.get(value, value)


def fake_in_production(provider: str) -> bool:
    """The one predicate of customer contract §6.14: ``provider`` runs its fake adapter outside local/test.

    A provider listed in ``settings.STAGING_ACTIVE_FAKES`` (set only by ``config.settings.staging``) is
    exempt: its fake behaves as under local/test."""
    if provider_mode(provider) != enums.IntegrationMode.FAKE or dev_features_allowed():
        return False
    return provider not in getattr(settings, "STAGING_ACTIVE_FAKES", ())


def callbacks_refused(provider: str) -> bool:
    """Whether the provider's callbacks start no transaction and honour no capture (§2.13.0)."""
    if provider not in CALLBACK_PROVIDERS:
        raise KeyError(provider)
    return fake_in_production(provider)


def payable_providers() -> list[str]:
    """Payment providers that can take a payment now, Click, Payme, Uzum, Alifpay then Uzum Nasiya (§2.4):
    fakes only under local/test."""
    return [provider for provider in PAYMENT_PROVIDERS if not callbacks_refused(provider)]


def delivery_available() -> bool:
    """Home delivery is offered unless BTS is fake under the production settings (§2.6)."""
    return not fake_in_production("bts")


def fulfilment_methods() -> list[str]:
    """``FulfilmentMethod`` literals offered at checkout, ``delivery`` (when available) then ``pickup``.

    ``delivery`` still means BTS (plan §2 decision 12): released clients read this list and know only BTS
    addresses, so a Yandex-only deployment does not advertise ``delivery`` here — it is announced through
    :func:`delivery_providers` instead."""
    methods = [enums.FulfilmentMethod.DELIVERY.value] if delivery_available() else []
    return [*methods, enums.FulfilmentMethod.PICKUP.value]


def yandex_delivery_available() -> bool:
    """Yandex courier delivery can be offered unless Yandex is fake under the production settings. Whether a
    method is actually offered also depends on the warehouse settings (``delivery``), not read here."""
    return not fake_in_production("yandex")


def delivery_providers() -> list[str]:
    """The home-delivery providers that can take an order now, in preference order (Yandex, then BTS)."""
    available = {"yandex": yandex_delivery_available(), "bts": delivery_available()}
    return [provider for provider in DELIVERY_PROVIDERS if available[provider]]


def online_sales_enabled() -> bool:
    """Online selling needs live Billz stock (§2.3): off while Billz is fake under the production settings."""
    return not fake_in_production("billz")


# Live providers pointed at a sandbox: BTS's documented test host and Payme's sandbox checkout (other settings
# only warn).
BTS_SANDBOX_HOSTS = frozenset({"apitest.bts.uz"})
PAYME_SANDBOX_HOSTS = frozenset({"test.paycom.uz"})
# Uzum documents no hosts; these are the ones its test environments are known by (extend when Uzum names
# others). A live Uzum against any of them takes no real money.
UZUM_SANDBOX_HOSTS = frozenset({"test-checkout.uzumbank.uz", "test-chk-api.ipt-merch.com"})
UZUM_SANDBOX_MARKERS = ("test", "sandbox", "staging", "dev")
# Alifpay's only documented test host is its dev checkout page; the sandbox API host is not stated, so both
# configured hosts are judged by the same name markers as Uzum's.
ALIFPAY_SANDBOX_HOSTS = frozenset({"checkout-dev.alifpay.uz"})
ALIFPAY_SANDBOX_MARKERS = ("test", "sandbox", "staging", "dev")
# Uzum Nasiya documents no test host: the configured base URL is judged by the same name markers.
UZUM_NASIYA_SANDBOX_MARKERS = ("test", "sandbox", "staging", "dev")


def sandbox_providers() -> list[str]:
    """The live providers configured against a sandbox (a startup WARNING and the health check's
    ``sandbox`` list; M3): money and parcels there are not real."""
    found: list[str] = []
    if provider_mode("bts") == enums.IntegrationMode.LIVE:
        if (urlsplit(str(getattr(settings, "BTS_BASE_URL", ""))).hostname or "") in BTS_SANDBOX_HOSTS:
            found.append("bts")
    if provider_mode("payme") == enums.IntegrationMode.LIVE:
        host = urlsplit(str(getattr(settings, "PAYME_CHECKOUT_URL", ""))).hostname or ""
        if bool(getattr(settings, "PAYME_TEST_MODE", False)) or host in PAYME_SANDBOX_HOSTS:
            found.append("payme")
    if provider_mode("uzum") == enums.IntegrationMode.LIVE:
        host = urlsplit(str(getattr(settings, "UZUM_CHECKOUT_BASE_URL", ""))).hostname or ""
        labels = host.split(".")[0].split("-") if host else []
        if host in UZUM_SANDBOX_HOSTS or any(marker in labels for marker in UZUM_SANDBOX_MARKERS):
            found.append("uzum")
    if provider_mode("alifpay") == enums.IntegrationMode.LIVE:
        for setting in ("ALIFPAY_CHECKOUT_BASE_URL", "ALIFPAY_API_BASE_URL"):
            host = urlsplit(str(getattr(settings, setting, ""))).hostname or ""
            labels = host.split(".")[0].split("-") if host else []
            if host in ALIFPAY_SANDBOX_HOSTS or any(marker in labels for marker in ALIFPAY_SANDBOX_MARKERS):
                found.append("alifpay")
                break
    if provider_mode("uzum_nasiya") == enums.IntegrationMode.LIVE:
        host = urlsplit(str(getattr(settings, "UZUM_NASIYA_BASE_URL", ""))).hostname or ""
        labels = host.split(".")[0].split("-") if host else []
        if any(marker in labels for marker in UZUM_NASIYA_SANDBOX_MARKERS):
            found.append("uzum_nasiya")
    return found
