"""The admin customer card's CRM reads (admin contract §2.6): notes, tags and the appointment history."""

from __future__ import annotations

from django.db.models import QuerySet

from glowderma.appointments import selectors as appointments_selectors
from glowderma.appointments.models import Appointment
from glowderma.customers.models import CustomerNote, CustomerTag, CustomerTagLink


def customer_notes(customer_id: int) -> QuerySet[CustomerNote]:
    """The customer's notes, newest first (ties by id), with the author loaded."""
    return CustomerNote.objects.filter(customer_id=customer_id).select_related("author")


def get_note(customer_id: int, note_id: int) -> CustomerNote | None:
    return customer_notes(customer_id).filter(pk=note_id).first()


def customer_tags() -> QuerySet[CustomerTag]:
    """Every tag in display order (position, id)."""
    return CustomerTag.objects.order_by("position", "id")


def get_tag(tag_id: int) -> CustomerTag | None:
    return CustomerTag.objects.filter(pk=tag_id).first()


def customer_tags_of(customer_id: int) -> list[CustomerTag]:
    """The tags set on one customer, in display order (one query)."""
    return list(
        CustomerTag.objects.filter(
            pk__in=CustomerTagLink.objects.filter(customer_id=customer_id).values("tag_id")
        ).order_by("position", "id")
    )


def customer_appointments(customer_id: int) -> QuerySet[Appointment]:
    """The customer's appointments, newest first, with specialist, service and clinic."""
    return appointments_selectors.customer_history(customer_id)


__all__ = [
    "customer_appointments",
    "customer_notes",
    "customer_tags",
    "customer_tags_of",
    "get_note",
    "get_tag",
]
