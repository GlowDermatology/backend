"""Staff notes on a customer (admin contract §2.6, ``customers/{id}/notes/``): add, edit and delete. The
author edits and deletes their own notes; managers and superusers any note; every write is audited
(``customer.note_*``, the note's id only — never its text)."""

from __future__ import annotations

from typing import Any

from django.db import transaction
from rest_framework.exceptions import NotFound, PermissionDenied

from glowderma.accounts.models import Customer
from glowderma.core import audit
from glowderma.customers.models import CustomerNote


def can_manage_note(note: CustomerNote, user: Any) -> bool:
    """The author, a manager or a superuser."""
    if getattr(user, "is_manager", False) or getattr(user, "is_superuser", False):
        return True
    return note.author_id is not None and note.author_id == getattr(user, "pk", None)


def _locked_note(customer_id: int, note_id: int, user: Any) -> CustomerNote:
    note = CustomerNote.objects.select_for_update().filter(pk=note_id, customer_id=customer_id).first()
    if note is None:
        raise NotFound
    if not can_manage_note(note, user):
        raise PermissionDenied
    return note


def add_note(customer_id: int, body: str, *, actor: Any, request: Any = None) -> CustomerNote:
    """``POST customers/{id}/notes/``; an unknown customer is 404."""
    with transaction.atomic():
        if not Customer.objects.filter(pk=customer_id).exists():
            raise NotFound
        note = CustomerNote.objects.create(customer_id=customer_id, author=actor, body=body)
        audit.record(
            action="customer.note_added",
            entity_type="customer",
            entity_id=str(customer_id),
            actor=actor,
            request=request,
            after={"note_id": note.pk},
        )
    return note


def update_note(
    customer_id: int, note_id: int, body: str, *, actor: Any, request: Any = None
) -> CustomerNote:
    """``PATCH customers/{id}/notes/{note_id}/``: the author, a manager or a superuser; others get 403."""
    with transaction.atomic():
        note = _locked_note(customer_id, note_id, actor)
        note.body = body
        note.save(update_fields=["body"])
        audit.record(
            action="customer.note_updated",
            entity_type="customer",
            entity_id=str(customer_id),
            actor=actor,
            request=request,
            after={"note_id": note.pk},
        )
    return note


def delete_note(customer_id: int, note_id: int, *, actor: Any, request: Any = None) -> None:
    """``DELETE customers/{id}/notes/{note_id}/``: the author, a manager or a superuser; others get 403."""
    with transaction.atomic():
        note = _locked_note(customer_id, note_id, actor)
        snapshot = {"note_id": note.pk, "author_id": note.author_id}
        note.delete()
        audit.record(
            action="customer.note_deleted",
            entity_type="customer",
            entity_id=str(customer_id),
            actor=actor,
            request=request,
            before=snapshot,
        )


__all__ = [
    "add_note",
    "can_manage_note",
    "delete_note",
    "update_note",
]
