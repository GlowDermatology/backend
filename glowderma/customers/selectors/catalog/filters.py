"""The customer catalog's filters (customer contract §2.3) and their facets.

``CatalogFilters`` is the validated filter set of ``catalog/products/`` and ``catalog/facets/``;
:func:`apply_filters` composes it onto the visible products in SQL (``skip`` leaves one facet's own
filter out, which is what that facet's counts need). Within one attribute facet the slugs are
alternatives (OR); across the facets, the price range and the other filters they all apply (AND).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from django.db.models import Count, Exists, Max, Min, OuterRef, QuerySet

from glowderma.catalog import selectors as catalog_selectors
from glowderma.catalog.models import Brand, Category, Product, ProductAttribute, SkinConcern, SkinType
from glowderma.customers.selectors.catalog import products
from glowderma.customers.selectors.common import localized_field

MAX_FACET_SLUGS = 10  # slugs per attribute filter (comma-separated)

BRAND = "brand"
SKIN_TYPE = "skin_type"
CONCERN = "concern"
PRICE = "price"

SKIN_TYPE_THROUGH = Product.skin_types.through
CONCERN_THROUGH = Product.concerns.through


@dataclass(frozen=True, slots=True)
class CatalogFilters:
    """What a customer asked for; every field is optional (``None`` / empty = no restriction)."""

    search: str = ""
    category: Category | None = None
    in_stock: bool | None = None
    promo: bool | None = None
    brands: Sequence[int] = ()
    skin_types: Sequence[int] = ()
    concerns: Sequence[int] = ()
    price_min: int | None = None
    price_max: int | None = None


def active_ids(model: type[ProductAttribute], slugs: Sequence[str]) -> list[int] | None:
    """The ids of the active rows with these slugs, or ``None`` when any slug is unknown or inactive."""
    unique = list(dict.fromkeys(slugs))
    rows = dict(model.objects.filter(slug__in=unique, is_active=True).values_list("slug", "pk"))
    if len(rows) != len(unique):
        return None
    return [int(rows[slug]) for slug in unique]


def apply_filters(
    qs: QuerySet[Product], filters: CatalogFilters, *, skip: str | None = None
) -> QuerySet[Product]:
    """``qs`` narrowed by ``filters``; ``skip`` (``brand`` / ``skin_type`` / ``concern`` / ``price``) leaves
    that one filter out."""
    if filters.category is not None:
        qs = qs.filter(category=filters.category)
    if len(filters.search) >= 2:
        qs = catalog_selectors.filter_products_search(qs, filters.search)
    if filters.promo is not None:
        qs = qs.filter(promo=filters.promo)
    if filters.in_stock is not None:
        qs = products.filter_in_stock(qs, filters.in_stock)
    if skip != BRAND and filters.brands:
        qs = qs.filter(brand__in=filters.brands)
    if skip != SKIN_TYPE and filters.skin_types:
        qs = qs.filter(
            Exists(
                SKIN_TYPE_THROUGH.objects.filter(
                    product_id=OuterRef("pk"), skintype_id__in=filters.skin_types
                )
            )
        )
    if skip != CONCERN and filters.concerns:
        qs = qs.filter(
            Exists(
                CONCERN_THROUGH.objects.filter(product_id=OuterRef("pk"), skinconcern_id__in=filters.concerns)
            )
        )
    if skip != PRICE:
        if filters.price_min is not None:
            qs = qs.filter(price__gte=filters.price_min)
        if filters.price_max is not None:
            qs = qs.filter(price__lte=filters.price_max)
    return qs


def _facet(
    model: type[ProductAttribute], counts: dict[int, int], selected: Sequence[int], lang: str
) -> list[dict[str, Any]]:
    """Active rows with a count, plus the selected ones even at 0, by position."""
    wanted = {pk for pk, count in counts.items() if count > 0} | set(selected)
    if not wanted:
        return []
    rows = model.objects.filter(is_active=True, pk__in=wanted).order_by("position", "id")
    return [
        {"slug": row.slug, "name": localized_field(row, "name", lang), "count": counts.get(row.pk, 0)}
        for row in rows
    ]


def _brand_counts(base: QuerySet[Product]) -> dict[int, int]:
    rows = base.filter(brand__isnull=False).order_by().values("brand_id").annotate(n=Count("pk"))
    return {int(row["brand_id"]): int(row["n"]) for row in rows}


def _through_counts(through: Any, column: str, base: QuerySet[Product]) -> dict[int, int]:
    rows = (
        through.objects.filter(product_id__in=base.order_by().values("pk"))
        .values(column)
        .annotate(n=Count("pk"))
    )
    return {int(row[column]): int(row["n"]) for row in rows}


def facets(visible: QuerySet[Product], filters: CatalogFilters, lang: str) -> dict[str, Any]:
    """The ``catalog/facets/`` payload: each facet counted with every other filter applied (its own left out),
    so choosing a brand does not empty the brand list; the price range is that of the products every
    filter but the price one leaves (``None`` when there are none)."""
    brands = _facet(Brand, _brand_counts(apply_filters(visible, filters, skip=BRAND)), filters.brands, lang)
    skin_types = _facet(
        SkinType,
        _through_counts(SKIN_TYPE_THROUGH, "skintype_id", apply_filters(visible, filters, skip=SKIN_TYPE)),
        filters.skin_types,
        lang,
    )
    concerns = _facet(
        SkinConcern,
        _through_counts(CONCERN_THROUGH, "skinconcern_id", apply_filters(visible, filters, skip=CONCERN)),
        filters.concerns,
        lang,
    )
    bounds = (
        apply_filters(visible, filters, skip=PRICE).order_by().aggregate(low=Min("price"), high=Max("price"))
    )
    price = None if bounds["low"] is None else {"min": int(bounds["low"]), "max": int(bounds["high"])}
    return {"brands": brands, "skin_types": skin_types, "concerns": concerns, "price": price}


__all__ = [
    "CONCERN",
    "MAX_FACET_SLUGS",
    "CatalogFilters",
    "active_ids",
    "apply_filters",
    "facets",
]
