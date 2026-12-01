"""``GET customers/{id}/appointments/`` (admin contract §2.6): the customer's appointment history."""

from __future__ import annotations

from typing import Any

from rest_framework import mixins
from rest_framework.exceptions import NotFound
from rest_framework.request import Request
from rest_framework.response import Response

from glowderma.accounts.api.base import AdminGenericViewSet
from glowderma.customers import selectors
from glowderma.customers.api.admin.schemas.appointments import CUSTOMER_APPOINTMENTS_LIST
from glowderma.customers.api.admin.serializers import CustomerHistoryAppointmentSerializer


class CustomerAppointmentsViewSet(mixins.ListModelMixin, AdminGenericViewSet):
    serializer_class = CustomerHistoryAppointmentSerializer
    page_size_options = (20, 50)
    default_page_size = 20

    @CUSTOMER_APPOINTMENTS_LIST
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        customer_id = int(kwargs["pk"])
        if not selectors.customer_exists(customer_id):
            raise NotFound()
        page = self.paginate_queryset(selectors.customer_appointments(customer_id))
        return self.get_paginated_response(CustomerHistoryAppointmentSerializer(page or [], many=True).data)


__all__ = [
    "CustomerAppointmentsViewSet",
]
