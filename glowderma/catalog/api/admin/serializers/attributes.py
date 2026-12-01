"""The admin product attributes (brands, skin types, concerns): one shape each, with its write bodies.

The three lists share every rule (slug, translated name, active flag, position), so the base classes carry
them and the per-list subclasses only name the model (and give OpenAPI distinct component names).
"""

from __future__ import annotations

from typing import Any, ClassVar, cast

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from glowderma.catalog.api.admin.serializers.fields import UZ_NAME_MIN_LENGTH
from glowderma.catalog.models import Brand, ProductAttribute, SkinConcern, SkinType
from glowderma.core.api.exceptions import field_error
from glowderma.core.api.fields import QueryBooleanField, SlugField, i18n_dict, i18n_text


class AttributeNameSerializer(serializers.Serializer[dict[str, str]]):
    """``name``: ``uz`` 2..60 required; ``ru`` / ``en`` ≤ 60 optional (missing on create → "")."""

    uz = serializers.CharField(max_length=60, min_length=UZ_NAME_MIN_LENGTH)
    ru = serializers.CharField(max_length=60, allow_blank=True, required=False, default="")
    en = serializers.CharField(max_length=60, allow_blank=True, required=False, default="")


class AttributeSerializer(serializers.Serializer[ProductAttribute]):
    """A brand / skin type / concern; instances come from ``selectors.attribute_queryset``."""

    id = serializers.IntegerField()
    slug = serializers.CharField()
    name = serializers.SerializerMethodField()
    position = serializers.IntegerField()
    is_active = serializers.BooleanField()
    product_count = serializers.IntegerField(help_text="Every product that has it, whatever its status.")
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()

    @extend_schema_field(i18n_text(60))
    def get_name(self, obj: ProductAttribute) -> dict[str, str]:
        return i18n_dict(obj, "name")


class AttributeListQuerySerializer(serializers.Serializer[dict[str, Any]]):
    is_active = QueryBooleanField(required=False)


class AttributeWriteSerializer(serializers.Serializer[Any]):
    """``POST`` and ``PATCH`` (``partial``; the slug is then read-only: it never changes)."""

    model: ClassVar[type[ProductAttribute]]

    slug = SlugField()
    name = AttributeNameSerializer()
    is_active = serializers.BooleanField(required=False, default=True)

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        if self.instance is not None and isinstance(data, dict) and "slug" in data:
            raise serializers.ValidationError({"slug": [field_error("read_only")]})
        return cast(dict[str, Any], super().to_internal_value(data))

    def validate_slug(self, value: str) -> str:
        if self.model.objects.filter(slug=value).exists():
            raise serializers.ValidationError([field_error("unique")])
        return value


class AttributeOrderSerializer(serializers.Serializer[dict[str, Any]]):
    """Body of ``PUT <list>/order/``: every current slug, in the new order."""

    slugs = serializers.ListField(child=serializers.CharField(max_length=40))


class BrandSerializer(AttributeSerializer):
    pass


class BrandWriteSerializer(AttributeWriteSerializer):
    model = Brand


class BrandPatchSerializer(BrandWriteSerializer):
    pass


class BrandResultsSerializer(serializers.Serializer[dict[str, Any]]):
    results = BrandSerializer(many=True)


class SkinTypeSerializer(AttributeSerializer):
    pass


class SkinTypeWriteSerializer(AttributeWriteSerializer):
    model = SkinType


class SkinTypePatchSerializer(SkinTypeWriteSerializer):
    pass


class SkinTypeResultsSerializer(serializers.Serializer[dict[str, Any]]):
    results = SkinTypeSerializer(many=True)


class ConcernSerializer(AttributeSerializer):
    pass


class ConcernWriteSerializer(AttributeWriteSerializer):
    model = SkinConcern


class ConcernPatchSerializer(ConcernWriteSerializer):
    pass


class ConcernResultsSerializer(serializers.Serializer[dict[str, Any]]):
    results = ConcernSerializer(many=True)


__all__ = [
    "AttributeListQuerySerializer",
    "AttributeNameSerializer",
    "AttributeOrderSerializer",
    "AttributeSerializer",
    "AttributeWriteSerializer",
    "BrandPatchSerializer",
    "BrandResultsSerializer",
    "BrandSerializer",
    "BrandWriteSerializer",
    "ConcernPatchSerializer",
    "ConcernResultsSerializer",
    "ConcernSerializer",
    "ConcernWriteSerializer",
    "SkinTypePatchSerializer",
    "SkinTypeResultsSerializer",
    "SkinTypeSerializer",
    "SkinTypeWriteSerializer",
]
