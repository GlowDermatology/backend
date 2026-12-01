"""The storefront's search-as-you-type (``GET catalog/suggest/``): a few products, categories and brands.

Products are the visible ones whose folded ``search_text`` contains the folded term (the trigram index
serves it), ranked by ``similarity(search_text, term)`` (the shorter, closer text first), then those whose
name starts with the term, then by name. Categories and brands are the active ones whose folded name in any
language contains the term, prefix matches first.
"""

from __future__ import annotations

from typing import Any

from django.db.models import Case, F, FloatField, Func, IntegerField, Q, QuerySet, Value, When
from django.db.models.functions import Collate

from glowderma.catalog import selectors as catalog_selectors
from glowderma.catalog.models import Brand, Category, ProductAttribute
from glowderma.commerce import selectors as commerce_selectors
from glowderma.core.search import SearchKey, search_key
from glowderma.customers.selectors import common
from glowderma.customers.selectors.catalog import products

SUGGEST_TERM_MIN_LENGTH = 2
SUGGEST_TERM_MAX_LENGTH = 64
PRODUCT_LIMIT = 6
CATEGORY_LIMIT = 3
BRAND_LIMIT = 3
LANGUAGES = ("uz", "ru", "en")


def _empty() -> dict[str, list[dict[str, Any]]]:
    return {"products": [], "categories": [], "brands": []}


def _named(model: type[ProductAttribute] | type[Category], term: str, limit: int) -> list[Any]:
    """Active rows whose folded name (any language) contains ``term``; prefix matches first, then position."""
    needle = SearchKey(Value(term))
    keys = {f"_key_{language}": SearchKey(F(f"name_{language}")) for language in LANGUAGES}
    contains = Q()
    prefix = Q()
    for key in keys:
        contains |= Q(**{f"{key}__contains": needle})
        prefix |= Q(**{f"{key}__startswith": needle})
    rows = (
        model.objects.filter(is_active=True)
        .annotate(**keys)
        .filter(contains)
        .annotate(_prefix=Case(When(prefix, then=Value(0)), default=Value(1), output_field=IntegerField()))
        .order_by("_prefix", "position", "id")
    )
    return list(rows[:limit])


def _product_rows(term: str, lang: str) -> QuerySet[Any]:
    needle = SearchKey(Value(term))
    name_key = SearchKey(products.resolved_name_expression(lang))
    return (
        catalog_selectors.customer_visible_products()
        .filter(search_text__contains=needle)
        .annotate(
            _similarity=Func(F("search_text"), needle, function="similarity", output_field=FloatField()),
            _name_key=name_key,
        )
        .annotate(
            _prefix=Case(
                When(_name_key__startswith=needle, then=Value(0)),
                default=Value(1),
                output_field=IntegerField(),
            )
        )
        .order_by(
            "-_similarity",
            "_prefix",
            Collate(products.resolved_name_expression(lang), common.NAME_COLLATION),
            "-id",
        )
    )


def suggestions(raw: str, lang: str) -> dict[str, list[dict[str, Any]]]:
    """The ``catalog/suggest/`` payload for ``raw`` (a term whose search key is under 2 characters gives
    three empty lists)."""
    term = raw.strip()[:SUGGEST_TERM_MAX_LENGTH]
    if len(search_key(term).strip()) < SUGGEST_TERM_MIN_LENGTH:
        return _empty()
    rows = list(_product_rows(term, lang)[:PRODUCT_LIMIT])
    ids = [row.pk for row in rows]
    available = commerce_selectors.customer_available_stock(ids)
    images = products.main_images(ids)
    cards = []
    for row in rows:
        image = images.get(row.pk)
        urls = common.media_urls("main_image", image.file if image is not None else None)
        cards.append(
            {
                "id": row.pk,
                "slug": row.slug,
                "name": common.product_name(row, lang),
                "price": row.price,
                "main_image_thumbnail_url": urls["main_image_thumbnail_url"],
                "available": int(available.get(row.pk, 0)),
            }
        )
    named = [
        {"slug": row.slug, "name": common.localized_field(row, "name", lang)}
        for row in _named(Category, term, CATEGORY_LIMIT)
    ]
    brands = [
        {"slug": row.slug, "name": common.localized_field(row, "name", lang)}
        for row in _named(Brand, term, BRAND_LIMIT)
    ]
    return {"products": cards, "categories": named, "brands": brands}


__all__ = [
    "BRAND_LIMIT",
    "CATEGORY_LIMIT",
    "PRODUCT_LIMIT",
    "SUGGEST_TERM_MAX_LENGTH",
    "SUGGEST_TERM_MIN_LENGTH",
    "suggestions",
]
