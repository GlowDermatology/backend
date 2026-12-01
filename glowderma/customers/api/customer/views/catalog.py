"""The public catalog (customer contract §2.3, **O**): banners, categories, products. Optional auth: a present
bearer must be valid; a signed-in caller gets ``in_cart_quantity`` and ``Cache-Control: private,
no-cache``."""

from __future__ import annotations

from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.request import Request
from rest_framework.response import Response

from glowderma.accounts.api.customer_base import (
    PublicAPIView,
)
from glowderma.accounts.api.throttles import CatalogSuggestThrottle
from glowderma.catalog.models import Product
from glowderma.core import timeutils
from glowderma.core.api.exceptions import field_error
from glowderma.core.api.pagination import EnvelopePagination
from glowderma.customers import selectors
from glowderma.customers.api.customer import serializers as s
from glowderma.customers.api.customer.schemas.catalog import (
    BANNERS_GET,
    CATEGORIES_GET,
    FACETS_GET,
    PRODUCT_BY_SLUG_GET,
    PRODUCT_DETAIL_GET,
    PRODUCT_FEED_GET,
    PRODUCT_LIST_GET,
    SUGGEST_GET,
)
from glowderma.customers.api.customer.views.common import customer_id


class BannersView(PublicAPIView):
    public_cache_seconds = 60

    @BANNERS_GET
    def get(self, request: Request) -> Response:
        banners = selectors.customer_banners(timeutils.now())
        product_ids = [banner.link_product_id for banner in banners if banner.link_product_id]
        visible = selectors.visible_product_ids(product_ids)
        lang = self.language
        return Response({"results": [selectors.banner_payload(banner, lang, visible) for banner in banners]})


class CategoriesView(PublicAPIView):
    public_cache_seconds = 60

    @CATEGORIES_GET
    def get(self, request: Request) -> Response:
        lang = self.language
        return Response(
            {"results": [selectors.category_payload(row, lang) for row in selectors.customer_categories()]}
        )


def catalog_filters(query: s.CatalogFilterQuerySerializer) -> selectors.CatalogFilters:
    """The validated filter query as ``CatalogFilters``; an unknown or inactive category is 400
    ``invalid_choice`` (the attribute slugs were checked by the serializer)."""
    category = None
    slug = query.validated_data.get("category")
    if slug:
        category = selectors.active_category(slug)
        if category is None:
            raise ValidationError({"category": [field_error("invalid_choice")]})
    return query.to_filters(category)


class ProductListView(PublicAPIView):
    public_cache_seconds = 30
    # Declared so drf-spectacular wraps the 200 in the ``Page<ProductCard>`` envelope (C§2.3) and documents
    # ``page`` / ``page_size`` from the paginator; the view paginates explicitly below.
    pagination_class = EnvelopePagination
    page_size_options = (20, 40, 50, 60)
    default_page_size = 20

    @PRODUCT_LIST_GET
    def get(self, request: Request) -> Response:
        query = s.ProductListQuerySerializer(data=request.query_params.dict())
        query.is_valid(raise_exception=True)
        lang = self.language
        qs = selectors.apply_filters(selectors.customer_products(), catalog_filters(query))
        qs = selectors.order_customer_products(qs, query.validated_data["ordering"], lang)
        paginator = self.pagination_class()
        page: list[Product] = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response(selectors.product_cards(page, lang, customer_id(request)))


class FacetsView(PublicAPIView):
    """The filter counts of the product list: every facet counted under all the other filters."""

    public_cache_seconds = 60

    @FACETS_GET
    def get(self, request: Request) -> Response:
        query = s.FacetsQuerySerializer(data=request.query_params.dict())
        query.is_valid(raise_exception=True)
        return Response(
            selectors.facets(selectors.customer_products(), catalog_filters(query), self.language)
        )


class SuggestView(PublicAPIView):
    """Search-as-you-type: a few products, categories and brands; its own throttle scope."""

    public_cache_seconds = 30
    throttle_classes = [*PublicAPIView.throttle_classes, CatalogSuggestThrottle]

    @SUGGEST_GET
    def get(self, request: Request) -> Response:
        query = s.SuggestQuerySerializer(data=request.query_params.dict())
        query.is_valid(raise_exception=True)
        return Response(selectors.suggestions(query.validated_data.get("q", ""), self.language))


class ProductFeedView(PublicAPIView):
    """The storefront's endless feed: keyset pages over (created_at desc, id desc)."""

    public_cache_seconds = 30

    @PRODUCT_FEED_GET
    def get(self, request: Request) -> Response:
        query = s.ProductFeedQuerySerializer(data=request.query_params.dict())
        query.is_valid(raise_exception=True)
        category = None
        if query.validated_data.get("category"):
            category = selectors.active_category(query.validated_data["category"])
            if category is None:
                raise ValidationError({"category": [field_error("invalid_choice")]})
        page = selectors.product_feed(category=category, after=query.validated_data.get("cursor"))
        cards = selectors.product_cards(page.products, self.language, customer_id(request))
        return Response({"results": cards, "next_cursor": page.next_cursor})


class ProductDetailView(PublicAPIView):
    public_cache_seconds = 30

    @PRODUCT_DETAIL_GET
    def get(self, request: Request, pk: int) -> Response:
        product = selectors.customer_products().filter(pk=pk).first()
        if product is None:
            raise NotFound
        return Response(selectors.product_detail(product, self.language, customer_id(request)))


class ProductBySlugView(PublicAPIView):
    """B-W1: the website addresses a product by its slug (``catalog/products/{slug}/``); a digits-only path
    segment is always the id route above (a slug is never only digits)."""

    public_cache_seconds = 30

    @PRODUCT_BY_SLUG_GET
    def get(self, request: Request, slug: str) -> Response:
        product = selectors.customer_products().filter(slug=slug).first()
        if product is None:
            raise NotFound
        return Response(selectors.product_detail(product, self.language, customer_id(request)))


__all__ = [
    "BannersView",
    "CategoriesView",
    "FacetsView",
    "ProductBySlugView",
    "ProductDetailView",
    "ProductFeedView",
    "ProductListView",
    "SuggestView",
]
