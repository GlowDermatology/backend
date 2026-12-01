"""The admin product attributes (brands, skin types and concerns): list, create, update, delete and order.

The sibling of the categories: JSON only, addressed by slug, ordered by position. The three viewsets share
:class:`AttributeViewSet`; each subclass re-declares the handlers only to carry its own OpenAPI constants.
"""

from __future__ import annotations

from typing import Any, ClassVar

from django.db.models import QuerySet
from rest_framework import mixins
from rest_framework.exceptions import NotFound
from rest_framework.request import Request
from rest_framework.response import Response

from glowderma.accounts.api.base import AdminGenericViewSet
from glowderma.catalog import selectors, services
from glowderma.catalog.api.admin.schemas.attributes import (
    BRAND_CREATE,
    BRAND_DESTROY,
    BRAND_LIST,
    BRAND_PARTIAL_UPDATE,
    BRAND_REORDER,
    BRAND_RETRIEVE,
    CONCERN_CREATE,
    CONCERN_DESTROY,
    CONCERN_LIST,
    CONCERN_PARTIAL_UPDATE,
    CONCERN_REORDER,
    CONCERN_RETRIEVE,
    SKIN_TYPE_CREATE,
    SKIN_TYPE_DESTROY,
    SKIN_TYPE_LIST,
    SKIN_TYPE_PARTIAL_UPDATE,
    SKIN_TYPE_REORDER,
    SKIN_TYPE_RETRIEVE,
)
from glowderma.catalog.api.admin.serializers import (
    AttributeListQuerySerializer,
    AttributeOrderSerializer,
    AttributeSerializer,
    AttributeWriteSerializer,
    BrandPatchSerializer,
    BrandResultsSerializer,
    BrandSerializer,
    BrandWriteSerializer,
    ConcernPatchSerializer,
    ConcernResultsSerializer,
    ConcernSerializer,
    ConcernWriteSerializer,
    SkinTypePatchSerializer,
    SkinTypeResultsSerializer,
    SkinTypeSerializer,
    SkinTypeWriteSerializer,
)
from glowderma.catalog.api.admin.views.common import query_params
from glowderma.catalog.models import ProductAttribute
from glowderma.core.api.fields import RESERVED_SLUGS
from glowderma.core.idempotency import idempotent


