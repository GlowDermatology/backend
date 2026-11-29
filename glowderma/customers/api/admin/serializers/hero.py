"""Admin serializers of the hero slides (admin contract §2.22): a slide with its draft and live copies, the
writes (create, edit, picture, order) and their limits."""

from __future__ import annotations

import json
from typing import Any

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from glowderma.catalog import hero as catalog_hero
from glowderma.catalog.models import (
    HERO_BADGE_MAX,
    HERO_BENEFIT_MAX,
    HERO_BENEFITS_MAX,
    HERO_HEADLINE_MAX,
    HERO_SUBTITLE_MAX,
    Product,
)
from glowderma.core import enums
from glowderma.core.api.exceptions import field_error
from glowderma.core.api.fields import AwareDateTimeField, QueryBooleanField
from glowderma.customers.api.customer.serializers.catalog import ProductCardSerializer


def _texts(limit: int) -> type[serializers.Serializer[dict[str, str]]]:
    """``{"uz", "ru", "en"}`` of at most ``limit`` characters each; every leaf optional (a PATCH merges)."""

    class Texts(serializers.Serializer[dict[str, str]]):
        uz = serializers.CharField(max_length=limit, allow_blank=True, required=False)
        ru = serializers.CharField(max_length=limit, allow_blank=True, required=False)
        en = serializers.CharField(max_length=limit, allow_blank=True, required=False)

    Texts.__name__ = f"HeroTexts{limit}"
    return Texts


HeadlineSerializer = _texts(HERO_HEADLINE_MAX)
SubtitleSerializer = _texts(HERO_SUBTITLE_MAX)
BadgeSerializer = _texts(HERO_BADGE_MAX)
BenefitTextSerializer = _texts(HERO_BENEFIT_MAX)


class HeroBenefitSerializer(serializers.Serializer[dict[str, Any]]):
    icon = serializers.ChoiceField(choices=enums.HeroBenefitIcon.values)
    text = BenefitTextSerializer(help_text="A benefit with no Uzbek text is dropped.")


class HeroContentSerializer(serializers.Serializer[dict[str, Any]]):
    image_url = serializers.CharField(allow_null=True, help_text="The 5:4 picture; null = none yet.")
    image_width = serializers.IntegerField(allow_null=True)
    image_height = serializers.IntegerField(allow_null=True)
    image_mobile_url = serializers.CharField(allow_null=True, help_text="The 4:5 phone picture, if any.")
    image_mobile_width = serializers.IntegerField(allow_null=True)
    image_mobile_height = serializers.IntegerField(allow_null=True)
    layout = serializers.ChoiceField(choices=enums.HeroLayout.values)
    tone = serializers.ChoiceField(choices=enums.HeroTone.values)
    overlay = serializers.IntegerField(min_value=0, max_value=100)
    headline = HeadlineSerializer()
    subtitle = SubtitleSerializer()
    badge = BadgeSerializer()
    benefits = HeroBenefitSerializer(many=True)


class HeroSlideProductSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField()
    name = serializers.CharField(help_text="The Uzbek name.")
    price = serializers.IntegerField()
    image_url = serializers.CharField(allow_null=True, help_text="400 px WebP variant.")
    visible = serializers.BooleanField(help_text="Customers can see the product now.")
    card = ProductCardSerializer(
        allow_null=True, help_text="The product as customers see it now (the preview's price and stock)."
    )


class HeroSlideSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField()
    status = serializers.ChoiceField(choices=enums.HeroSlideStatus.values)
    position = serializers.IntegerField()
    starts_at = serializers.DateTimeField(allow_null=True)
    ends_at = serializers.DateTimeField(allow_null=True)
    published_at = serializers.DateTimeField(allow_null=True)
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()
    created_by = serializers.CharField(allow_null=True)
    updated_by = serializers.CharField(allow_null=True)
    product = HeroSlideProductSerializer()
    draft = HeroContentSerializer(help_text="The copy staff edit.")
    live = HeroContentSerializer(
        allow_null=True, help_text="The copy the website shows; null = never published."
    )
    has_changes = serializers.BooleanField(help_text="The draft differs from what the website shows.")
    showing = serializers.BooleanField(help_text="On the landing now.")
    issue = serializers.ChoiceField(
        choices=enums.HeroSlideIssue.values,
        allow_null=True,
        help_text="Why a published slide is not on the landing now; null otherwise.",
    )


class HeroSlidesSerializer(serializers.Serializer[dict[str, Any]]):
    results = HeroSlideSerializer(many=True)


