"""OpenAPI declarations for the admin products: list (with its export), retrieve, create, update, and the
stats."""

from __future__ import annotations

from drf_spectacular.utils import extend_schema

from glowderma.catalog.api.admin.serializers import (
    ProductBulkSerializer,
    ProductListQuerySerializer,
    ProductPatchSerializer,
    ProductSerializer,
    ProductStatsSerializer,
    ProductWriteSerializer,
)
from glowderma.core.api.bulk import BulkResultSerializer
from glowderma.core.api.schema import (
    ADMIN_ERRORS,
    EXPORT_PARAM,
    IDEMPOTENCY_KEY_HEADER,
    ErrorEnvelopeSerializer,
)

# A create or a billz_id change asks Billz for the product: a live Billz that does not answer is 503.
BILLZ_LOOKUP_ERRORS = {**ADMIN_ERRORS, 503: ErrorEnvelopeSerializer}

PRODUCT_LIST = extend_schema(
    operation_id="admin_products_list",
    parameters=[ProductListQuerySerializer, EXPORT_PARAM],
    responses={200: ProductSerializer(many=True), **ADMIN_ERRORS},
)

PRODUCT_CREATE = extend_schema(
    operation_id="admin_products_create",
    request=ProductWriteSerializer,
    responses={201: ProductSerializer, **BILLZ_LOOKUP_ERRORS},
)

PRODUCT_RETRIEVE = extend_schema(
    operation_id="admin_products_retrieve", responses={200: ProductSerializer, **ADMIN_ERRORS}
)

PRODUCT_PARTIAL_UPDATE = extend_schema(
    operation_id="admin_products_partial_update",
    request=ProductPatchSerializer,
    responses={200: ProductSerializer, **BILLZ_LOOKUP_ERRORS},
)

PRODUCT_BULK_POST = extend_schema(
    operation_id="admin_products_bulk",
    description="One action for up to 50 products: `publish` / `hide` (status), `set_category` (needs "
    "`category`), `set_promo` / `clear_promo`. Every product goes through the single `PATCH products/{id}/` "
    "rules in its own transaction: a refusal (`not_found`, `validation_error` for an active product without "
    "a category or an image, ...) fails that product only and is reported in its result; the others are "
    "applied. Duplicated ids are processed once; results follow the request order.",
    parameters=[IDEMPOTENCY_KEY_HEADER],
    request=ProductBulkSerializer,
    responses={200: BulkResultSerializer, **ADMIN_ERRORS},
)

PRODUCT_STATS_GET = extend_schema(
    operation_id="admin_products_stats", responses={200: ProductStatsSerializer, **ADMIN_ERRORS}
)


__all__ = [
    "BILLZ_LOOKUP_ERRORS",
    "PRODUCT_BULK_POST",
    "PRODUCT_CREATE",
    "PRODUCT_LIST",
    "PRODUCT_PARTIAL_UPDATE",
    "PRODUCT_RETRIEVE",
    "PRODUCT_STATS_GET",
]
