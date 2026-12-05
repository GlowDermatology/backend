"""``get_uzum_nasiya(scenario)``: the Uzum Nasiya adapter of ``settings.UZUM_NASIYA_MODE`` (default ``fake``,
never ``INTEGRATIONS_MODE``): :class:`.fake.FakeUzumNasiya` over the order's scenario, or
:class:`.live.LiveUzumNasiya` built from the settings (the scenario is ignored)."""

from collections.abc import Mapping
from typing import Any

from django.conf import settings

from .fake import FakeUzumNasiya
from .live import LiveUzumNasiya
from .ports import UzumNasiya


def uzum_nasiya_mode() -> str:
    return str(getattr(settings, "UZUM_NASIYA_MODE", "fake") or "fake")


def get_uzum_nasiya(scenario: Mapping[str, Any] | None = None) -> UzumNasiya:
    mode = uzum_nasiya_mode()
    if mode == "fake":
        return FakeUzumNasiya(scenario)
    if mode == "live":
        return LiveUzumNasiya.from_settings()
    raise ValueError(f"Unknown UZUM_NASIYA_MODE {mode!r}")
