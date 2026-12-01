"""OpenAPI declarations for A specialist's free slots (O)."""

from __future__ import annotations

from drf_spectacular.utils import OpenApiParameter, extend_schema

from glowderma.appointments.api.customer.schemas.common import PUBLIC_HEADERS
from glowderma.appointments.api.customer.serializers import (
    AvailabilityQuerySerializer,
    CalendarSerializer,
    FreeSlotsSerializer,
    SpecialistNextSlotListSerializer,
)
from glowderma.core.api.schema import (
    PUBLIC_CUSTOMER_ERRORS,
)

SPECIALIST_SLOTS_GET = extend_schema(
    operation_id="customer_specialist_slots_list",
    description=(
        "Free start times of one specialist for one service on one day (grid relative to the start of "
        "the working hours; lead time, blocks, the break and open appointments removed)."
    ),
    parameters=[
        *PUBLIC_HEADERS,
        OpenApiParameter("date", str, OpenApiParameter.QUERY, required=True, description="YYYY-MM-DD"),
        OpenApiParameter("service_id", int, OpenApiParameter.QUERY, required=True),
        OpenApiParameter("location_id", int, OpenApiParameter.QUERY, required=True),
    ],
    responses={200: FreeSlotsSerializer, **PUBLIC_CUSTOMER_ERRORS},
)

SPECIALIST_CALENDAR_GET = extend_schema(
    operation_id="customer_specialist_calendar_list",
    description=(
        "A status per Tashkent day of `from … to` (default today … +30 days; at most 31 days, else 400 on "
        "`to`; clamped to today … the booking horizon) for one specialist, service and clinic, by the rules "
        "of `specialists/{id}/slots/` computed in one pass: `available` (`free_count` > 0, `first_slot`), "
        "`full` (working, no free start incl. the lead-time cut-off today) or `off` (no hours, closure, "
        "blocked day, day off or another clinic). `next_free` is the first free slot of the whole booking "
        "horizon, whatever the range. Cached publicly for 60 s."
    ),
    parameters=[
        *PUBLIC_HEADERS,
        OpenApiParameter("location_id", int, OpenApiParameter.QUERY, required=True),
        OpenApiParameter("service_id", int, OpenApiParameter.QUERY, required=True),
        OpenApiParameter("from", str, OpenApiParameter.QUERY, required=False, description="YYYY-MM-DD"),
        OpenApiParameter("to", str, OpenApiParameter.QUERY, required=False, description="YYYY-MM-DD"),
    ],
    responses={200: CalendarSerializer, **PUBLIC_CUSTOMER_ERRORS},
)

SPECIALIST_AVAILABILITY_GET = extend_schema(
    operation_id="customer_specialists_availability_list",
    description=(
        "Every listed specialist's next free slot within `days` days (never past the booking horizon) and "
        "the number of free slots today, both for the specialist's shortest active service, by the rules of "
        "`specialists/{id}/slots/` at the clinic of each day."
    ),
    parameters=[*PUBLIC_HEADERS, AvailabilityQuerySerializer],
    responses={200: SpecialistNextSlotListSerializer, **PUBLIC_CUSTOMER_ERRORS},
)


__all__ = [
    "SPECIALIST_AVAILABILITY_GET",
    "SPECIALIST_CALENDAR_GET",
    "SPECIALIST_SLOTS_GET",
]
