"""The admin panel's global search (``GET search/?q=``): one box over orders, customers, products and
specialists, five rows each.

``reporting`` owns no tables: every section reads the lower modules (their selectors where they have a fit,
their models otherwise — ``customers`` is a sibling layer and cannot be imported). The term is parsed once:

* a leading ``#`` / ``№`` followed by digits, or a bare number of at most seven digits, is an **order id**
  (exact match, the primary key);
* a term of at least seven digits once ``+``, spaces, dashes, dots and brackets are stripped is a **phone**:
  a full number (12 digits starting ``998``, or the 9 local digits) is an exact match on the unique
  ``Customer.phone`` index; any other length of seven or more digits is a substring match (never fewer than
  seven digits, so the scan stays rare);
* everything else is a **name**: the folded trigram match every module's own search uses (``core.search``,
  decision GC-1) on customers, specialists and (through ``catalog``) products. Products also match a digit
  term (their Billz id is their SKU).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from django.db.models import F, Prefetch, Q, QuerySet, Value
from django.db.models.lookups import Contains

from glowderma.accounts.models import Customer
from glowderma.catalog import selectors as catalog_selectors
from glowderma.catalog.models import Product, ProductImage
from glowderma.commerce import selectors as commerce_selectors
from glowderma.commerce.models import Order
from glowderma.core.media import optional_variant_url
from glowderma.core.pii import mask_phone
from glowderma.core.search import SearchFold
from glowderma.professionals import selectors as professional_selectors
from glowderma.professionals.models import Professional

MIN_LENGTH = 2
MAX_LENGTH = 64
SECTION_LIMIT = 5
ORDER_ID_MAX_DIGITS = 7
PHONE_MIN_DIGITS = 7
MAX_ID_DIGITS = 18  # every 18-digit number fits a bigint id
LOCAL_PHONE_DIGITS = 9
FULL_PHONE_DIGITS = 12
COUNTRY_CODE = "998"

_PHONE_NOISE = re.compile(r"[\s\-.()+]")


@dataclass(frozen=True, slots=True)
class ParsedTerm:
    """What the term can mean: ``text`` (the trimmed term without a leading ``#``), ``order_id``,
    ``phone_digits`` (≥ 7 digits) and whether ``text`` has anything but digits (``has_letters``)."""

    text: str
    order_id: int | None
    phone_digits: str | None
    has_letters: bool


def parse(raw: str) -> ParsedTerm:
    """Classify ``raw`` (see the module doc)."""
    term = raw.strip()
    tagged = term[:1] in ("#", "№")
    text = term[1:].strip() if tagged else term
    compact = _PHONE_NOISE.sub("", text)
    digits_only = compact.isascii() and compact.isdigit()
    order_id: int | None = None
    if digits_only and len(compact) <= MAX_ID_DIGITS and (tagged or len(compact) <= ORDER_ID_MAX_DIGITS):
        order_id = int(compact)
    phone = compact if digits_only and len(compact) >= PHONE_MIN_DIGITS else None
    return ParsedTerm(text=text, order_id=order_id, phone_digits=phone, has_letters=not digits_only)


def _phone_q(digits: str) -> Q:
    """The customers whose phone matches ``digits``: an exact (indexed) match for a full number, a
    substring match for a partial one."""
    if len(digits) == FULL_PHONE_DIGITS and digits.startswith(COUNTRY_CODE):
        return Q(phone=f"+{digits}")
    if len(digits) == LOCAL_PHONE_DIGITS:
        return Q(phone=f"+{COUNTRY_CODE}{digits}")
    return Q(phone__contains=digits)


def _customer_q(term: ParsedTerm) -> Q | None:
    condition: Q | None = None
    if term.has_letters and len(term.text) >= MIN_LENGTH:
        condition = Q(Contains(SearchFold(F("name")), SearchFold(Value(term.text))))
        if "@" in term.text:
            condition |= Q(email__contains=term.text.lower())  # stored lower case
    if term.phone_digits is not None:
        phone = _phone_q(term.phone_digits)
        condition = phone if condition is None else condition | phone
    return condition


def _orders(term: ParsedTerm, customers: Q | None) -> list[dict[str, Any]]:
    condition: Q | None = None
    if term.order_id is not None:
        condition = Q(pk=term.order_id)
    if customers is not None:
        matched = Q(customer__in=Customer.objects.filter(customers).values("pk"))
        condition = matched if condition is None else condition | matched
    if condition is None:
        return []
    rows = (
        Order.objects.select_related("customer")
        .filter(condition)
        .order_by("-created_at", "-id")[:SECTION_LIMIT]
    )
    return [
        {
            "id": order.pk,
            "status": order.status,
            "total": order.total,
            "customer_name": order.customer.name,
            "created_at": order.created_at,
        }
        for order in rows
    ]


def _customers(customers: Q | None) -> list[dict[str, Any]]:
    if customers is None:
        return []
    rows = list(Customer.objects.filter(customers).order_by("-registered_at", "-id")[:SECTION_LIMIT])
    counts = commerce_selectors.order_counts_by_customer([row.pk for row in rows]) if rows else {}
    return [
        {
            "id": row.pk,
            "name": row.name,
            "phone_masked": mask_phone(row.phone) if row.phone else None,
            "orders_count": counts.get(row.pk, 0),
        }
        for row in rows
    ]


def _products(term: ParsedTerm) -> list[dict[str, Any]]:
    if len(term.text) < MIN_LENGTH:
        return []
    images = Prefetch("images", queryset=ProductImage.objects.order_by("position", "id"))
    rows: QuerySet[Product] = (
        catalog_selectors.filter_products_search(Product.objects.all(), term.text)
        .annotate(name_sort=catalog_selectors.DISPLAY_NAME)
        .prefetch_related(images)
        .order_by("name_sort", "id")[:SECTION_LIMIT]
    )
    result: list[dict[str, Any]] = []
    for product in rows:
        photos = list(product.images.all())
        result.append(
            {
                "id": product.pk,
                "name": product.display_name,
                "sku": product.billz_id,
                "price": product.price,
                "main_image_thumbnail_url": optional_variant_url(photos[0].file.name, "thumbnail")
                if photos
                else None,
                "status": product.status,
            }
        )
    return result


def _specialists(term: ParsedTerm) -> list[dict[str, Any]]:
    if not term.has_letters or len(term.text) < MIN_LENGTH:
        return []
    rows: QuerySet[Professional] = professional_selectors.filter_specialists(
        Professional.objects.all(), {"search": term.text}
    )[:SECTION_LIMIT]
    return [{"id": row.pk, "name": row.name, "slug": row.slug} for row in rows]


def search(raw: str) -> dict[str, list[dict[str, Any]]]:
    """``GET search/``: up to five rows per section; a term shorter than :data:`MIN_LENGTH` characters (after
    trimming) answers four empty sections without touching the database."""
    empty: dict[str, list[dict[str, Any]]] = {
        "orders": [],
        "customers": [],
        "products": [],
        "specialists": [],
    }
    if len(raw.strip()) < MIN_LENGTH:
        return empty
    term = parse(raw.strip()[:MAX_LENGTH])
    customers = _customer_q(term)
    return {
        "orders": _orders(term, customers),
        "customers": _customers(customers),
        "products": _products(term),
        "specialists": _specialists(term),
    }


__all__ = [
    "MAX_LENGTH",
    "MIN_LENGTH",
    "SECTION_LIMIT",
    "ParsedTerm",
    "parse",
    "search",
]
