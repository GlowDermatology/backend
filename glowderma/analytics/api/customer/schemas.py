"""OpenAPI declarations of ``POST events/`` (customer contract §2.17)."""

from __future__ import annotations

from drf_spectacular.utils import extend_schema

from glowderma.analytics.api.customer.serializers import (
    AnalyticsAcceptedSerializer,
    AnalyticsEventBatchSerializer,
)
from glowderma.core.api.schema import ACCEPT_LANGUAGE_HEADER, OPTIONAL_DEVICE_HEADERS, PUBLIC_CUSTOMER_ERRORS

EVENTS_POST = extend_schema(
    operation_id="customer_events_create",
    description=(
        "First-party analytics: a batch of 1–20 visitor events. Public (a valid bearer attaches the "
        "customer); no `Idempotency-Key`; never cached. An unknown event name or an event whose `props` "
        "break the rules (see the field) is dropped and counted, not a 400. More than 20 events, a bad "
        "`session_id` or a path not starting with `/` is 400. Its own throttle scope `events` (60/min per "
        "visitor: customer, else device, else client IP)."
    ),
    parameters=[*OPTIONAL_DEVICE_HEADERS, ACCEPT_LANGUAGE_HEADER],
    request=AnalyticsEventBatchSerializer,
    responses={202: AnalyticsAcceptedSerializer, **PUBLIC_CUSTOMER_ERRORS},
)

__all__ = ["EVENTS_POST"]
