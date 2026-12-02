"""The admin customer notes (admin contract §2.6): the note and its write body."""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from glowderma.core.api.serializers import ActorSerializer
from glowderma.customers.models import CustomerNote
from glowderma.customers.services.notes import can_manage_note

NOTE_MAX_LENGTH = 2000


class CustomerNoteSerializer(serializers.Serializer[Any]):
    """A staff note; ``author`` is ``null`` once the staff account is gone."""

    id = serializers.IntegerField()
    body = serializers.CharField()
    author = ActorSerializer(allow_null=True)
    can_edit = serializers.SerializerMethodField(
        help_text="Whether the signed-in staff member may edit or delete it (its author, a manager or a "
        "superuser)."
    )
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()

    def get_can_edit(self, obj: CustomerNote) -> bool:
        request = self.context.get("request")
        return can_manage_note(obj, getattr(request, "user", None))


class CustomerNoteWriteSerializer(serializers.Serializer[dict[str, Any]]):
    """``POST`` and ``PATCH`` body: the trimmed text, 1..2000 characters."""

    body = serializers.CharField(max_length=NOTE_MAX_LENGTH)


__all__ = [
    "NOTE_MAX_LENGTH",
    "CustomerNoteSerializer",
    "CustomerNoteWriteSerializer",
]
