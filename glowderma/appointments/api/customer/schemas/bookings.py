"""OpenAPI declarations for booking, the customer's own appointments and cancel (C)."""

from __future__ import annotations

from drf_spectacular.utils import OpenApiParameter, extend_schema

from glowderma.appointments.api.customer.schemas.common import HEADERS
from glowderma.appointments.api.customer.serializers import (
    BookingSerializer,
    CancelSerializer,
    CustomerAppointmentSerializer,
    RescheduleSerializer,
)
from glowderma.core import enums
from glowderma.core.api.schema import (
    CUSTOMER_ERRORS,
    IDEMPOTENCY_KEY_HEADER,
)

APPOINTMENT_CREATE_POST = extend_schema(
    operation_id="customer_appointments_create",
    description=(
        "Book a slot (`requested`; staff confirm it). 409 `phone_required` first while the account has "
        "no verified phone (`me/phone/`). Checks in order: specialist, service, consent, "
        "open appointments limit, then the start (aware, lead time, horizon, grid, hours, busy, own "
        "overlap); a lost race answers 409 `slot_taken`."
    ),
    parameters=[*HEADERS, IDEMPOTENCY_KEY_HEADER],
    request=BookingSerializer,
    responses={201: CustomerAppointmentSerializer, **CUSTOMER_ERRORS},
)

APPOINTMENT_CANCEL_POST = extend_schema(
    operation_id="customer_appointments_cancel",
    description=(
        "Cancel an own `requested`/`confirmed` appointment before `BOOKING_CANCEL_MIN_LEAD_MINUTES`; "
        "else 409 `not_cancellable`. The slot is free again; no push."
    ),
    parameters=[*HEADERS, IDEMPOTENCY_KEY_HEADER],
    request=CancelSerializer,
    responses={200: CustomerAppointmentSerializer, **CUSTOMER_ERRORS},
)

APPOINTMENT_RESCHEDULE_POST = extend_schema(
    operation_id="customer_appointments_reschedule",
    description=(
        "Move an own `requested`/`confirmed` appointment to a new `start` (aware datetime), optionally at "
        "another `location_id` or for another `service_id` of the same specialist (the specialist never "
        "changes). Allowed while `can_reschedule` (the cancel rule), else 409 `reschedule_not_allowed`. The "
        "start is checked like booking (lead time, horizon, grid, hours, busy, own overlap; the "
        "appointment's own slot counts as free): `in_past`, `out_of_range`, `invalid`, "
        "`outside_working_hours`, `slot_unavailable` on `start`; a lost race answers 409 `slot_taken`; a "
        "start equal to the current slot answers 400 `invalid` on `start`. Status unchanged; event "
        "`rescheduled` (by the customer) and a `push.appointment` notice follow. 404 for another "
        "customer's appointment."
    ),
    parameters=[*HEADERS, IDEMPOTENCY_KEY_HEADER],
    request=RescheduleSerializer,
    responses={200: CustomerAppointmentSerializer, **CUSTOMER_ERRORS},
)

MY_APPOINTMENTS_LIST = extend_schema(
    operation_id="customer_my_appointments_list",
    description=(
        "`upcoming` (default): open appointments starting now or later, by start; `past`: the rest, "
        "newest first. Limited to the history horizon."
    ),
    parameters=[
        *HEADERS,
        OpenApiParameter(
            "scope", str, OpenApiParameter.QUERY, required=False, enum=enums.AppointmentScope.values
        ),
    ],
    responses={200: CustomerAppointmentSerializer(many=True), **CUSTOMER_ERRORS},
)

MY_APPOINTMENTS_RETRIEVE = extend_schema(
    operation_id="customer_my_appointments_retrieve",
    description="One own appointment (404 for another customer's or one before the history horizon).",
    parameters=HEADERS,
    responses={200: CustomerAppointmentSerializer, **CUSTOMER_ERRORS},
)


__all__ = [
    "APPOINTMENT_CANCEL_POST",
    "APPOINTMENT_CREATE_POST",
    "APPOINTMENT_RESCHEDULE_POST",
    "MY_APPOINTMENTS_LIST",
    "MY_APPOINTMENTS_RETRIEVE",
]