# The shared behaviour (no docstring: it would become the OpenAPI description of every operation); a
# subclass names its ``kind`` and serializers.
class AttributeViewSet(mixins.ListModelMixin, AdminGenericViewSet):
    kind: ClassVar[services.AttributeKind]
    read_serializer: ClassVar[type[AttributeSerializer]]
    write_serializer: ClassVar[type[AttributeWriteSerializer]]
    patch_serializer: ClassVar[type[AttributeWriteSerializer]]
    results_serializer: ClassVar[type[Any]]
    serializer_class = AttributeSerializer
    lookup_field = "slug"
    page_size_options = (20, 50, 100, 200)
    default_page_size = 20

    def get_queryset(self) -> QuerySet[ProductAttribute]:
        query = AttributeListQuerySerializer(data=query_params(self.request))
        query.is_valid(raise_exception=True)
        qs = selectors.attribute_queryset(self.kind.model)
        if "is_active" in query.validated_data:
            qs = qs.filter(is_active=query.validated_data["is_active"])
        return qs

    def _row(self, slug: str) -> ProductAttribute:
        if slug in RESERVED_SLUGS:
            raise NotFound
        row: ProductAttribute | None = selectors.attribute_queryset(self.kind.model).filter(slug=slug).first()
        if row is None:
            raise NotFound
        return row

    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().list(request, *args, **kwargs)

    @idempotent(required=False)
    def create(self, request: Request) -> Response:
        serializer = self.write_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        row = services.create_attribute(
            self.kind,
            data["slug"],
            data["name"],
            is_active=data["is_active"],
            actor=request.user,
            request=request,
        )
        return Response(self.read_serializer(row).data, status=201)

    def retrieve(self, request: Request, slug: str) -> Response:
        return Response(self.read_serializer(self._row(slug)).data)

    @idempotent(required=False)
    def partial_update(self, request: Request, slug: str) -> Response:
        row = self._row(slug)
        serializer = self.patch_serializer(instance=row, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        updated = services.update_attribute(
            self.kind,
            row,
            name=data.get("name"),
            is_active=data.get("is_active"),
            actor=request.user,
            request=request,
        )
        return Response(self.read_serializer(updated).data)

    @idempotent(required=False)
    def destroy(self, request: Request, slug: str) -> Response:
        services.delete_attribute(self.kind, self._row(slug), actor=request.user, request=request)
        return Response(status=204)

    @idempotent(required=False)
    def reorder(self, request: Request) -> Response:
        serializer = AttributeOrderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        rows = services.reorder_attributes(
            self.kind, serializer.validated_data["slugs"], actor=request.user, request=request
        )
        return Response(self.results_serializer({"results": rows}).data)


class BrandViewSet(AttributeViewSet):
    kind = services.BRANDS
    read_serializer = BrandSerializer
    write_serializer = BrandWriteSerializer
    patch_serializer = BrandPatchSerializer
    results_serializer = BrandResultsSerializer

    @BRAND_LIST
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().list(request, *args, **kwargs)

    @BRAND_CREATE
    def create(self, request: Request) -> Response:
        return super().create(request)

    @BRAND_RETRIEVE
    def retrieve(self, request: Request, slug: str) -> Response:
        return super().retrieve(request, slug)

    @BRAND_PARTIAL_UPDATE
    def partial_update(self, request: Request, slug: str) -> Response:
        return super().partial_update(request, slug)

    @BRAND_DESTROY
    def destroy(self, request: Request, slug: str) -> Response:
        return super().destroy(request, slug)

    @BRAND_REORDER
    def reorder(self, request: Request) -> Response:
        return super().reorder(request)


class SkinTypeViewSet(AttributeViewSet):
    kind = services.SKIN_TYPES
    read_serializer = SkinTypeSerializer
    write_serializer = SkinTypeWriteSerializer
    patch_serializer = SkinTypePatchSerializer
    results_serializer = SkinTypeResultsSerializer

    @SKIN_TYPE_LIST
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().list(request, *args, **kwargs)

    @SKIN_TYPE_CREATE
    def create(self, request: Request) -> Response:
        return super().create(request)

    @SKIN_TYPE_RETRIEVE
    def retrieve(self, request: Request, slug: str) -> Response:
        return super().retrieve(request, slug)

    @SKIN_TYPE_PARTIAL_UPDATE
    def partial_update(self, request: Request, slug: str) -> Response:
        return super().partial_update(request, slug)

    @SKIN_TYPE_DESTROY
    def destroy(self, request: Request, slug: str) -> Response:
        return super().destroy(request, slug)

    @SKIN_TYPE_REORDER
    def reorder(self, request: Request) -> Response:
        return super().reorder(request)


class ConcernViewSet(AttributeViewSet):
    kind = services.CONCERNS
    read_serializer = ConcernSerializer
    write_serializer = ConcernWriteSerializer
    patch_serializer = ConcernPatchSerializer
    results_serializer = ConcernResultsSerializer

    @CONCERN_LIST
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().list(request, *args, **kwargs)

    @CONCERN_CREATE
    def create(self, request: Request) -> Response:
        return super().create(request)

    @CONCERN_RETRIEVE
    def retrieve(self, request: Request, slug: str) -> Response:
        return super().retrieve(request, slug)

    @CONCERN_PARTIAL_UPDATE
    def partial_update(self, request: Request, slug: str) -> Response:
        return super().partial_update(request, slug)

    @CONCERN_DESTROY
    def destroy(self, request: Request, slug: str) -> Response:
        return super().destroy(request, slug)

    @CONCERN_REORDER
    def reorder(self, request: Request) -> Response:
        return super().reorder(request)


__all__ = [
    "BrandViewSet",
    "ConcernViewSet",
    "SkinTypeViewSet",
]
