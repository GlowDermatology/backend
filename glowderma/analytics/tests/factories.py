"""Factories of the analytics module."""

from __future__ import annotations

import uuid

from factory.declarations import LazyFunction
from factory.django import DjangoModelFactory

from glowderma.analytics.models import AnalyticsEvent
from glowderma.core import enums, timeutils


class AnalyticsEventFactory(DjangoModelFactory[AnalyticsEvent]):
    class Meta:
        model = AnalyticsEvent

    name = enums.AnalyticsEventName.PAGE_VIEW
    session_id = LazyFunction(uuid.uuid4)  # type: ignore[no-untyped-call]
    path = "/"
    occurred_at = LazyFunction(timeutils.now)  # type: ignore[no-untyped-call]
