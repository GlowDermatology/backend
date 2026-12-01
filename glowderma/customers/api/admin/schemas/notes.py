"""OpenAPI declarations for the admin customer notes (admin contract §2.6)."""

from __future__ import annotations

from drf_spectacular.utils import extend_schema

from glowderma.core.api.schema import ADMIN_ERRORS
from glowderma.customers.api.admin.serializers import CustomerNoteSerializer, CustomerNoteWriteSerializer

CUSTOMER_NOTES_LIST = extend_schema(
    operation_id="admin_customers_notes_list",
    description="The customer's staff notes, newest first (`page_size` 20 or 50). Unknown customer → 404.",
    responses={200: CustomerNoteSerializer(many=True), **ADMIN_ERRORS},
)

CUSTOMER_NOTES_POST = extend_schema(
    operation_id="admin_customers_notes_create",
    description="Adds a note; the signed-in staff member becomes its author. Audited `customer.note_added`.",
    request=CustomerNoteWriteSerializer,
    responses={201: CustomerNoteSerializer, **ADMIN_ERRORS},
)

CUSTOMER_NOTE_PATCH = extend_schema(
    operation_id="admin_customers_notes_partial_update",
    description=(
        "Edits the text. Only the note's author, a manager or a superuser may; anyone else gets 403 "
        "`permission_denied`. Audited `customer.note_updated`."
    ),
    request=CustomerNoteWriteSerializer,
    responses={200: CustomerNoteSerializer, **ADMIN_ERRORS},
)

CUSTOMER_NOTE_DELETE = extend_schema(
    operation_id="admin_customers_notes_destroy",
    description=(
        "Deletes the note. Only its author, a manager or a superuser may; anyone else gets 403 "
        "`permission_denied`. Audited `customer.note_deleted`."
    ),
    responses={204: None, **ADMIN_ERRORS},
)


__all__ = [
    "CUSTOMER_NOTES_LIST",
    "CUSTOMER_NOTES_POST",
    "CUSTOMER_NOTE_DELETE",
    "CUSTOMER_NOTE_PATCH",
]
