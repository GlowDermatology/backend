"""OpenAPI declarations for ``GET customers/{id}/appointments/`` (admin contract §2.6)."""

from __future__ import annotations

from drf_spectacular.utils import extend_schema

from glowderma.core.api.schema import ADMIN_ERRORS
from glowderma.customers.api.admin.serializers import CustomerHistoryAppointmentSerializer

CUSTOMER_APPOINTMENTS_LIST = extend_schema(
    operation_id="admin_customers_appointments_list",
    description=(
        "The customer's appointments of any status, newest `start` first (`page_size` 20 or 50). "
        "Unknown customer → 404."
    ),
    responses={200: CustomerHistoryAppointmentSerializer(many=True), **ADMIN_ERRORS},
)


__all__ = [
    "CUSTOMER_APPOINTMENTS_LIST",
]
