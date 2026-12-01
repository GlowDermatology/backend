"""``GET customers/{id}/appointments/`` (admin contract §2.6): the customer's appointment history."""

from __future__ import annotations

from typing import Any

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from glowderma.appointments.models import Appointment
from glowderma.core import enums


class CustomerHistoryRefSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField()
    name = serializers.CharField()


class CustomerHistoryAppointmentSerializer(serializers.Serializer[Any]):
    """One appointment of the customer, newest `start` first."""

    id = serializers.IntegerField()
    start = serializers.DateTimeField()
    end = serializers.DateTimeField()
    status = serializers.ChoiceField(choices=enums.AppointmentStatus.values)
    specialist = serializers.SerializerMethodField()
    service = serializers.SerializerMethodField()
    location = serializers.SerializerMethodField()
    price = serializers.IntegerField(help_text="The price snapshotted at booking (so'm).")

    @extend_schema_field(CustomerHistoryRefSerializer())
    def get_specialist(self, obj: Appointment) -> dict[str, Any]:
        return {"id": obj.professional_id, "name": obj.professional.name}

    @extend_schema_field(CustomerHistoryRefSerializer())
    def get_service(self, obj: Appointment) -> dict[str, Any]:
        return {"id": obj.service_id, "name": obj.service.name_uz}

    @extend_schema_field(CustomerHistoryRefSerializer())
    def get_location(self, obj: Appointment) -> dict[str, Any]:
        return {"id": obj.location_id, "name": obj.location.name_uz}


__all__ = [
    "CustomerHistoryRefSerializer",
    "CustomerHistoryAppointmentSerializer",
]
