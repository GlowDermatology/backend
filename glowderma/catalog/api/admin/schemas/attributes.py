"""OpenAPI declarations for the admin product attributes: brands, skin types and concerns (list, create,
update, delete and order)."""

from __future__ import annotations

from drf_spectacular.utils import extend_schema

from glowderma.catalog.api.admin.serializers import (
    AttributeListQuerySerializer,
    AttributeOrderSerializer,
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
from glowderma.core.api.schema import ADMIN_ERRORS

BRAND_LIST = extend_schema(
    operation_id="admin_brands_list",
    parameters=[AttributeListQuerySerializer],
    responses={200: BrandSerializer(many=True), **ADMIN_ERRORS},
)

BRAND_CREATE = extend_schema(
    operation_id="admin_brands_create",
    request=BrandWriteSerializer,
    responses={201: BrandSerializer, **ADMIN_ERRORS},
)

BRAND_RETRIEVE = extend_schema(
    operation_id="admin_brands_retrieve", responses={200: BrandSerializer, **ADMIN_ERRORS}
)

BRAND_PARTIAL_UPDATE = extend_schema(
    operation_id="admin_brands_partial_update",
    description="The slug never changes (sending it is `slug` `read_only`); `name` merges per language.",
    request=BrandPatchSerializer,
    responses={200: BrandSerializer, **ADMIN_ERRORS},
)

BRAND_DESTROY = extend_schema(
    operation_id="admin_brands_destroy",
    description="A brand that products still use is refused: 409 `brand_in_use`. Positions are compacted.",
    responses={204: None, **ADMIN_ERRORS},
)

BRAND_REORDER = extend_schema(
    operation_id="admin_brands_reorder",
    description="`slugs` lists every current slug in the new order (`mismatch` otherwise).",
    request=AttributeOrderSerializer,
    responses={200: BrandResultsSerializer, **ADMIN_ERRORS},
)

SKIN_TYPE_LIST = extend_schema(
    operation_id="admin_skin_types_list",
    parameters=[AttributeListQuerySerializer],
    responses={200: SkinTypeSerializer(many=True), **ADMIN_ERRORS},
)

SKIN_TYPE_CREATE = extend_schema(
    operation_id="admin_skin_types_create",
    request=SkinTypeWriteSerializer,
    responses={201: SkinTypeSerializer, **ADMIN_ERRORS},
)

SKIN_TYPE_RETRIEVE = extend_schema(
    operation_id="admin_skin_types_retrieve", responses={200: SkinTypeSerializer, **ADMIN_ERRORS}
)

SKIN_TYPE_PARTIAL_UPDATE = extend_schema(
    operation_id="admin_skin_types_partial_update",
    description="The slug never changes (sending it is `slug` `read_only`); `name` merges per language.",
    request=SkinTypePatchSerializer,
    responses={200: SkinTypeSerializer, **ADMIN_ERRORS},
)

SKIN_TYPE_DESTROY = extend_schema(
    operation_id="admin_skin_types_destroy",
    description="Detaches the skin type from its products, then deletes it (positions are compacted).",
    responses={204: None, **ADMIN_ERRORS},
)

SKIN_TYPE_REORDER = extend_schema(
    operation_id="admin_skin_types_reorder",
    description="`slugs` lists every current slug in the new order (`mismatch` otherwise).",
    request=AttributeOrderSerializer,
    responses={200: SkinTypeResultsSerializer, **ADMIN_ERRORS},
)

CONCERN_LIST = extend_schema(
    operation_id="admin_concerns_list",
    parameters=[AttributeListQuerySerializer],
    responses={200: ConcernSerializer(many=True), **ADMIN_ERRORS},
)

CONCERN_CREATE = extend_schema(
    operation_id="admin_concerns_create",
    request=ConcernWriteSerializer,
    responses={201: ConcernSerializer, **ADMIN_ERRORS},
)

CONCERN_RETRIEVE = extend_schema(
    operation_id="admin_concerns_retrieve", responses={200: ConcernSerializer, **ADMIN_ERRORS}
)

CONCERN_PARTIAL_UPDATE = extend_schema(
    operation_id="admin_concerns_partial_update",
    description="The slug never changes (sending it is `slug` `read_only`); `name` merges per language.",
    request=ConcernPatchSerializer,
    responses={200: ConcernSerializer, **ADMIN_ERRORS},
)

CONCERN_DESTROY = extend_schema(
    operation_id="admin_concerns_destroy",
    description="Detaches the concern from its products, then deletes it (positions are compacted).",
    responses={204: None, **ADMIN_ERRORS},
)

CONCERN_REORDER = extend_schema(
    operation_id="admin_concerns_reorder",
    description="`slugs` lists every current slug in the new order (`mismatch` otherwise).",
    request=AttributeOrderSerializer,
    responses={200: ConcernResultsSerializer, **ADMIN_ERRORS},
)

__all__ = [
    "BRAND_CREATE",
    "BRAND_DESTROY",
    "BRAND_LIST",
    "BRAND_PARTIAL_UPDATE",
    "BRAND_REORDER",
    "BRAND_RETRIEVE",
    "CONCERN_CREATE",
    "CONCERN_DESTROY",
    "CONCERN_LIST",
    "CONCERN_PARTIAL_UPDATE",
    "CONCERN_REORDER",
    "CONCERN_RETRIEVE",
    "SKIN_TYPE_CREATE",
    "SKIN_TYPE_DESTROY",
    "SKIN_TYPE_LIST",
    "SKIN_TYPE_PARTIAL_UPDATE",
    "SKIN_TYPE_REORDER",
    "SKIN_TYPE_RETRIEVE",
]
