"""The landing's hero slides as the website and the admin panel read them (``catalog.hero`` owns the rows).

The website (``GET home/`` ``hero``) gets the published slides inside their dates whose product customers can
see, each with that product's card as it is now: the price, the stock and the promotion are the product's,
so a slide never shows a stale price. Texts are in the request's language, falling back to Uzbek (customer
contract §1.4).

The admin «Bosh sahifa» (admin contract §2.22) gets each slide with the copy staff edit (``draft``), the copy
the website shows (``live``, ``null`` until published), whether they differ, whether the slide is on the
landing now and, if not, why. ``product.card`` is the same card customers get (Uzbek names): the preview draws
the real price, promotion and stock from it; it is ``null`` for a product customers cannot see.

Admin queries: the slides with their copies (one read and a prefetch), one product read and one
``product_cards`` call for the visible ones, and the first image of the others.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from glowderma.catalog import hero as catalog_hero
from glowderma.catalog.models import HeroSlide, HeroSlideContent, ProductImage
from glowderma.core import enums, timeutils
from glowderma.core.api.fields import i18n_dict
from glowderma.core.media import absolute_media_url, optional_variant_url
from glowderma.customers.selectors import common
from glowderma.customers.selectors.catalog import products


def _picture(content: HeroSlideContent, field: str) -> dict[str, Any]:
    name = getattr(content, field).name
    return {
        f"{field}_url": absolute_media_url(name) if name else None,
        f"{field}_width": getattr(content, f"{field}_width") if name else None,
        f"{field}_height": getattr(content, f"{field}_height") if name else None,
    }


def looks(content: HeroSlideContent) -> dict[str, Any]:
    """The pictures and the allowlisted looks of a copy (the same keys for the website and the admin)."""
    return {
        **_picture(content, "image"),
        **_picture(content, "image_mobile"),
        "layout": content.layout,
        "tone": content.tone,
        "overlay": content.overlay,
    }


def slide_payload(slide_id: int, live: HeroSlideContent, card: dict[str, Any], lang: str) -> dict[str, Any]:
    return {
        "id": slide_id,
        **looks(live),
        "badge": common.localized_field(live, "badge", lang),
        "headline": common.localized_field(live, "headline", lang),
        "subtitle": common.localized_field(live, "subtitle", lang),
        "benefits": [
            {"icon": benefit["icon"], "text": benefit.get(lang) or benefit.get("uz") or ""}
            for benefit in (live.benefits or [])
            if benefit.get("uz")
        ],
        "product": card,
    }


ADMIN_LANGUAGE = enums.ContentLanguage.UZ.value


def content_payload(content: HeroSlideContent) -> dict[str, Any]:
    return {
        **looks(content),
        "headline": i18n_dict(content, "headline"),
        "subtitle": i18n_dict(content, "subtitle"),
        "badge": i18n_dict(content, "badge"),
        "benefits": [
            {
                "icon": benefit["icon"],
                "text": {language: benefit.get(language) or "" for language in catalog_hero.LANGUAGES},
            }
            for benefit in (content.benefits or [])
        ],
    }


def _issue(slide: HeroSlide, visible: bool, now: Any) -> str | None:
    if slide.status != enums.HeroSlideStatus.PUBLISHED:
        return None
    if not visible:
        return enums.HeroSlideIssue.PRODUCT_HIDDEN.value
    if slide.starts_at is not None and slide.starts_at > now:
        return enums.HeroSlideIssue.SCHEDULED.value
    if slide.ends_at is not None and slide.ends_at <= now:
        return enums.HeroSlideIssue.ENDED.value
    return None


def _payloads(slides: Sequence[HeroSlide]) -> list[dict[str, Any]]:
    now = timeutils.now()
    product_ids = {slide.product_id for slide in slides}
    rows = list(products.customer_products().filter(pk__in=product_ids)) if product_ids else []
    cards = {card["id"]: card for card in products.product_cards(rows, ADMIN_LANGUAGE)}
    hidden = product_ids - set(cards)
    images: dict[int, str] = {}
    for image in ProductImage.objects.filter(product_id__in=hidden).order_by("product_id", "position", "id"):
        images.setdefault(image.product_id, str(image.file.name))
    payloads = []
    for slide in slides:
        product = slide.product
        card = cards.get(slide.product_id)
        draft = catalog_hero.content_of(slide, enums.HeroSlideStage.DRAFT)
        live = catalog_hero.content_of(slide, enums.HeroSlideStage.LIVE)
        issue = _issue(slide, card is not None, now)
        payloads.append(
            {
                "id": slide.pk,
                "status": slide.status,
                "position": slide.position,
                "starts_at": slide.starts_at,
                "ends_at": slide.ends_at,
                "published_at": slide.published_at,
                "created_at": slide.created_at,
                "updated_at": slide.updated_at,
                "created_by": slide.created_by.full_name or slide.created_by.email
                if slide.created_by
                else None,
                "updated_by": slide.updated_by.full_name or slide.updated_by.email
                if slide.updated_by
                else None,
                "product": {
                    "id": slide.product_id,
                    "name": product.name_uz or product.billz_name,
                    "price": product.price,
                    "image_url": card["main_image_thumbnail_url"]
                    if card is not None
                    else optional_variant_url(images.get(slide.product_id), "thumbnail"),
                    "visible": card is not None,
                    "card": card,
                },
                "draft": content_payload(draft) if draft is not None else None,
                "live": content_payload(live) if live is not None else None,
                "has_changes": catalog_hero.has_changes(slide),
                "showing": slide.status == enums.HeroSlideStatus.PUBLISHED
                and live is not None
                and issue is None,
                "issue": issue,
            }
        )
    return payloads


def hero_slides(*, archived: bool = False) -> list[dict[str, Any]]:
    """The working list in the carousel's order, or the archive (newest first)."""
    slides = catalog_hero.slide_queryset()
    if archived:
        slides = slides.filter(status=enums.HeroSlideStatus.ARCHIVED).order_by("-updated_at", "-id")
    else:
        slides = slides.exclude(status=enums.HeroSlideStatus.ARCHIVED).order_by("position", "id")
    return _payloads(list(slides))


def hero_slide(slide: HeroSlide) -> dict[str, Any]:
    return _payloads([slide])[0]


__all__ = [
    "content_payload",
    "hero_slide",
    "hero_slides",
    "looks",
    "slide_payload",
]
