"""The admin customer notes (admin contract §2.6): ``customers/{id}/notes/`` and ``…/notes/{note_id}/``."""

from __future__ import annotations

from typing import Any

from rest_framework import mixins
from rest_framework.exceptions import NotFound
from rest_framework.request import Request
from rest_framework.response import Response

from glowderma.accounts.api.base import AdminAPIView, AdminGenericViewSet
from glowderma.core.idempotency import idempotent
from glowderma.customers import selectors, services
from glowderma.customers.api.admin.schemas.notes import (
    CUSTOMER_NOTE_DELETE,
    CUSTOMER_NOTE_PATCH,
    CUSTOMER_NOTES_LIST,
    CUSTOMER_NOTES_POST,
)
from glowderma.customers.api.admin.serializers import CustomerNoteSerializer, CustomerNoteWriteSerializer


class CustomerNotesViewSet(mixins.ListModelMixin, AdminGenericViewSet):
    serializer_class = CustomerNoteSerializer
    page_size_options = (20, 50)
    default_page_size = 20

    @CUSTOMER_NOTES_LIST
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        customer_id = int(kwargs["pk"])
        if not selectors.customer_exists(customer_id):
            raise NotFound()
        page = self.paginate_queryset(selectors.customer_notes(customer_id))
        data = CustomerNoteSerializer(page or [], many=True, context=self.get_serializer_context()).data
        return self.get_paginated_response(data)

    @CUSTOMER_NOTES_POST
    @idempotent(required=False)
    def create(self, request: Request, pk: int) -> Response:
        serializer = CustomerNoteWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        note = services.add_note(
            int(pk), serializer.validated_data["body"], actor=request.user, request=request
        )
        note = selectors.get_note(int(pk), note.pk) or note
        return Response(CustomerNoteSerializer(note, context=self.get_serializer_context()).data, status=201)


class CustomerNoteDetailView(AdminAPIView):
    @CUSTOMER_NOTE_PATCH
    @idempotent(required=False)
    def patch(self, request: Request, pk: int, note_id: int) -> Response:
        serializer = CustomerNoteWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.update_note(
            int(pk), int(note_id), serializer.validated_data["body"], actor=request.user, request=request
        )
        note = selectors.get_note(int(pk), int(note_id))
        if note is None:
            raise NotFound()
        return Response(CustomerNoteSerializer(note, context={"request": request}).data)

    @CUSTOMER_NOTE_DELETE
    @idempotent(required=False)
    def delete(self, request: Request, pk: int, note_id: int) -> Response:
        services.delete_note(int(pk), int(note_id), actor=request.user, request=request)
        return Response(status=204)


__all__ = [
    "CustomerNoteDetailView",
    "CustomerNotesViewSet",
]
