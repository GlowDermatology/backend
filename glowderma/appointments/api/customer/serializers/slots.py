"""A specialist's free slots: the query and the answer."""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from glowderma.appointments import selectors
from glowderma.core import enums
from glowderma.core.api.fields import AwareDateTimeField


class SlotsQuerySerializer(serializers.Serializer[dict[str, Any]]):
    location_id = serializers.IntegerField(min_value=1, max_value=2_147_483_647)
    date = serializers.DateField(help_text="Tashkent calendar day, today … today + BOOKING_HORIZON_DAYS.")
    service_id = serializers.IntegerField(min_value=1, max_value=2_147_483_647)


class SlotWorkingHoursSerializer(serializers.Serializer[Any]):
    start = serializers.CharField()
    end = serializers.CharField()


class SlotSerializer(serializers.Serializer[Any]):
    start = serializers.CharField(help_text='"HH:MM" Tashkent.')
    end = serializers.CharField(help_text='"HH:MM" Tashkent.')
    start_at = serializers.DateTimeField()


class FreeSlotsSerializer(serializers.Serializer[Any]):
    date = serializers.DateField()
    specialist_id = serializers.IntegerField()
    service_id = serializers.IntegerField()
    location_id = serializers.IntegerField()
    duration_min = serializers.IntegerField()
    price = serializers.IntegerField()
    slot_step_min = serializers.IntegerField()
    working_hours = SlotWorkingHoursSerializer(allow_null=True)
    slots = SlotSerializer(many=True)


class CalendarQuerySerializer(serializers.Serializer[dict[str, Any]]):
    """``from`` / ``to`` are declared in ``__init__``: ``from`` is a Python keyword."""

    location_id = serializers.IntegerField(min_value=1, max_value=2_147_483_647)
    service_id = serializers.IntegerField(min_value=1, max_value=2_147_483_647)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["from"] = serializers.DateField(
            required=False, help_text="Tashkent day; default today. Clamped to today … the booking horizon."
        )
        self.fields["to"] = serializers.DateField(
            required=False,
            help_text="Tashkent day, inclusive; default `from` + 30 days. At most 31 days after `from`.",
        )


class CalendarDaySerializer(serializers.Serializer[Any]):
    date = serializers.DateField()
    status = serializers.ChoiceField(choices=enums.CalendarDayStatus.values)
    free_count = serializers.IntegerField(help_text="Free start times that day (0 unless `available`).")
    first_slot = serializers.CharField(
        allow_null=True, help_text='The earliest free start, "HH:MM" Tashkent.'
    )


class CalendarNextFreeSerializer(serializers.Serializer[Any]):
    date = serializers.DateField()
    start_at = serializers.DateTimeField()


class CalendarSerializer(serializers.Serializer[Any]):
    specialist_id = serializers.IntegerField()
    location_id = serializers.IntegerField()
    service_id = serializers.IntegerField()
    duration_min = serializers.IntegerField()
    days = CalendarDaySerializer(many=True)
    next_free = CalendarNextFreeSerializer(
        allow_null=True, help_text="First free slot of the whole booking horizon (not only the range)."
    )


class AvailabilityQuerySerializer(serializers.Serializer[dict[str, Any]]):
    days = serializers.IntegerField(
        min_value=1,
        max_value=selectors.AVAILABILITY_MAX_DAYS,
        required=False,
        default=selectors.AVAILABILITY_DEFAULT_DAYS,
        help_text="Tashkent days from today to search for the next slot (never past the booking horizon).",
    )


class NextSlotSerializer(serializers.Serializer[Any]):
    start = AwareDateTimeField()
    location_id = serializers.IntegerField()
    service_id = serializers.IntegerField(help_text="The specialist's shortest active service.")


class SpecialistNextSlotSerializer(serializers.Serializer[Any]):
    specialist_id = serializers.IntegerField()
    next_slot = NextSlotSerializer(allow_null=True)
    slots_today = serializers.IntegerField(help_text="Free slots today for the shortest active service.")


class SpecialistNextSlotListSerializer(serializers.Serializer[Any]):
    generated_at = AwareDateTimeField()
    results = SpecialistNextSlotSerializer(many=True)


__all__ = [
    "AvailabilityQuerySerializer",
    "CalendarDaySerializer",
    "CalendarNextFreeSerializer",
    "CalendarQuerySerializer",
    "CalendarSerializer",
    "FreeSlotsSerializer",
    "NextSlotSerializer",
    "SpecialistNextSlotListSerializer",
    "SpecialistNextSlotSerializer",
    "SlotSerializer",
    "SlotWorkingHoursSerializer",
    "SlotsQuerySerializer",
]
