"""OpenAPI declarations for ``me/wishlist/*`` of the customer API (customer contract §2.16)."""

from __future__ import annotations

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema

from glowderma.core.api.schema import CUSTOMER_ERRORS
from glowderma.customers.api.customer import serializers as s
from glowderma.customers.api.customer.schemas.common import PARAMETERS

PRODUCT_ID_PARAM = OpenApiParameter(name="product_id", type=OpenApiTypes.INT, location=OpenApiParameter.PATH)

WISHLIST_LIST_GET = extend_schema(
    operation_id="customer_me_wishlist_list",
    description=(
        "The saved products a customer can still see (hidden or deleted ones are skipped but kept), newest "
        "saved first, as the catalog's `ProductCard`. Pages of 20 (default) or 50. "
        "`Cache-Control: private, no-store`."
    ),
    parameters=PARAMETERS,
    responses={200: s.ProductCardSerializer(many=True), **CUSTOMER_ERRORS},
)

WISHLIST_IDS_GET = extend_schema(
    operation_id="customer_me_wishlist_ids_retrieve",
    description=(
        "Only the ids, for the heart icons of the lists: at most 500 visible saved products, newest first. "
        "`Cache-Control: private, no-store`."
    ),
    parameters=PARAMETERS,
    responses={200: s.WishlistIdsSerializer, **CUSTOMER_ERRORS},
)

WISHLIST_ITEM_PUT = extend_schema(
    operation_id="customer_me_wishlist_update",
    description=(
        "Save a product. Idempotent by nature, so it takes no `Idempotency-Key`: 201 when it was added, 200 "
        "when it was already saved. An unknown or invisible product is 404 `not_found`; at 200 saved "
        "products (`WISHLIST_MAX_ITEMS`) a new one is 409 `wishlist_full` with `details.limit`."
    ),
    parameters=[*PARAMETERS, PRODUCT_ID_PARAM],
    request=None,
    responses={201: s.WishlistEntrySerializer, 200: s.WishlistEntrySerializer, **CUSTOMER_ERRORS},
)

WISHLIST_ITEM_DELETE = extend_schema(
    operation_id="customer_me_wishlist_destroy",
    description="Remove a product: 204, also when it was not saved.",
    parameters=[*PARAMETERS, PRODUCT_ID_PARAM],
    responses={204: None, **CUSTOMER_ERRORS},
)

__all__ = ["WISHLIST_IDS_GET", "WISHLIST_ITEM_DELETE", "WISHLIST_ITEM_PUT", "WISHLIST_LIST_GET"]
