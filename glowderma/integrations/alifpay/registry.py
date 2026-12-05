"""``get_alifpay(scenario)``: the Alifpay adapter of ``settings.ALIFPAY_MODE`` (default ``fake``, never
``INTEGRATIONS_MODE``): :class:`.fake.FakeAlifpay` over the order's scenario, or
:class:`.live.LiveAlifpay` built from the settings (the scenario is ignored)."""

from collections.abc import Mapping
from typing import Any

from django.conf import settings

from .fake import FakeAlifpay
from .live import LiveAlifpay
from .ports import Alifpay


def alifpay_mode() -> str:
    return str(getattr(settings, "ALIFPAY_MODE", "fake") or "fake")


def get_alifpay(scenario: Mapping[str, Any] | None = None) -> Alifpay:
    mode = alifpay_mode()
    if mode == "fake":
        return FakeAlifpay(scenario)
    if mode == "live":
        return LiveAlifpay.from_settings()
    raise ValueError(f"Unknown ALIFPAY_MODE {mode!r}")
