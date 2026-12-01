"""The admin customer tags (admin contract §2.6): ``customer-tags/`` (list, create, update, delete, order) and
``PUT customers/{id}/tags/``."""

from __future__ import annotations

from typing import Any

from rest_framework import mixins
from rest_framework.exceptions import NotFound
from rest_framework.request import Request
from rest_framework.response import Response

from glowderma.accounts.api.base import AdminAPIView, AdminGenericViewSet
from glowderma.core.idempotency import idempotent
from glowderma.customers import selectors, services
from glowderma.customers.api.admin.schemas.tags import (
    CUSTOMER_TAG_CREATE,
    CUSTOMER_TAG_DESTROY,
    CUSTOMER_TAG_LIST,
    CUSTOMER_TAG_PARTIAL_UPDATE,
    CUSTOMER_TAG_REORDER,
    CUSTOMER_TAGS_SET,
)
from glowderma.customers.api.admin.serializers import (
    CustomerTagIdsSerializer,
    CustomerTagOrderSerializer,
    CustomerTagPatchSerializer,
    CustomerTagResultsSerializer,
    CustomerTagSerializer,
    CustomerTagWriteSerializer,
)
from glowderma.customers.models import CustomerTag


class CustomerTagViewSet(mixins.ListModelMixin, AdminGenericViewSet):
    serializer_class = CustomerTagSerializer
    page_size_options = (20, 50, 100, 200)
    default_page_size = 100

    def get_queryset(self) -> Any:
        return selectors.customer_tags()

    def _row(self, pk: int) -> CustomerTag:
        tag = selectors.get_tag(int(pk))
        if tag is None:
            raise NotFound
        return tag

    @CUSTOMER_TAG_LIST
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().list(request, *args, **kwargs)

    @CUSTOMER_TAG_CREATE
    @idempotent(required=False)
    def create(self, request: Request) -> Response:
        serializer = CustomerTagWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        tag = services.create_tag(
            data["slug"], data["name"], data["color"], actor=request.user, request=request
        )
        return Response(CustomerTagSerializer(tag).data, status=201)

    @CUSTOMER_TAG_PARTIAL_UPDATE
    @idempotent(required=False)
    def partial_update(self, request: Request, pk: int) -> Response:
        tag = self._row(pk)
        serializer = CustomerTagPatchSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        updated = services.update_tag(
            tag, name=data.get("name"), color=data.get("color"), actor=request.user, request=request
        )
        return Response(CustomerTagSerializer(updated).data)

    @CUSTOMER_TAG_DESTROY
    @idempotent(required=False)
    def destroy(self, request: Request, pk: int) -> Response:
        services.delete_tag(self._row(pk), actor=request.user, request=request)
        return Response(status=204)

    @CUSTOMER_TAG_REORDER
    @idempotent(required=False)
    def reorder(self, request: Request) -> Response:
        serializer = CustomerTagOrderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        rows = services.reorder_tags(serializer.validated_data["slugs"], actor=request.user, request=request)
        return Response(CustomerTagResultsSerializer({"results": rows}).data)


class CustomerTagsSetView(AdminAPIView):
    @CUSTOMER_TAGS_SET
    @idempotent(required=False)
    def put(self, request: Request, pk: int) -> Response:
        if not selectors.customer_exists(int(pk)):
            raise NotFound()
        serializer = CustomerTagIdsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        tags = services.set_customer_tags(
            int(pk), serializer.validated_data["tag_ids"], actor=request.user, request=request
        )
        return Response(CustomerTagResultsSerializer({"results": tags}).data)


__all__ = [
    "CustomerTagViewSet",
    "CustomerTagsSetView",
]