class HeroSlidesQuerySerializer(serializers.Serializer[dict[str, Any]]):
    archived = QueryBooleanField(required=False, default=False)


class HeroSlideCreateSerializer(serializers.Serializer[dict[str, Any]]):
    product_id = serializers.IntegerField()
    layout = serializers.ChoiceField(choices=enums.HeroLayout.values, required=False)
    tone = serializers.ChoiceField(choices=enums.HeroTone.values, required=False)

    def validate_product_id(self, value: int) -> Product:
        product = Product.objects.filter(pk=value).first()
        if product is None:
            raise serializers.ValidationError(field_error("does_not_exist"))
        return product


class HeroSlidePatchSerializer(serializers.Serializer[dict[str, Any]]):
    """``PATCH hero-slides/{id}/``: every key optional. ``headline`` / ``subtitle`` / ``badge`` leaves are
    merged, ``benefits`` replaces the list, a ``null`` date clears it."""

    product_id = serializers.IntegerField(required=False)
    starts_at = AwareDateTimeField(required=False, allow_null=True)
    ends_at = AwareDateTimeField(required=False, allow_null=True)
    headline = HeadlineSerializer(required=False)
    subtitle = SubtitleSerializer(required=False)
    badge = BadgeSerializer(required=False)
    benefits = serializers.ListField(
        child=HeroBenefitSerializer(), required=False, max_length=HERO_BENEFITS_MAX
    )
    layout = serializers.ChoiceField(choices=enums.HeroLayout.values, required=False)
    tone = serializers.ChoiceField(choices=enums.HeroTone.values, required=False)
    overlay = serializers.IntegerField(min_value=0, max_value=100, required=False)

    def validate_product_id(self, value: int) -> Product:
        product = Product.objects.filter(pk=value).first()
        if product is None:
            raise serializers.ValidationError(field_error("does_not_exist"))
        return product

    def to_input(self) -> catalog_hero.SlideInput:
        data = self.validated_data
        benefits = data.get("benefits")
        return catalog_hero.SlideInput(
            product=data.get("product_id"),
            starts_at=data.get("starts_at"),
            starts_at_set="starts_at" in data,
            ends_at=data.get("ends_at"),
            ends_at_set="ends_at" in data,
            headline=data.get("headline"),
            subtitle=data.get("subtitle"),
            badge=data.get("badge"),
            benefits=None
            if benefits is None
            else [{"icon": benefit["icon"], **benefit["text"]} for benefit in benefits],
            layout=data.get("layout"),
            tone=data.get("tone"),
            overlay=data.get("overlay"),
        )


@extend_schema_field({"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4})
class CropField(serializers.Field[list[float], Any, list[float], Any]):
    """``[x, y, width, height]`` as shares of the photo (0-1): a JSON array, or its text in a multipart
    part."""

    def to_internal_value(self, data: Any) -> list[float]:
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except ValueError as exc:
                raise serializers.ValidationError(field_error("invalid")) from exc
        numbers = isinstance(data, list) and len(data) == 4
        if not numbers or not all(
            isinstance(value, int | float) and not isinstance(value, bool) for value in data
        ):
            raise serializers.ValidationError(field_error("invalid"))
        return [float(value) for value in data]

    def to_representation(self, value: list[float]) -> list[float]:
        return value


class HeroPictureSerializer(serializers.Serializer[dict[str, Any]]):
    """The form of ``PUT hero-slides/{id}/picture/`` (multipart); the view reads the file part ``image``."""

    shape = serializers.ChoiceField(choices=enums.HeroImageShape.values)
    crop = CropField(
        required=False, help_text="[x, y, width, height], shares of the photo; omitted = middle."
    )


class HeroPictureQuerySerializer(serializers.Serializer[dict[str, Any]]):
    shape = serializers.ChoiceField(choices=enums.HeroImageShape.values)


class HeroSlideOrderSerializer(serializers.Serializer[dict[str, Any]]):
    ids = serializers.ListField(child=serializers.IntegerField(), allow_empty=True)


__all__ = [
    "CropField",
    "HeroBenefitSerializer",
    "HeroContentSerializer",
    "HeroPictureQuerySerializer",
    "HeroPictureSerializer",
    "HeroSlideCreateSerializer",
    "HeroSlideOrderSerializer",
    "HeroSlidePatchSerializer",
    "HeroSlideProductSerializer",
    "HeroSlideSerializer",
    "HeroSlidesQuerySerializer",
    "HeroSlidesSerializer",
]
