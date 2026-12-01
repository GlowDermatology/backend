"""OpenAPI declarations for the public catalog (customer contract §2.3, **O**): banners, categories, products.
Optional auth: a present bearer must be valid; a signed-in caller gets ``in_cart_quantity`` and
``Cache-Control: private, no-cache``."""

from __future__ import annotations

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema

from glowderma.core.api.schema import (
    PUBLIC_CUSTOMER_ERRORS,
)
from glowderma.customers.api.customer import serializers as s
from glowderma.customers.api.customer.schemas.common import PUBLIC_PARAMETERS

BANNERS_GET = extend_schema(
    operation_id="customer_catalog_banners_list",
    parameters=PUBLIC_PARAMETERS,
    responses={200: s.CustomerBannerListSerializer, **PUBLIC_CUSTOMER_ERRORS},
)

CATEGORIES_GET = extend_schema(
    operation_id="customer_catalog_categories_list",
    parameters=PUBLIC_PARAMETERS,
    responses={200: s.CustomerCategoryListSerializer, **PUBLIC_CUSTOMER_ERRORS},
)

PRODUCT_LIST_GET = extend_schema(
    operation_id="customer_catalog_products_list",
    parameters=[*PUBLIC_PARAMETERS, s.ProductListQuerySerializer],
    responses={200: s.ProductCardSerializer(many=True), **PUBLIC_CUSTOMER_ERRORS},
)

FACETS_GET = extend_schema(
    operation_id="customer_catalog_facets_retrieve",
    description=(
        "The filter counts of `catalog/products/`: the same filter parameters, and each facet is counted "
        "with every *other* filter applied (its own left out), so the list a customer is choosing from "
        "does not shrink to the choice. Only active brands, skin types and concerns with at least one "
        "visible product are listed, plus the ones currently selected even at 0, by position; `price` is "
        "the cheapest and dearest product under every filter but the price range (null when none). "
        "Public cache 60 s."
    ),
    parameters=[*PUBLIC_PARAMETERS, s.FacetsQuerySerializer],
    responses={200: s.FacetsSerializer, **PUBLIC_CUSTOMER_ERRORS},
)

SUGGEST_GET = extend_schema(
    operation_id="customer_catalog_suggest_retrieve",
    description=(
        "Search-as-you-type: up to 6 visible products (best match first), 3 categories and 3 brands whose "
        "name contains the term (prefix matches first). A term under 2 characters after the search folding "
        "answers 200 with three empty lists. Its own throttle scope `catalog_suggest` (120/min per visitor). "
        "Public cache 30 s."
    ),
    parameters=[*PUBLIC_PARAMETERS, s.SuggestQuerySerializer],
    responses={200: s.SuggestSerializer, **PUBLIC_CUSTOMER_ERRORS},
)

PRODUCT_FEED_GET = extend_schema(
    operation_id="customer_catalog_feed_list",
    description=(
        "The storefront's endless product feed: 24 visible products per page, newest first (`created_at`, "
        "then `id`), paged by an opaque `cursor`; an unknown cursor is 400 `invalid`, an unknown category "
        "400 `invalid_choice`. Public cache 30 s."
    ),
    parameters=[*PUBLIC_PARAMETERS, s.ProductFeedQuerySerializer],
    responses={200: s.ProductFeedSerializer, **PUBLIC_CUSTOMER_ERRORS},
)

PRODUCT_DETAIL_GET = extend_schema(
    operation_id="customer_catalog_products_retrieve",
    parameters=[*PUBLIC_PARAMETERS, OpenApiParameter("id", OpenApiTypes.INT, OpenApiParameter.PATH)],
    responses={200: s.ProductDetailSerializer, **PUBLIC_CUSTOMER_ERRORS},
)

PRODUCT_BY_SLUG_GET = extend_schema(
    operation_id="customer_catalog_products_by_slug_retrieve",
    description="One visible product by its website slug (B-W1); the same shape as the id route.",
    parameters=[*PUBLIC_PARAMETERS, OpenApiParameter("slug", OpenApiTypes.STR, OpenApiParameter.PATH)],
    responses={200: s.ProductDetailSerializer, **PUBLIC_CUSTOMER_ERRORS},
)


__all__ = [
    "BANNERS_GET",
    "CATEGORIES_GET",
    "FACETS_GET",
    "PRODUCT_BY_SLUG_GET",
    "PRODUCT_DETAIL_GET",
    "PRODUCT_FEED_GET",
    "PRODUCT_LIST_GET",
    "SUGGEST_GET",
]
