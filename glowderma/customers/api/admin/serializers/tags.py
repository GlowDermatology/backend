"""The admin customer tags (admin contract §2.6): the tag list, its write bodies and the body of ``PUT
customers/{id}/tags/``."""

from __future__ import annotations

from typing import Any, cast

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from glowderma.core import enums
from glowderma.core.api.exceptions import field_error
from glowderma.core.api.fields import BoundedListField, SlugField, i18n_dict, i18n_text
from glowderma.customers.models import CustomerTag
from glowderma.customers.services.tags import MAX_CUSTOMER_TAGS

NAME_MAX_LENGTH = 40
NAME_UZ_MIN_LENGTH = 2


class CustomerTagNameSerializer(serializers.Serializer[dict[str, str]]):
    """``name``: ``uz`` 2..40 required; ``ru`` / ``en`` ≤ 40 optional (missing on create → "")."""

    uz = serializers.CharField(max_length=NAME_MAX_LENGTH, min_length=NAME_UZ_MIN_LENGTH)
    ru = serializers.CharField(max_length=NAME_MAX_LENGTH, allow_blank=True, required=False, default="")
    en = serializers.CharField(max_length=NAME_MAX_LENGTH, allow_blank=True, required=False, default="")


class CustomerTagSerializer(serializers.Serializer[CustomerTag]):
    """A customer tag (also the card's ``tags`` rows)."""

    id = serializers.IntegerField()
    slug = serializers.CharField()
    name = serializers.SerializerMethodField()
    color = serializers.ChoiceField(choices=enums.CustomerTagColor.values)
    position = serializers.IntegerField()

    @extend_schema_field(i18n_text(NAME_MAX_LENGTH))
    def get_name(self, obj: CustomerTag) -> dict[str, str]:
        return i18n_dict(obj, "name")


class CustomerTagWriteSerializer(serializers.Serializer[Any]):
    """``POST customer-tags/``: ``name.uz`` 2..40 required; ``ru`` / ``en`` optional."""

    slug = SlugField()
    name = CustomerTagNameSerializer()
    color = serializers.ChoiceField(
        choices=enums.CustomerTagColor.values, default=enums.CustomerTagColor.GRAY
    )

    def validate_slug(self, value: str) -> str:
        if CustomerTag.objects.filter(slug=value).exists():
            raise serializers.ValidationError([field_error("unique")])
        return value


class CustomerTagPatchSerializer(serializers.Serializer[Any]):
    """``PATCH customer-tags/{id}/``: the slug never changes; ``name`` merges per language."""

    name = CustomerTagNameSerializer(required=False)
    color = serializers.ChoiceField(choices=enums.CustomerTagColor.values, required=False)

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        if isinstance(data, dict) and "slug" in data:
            raise serializers.ValidationError({"slug": [field_error("read_only")]})
        return cast(dict[str, Any], super().to_internal_value(data))


class CustomerTagOrderSerializer(serializers.Serializer[dict[str, Any]]):
    """Body of ``PUT customer-tags/order/``: every current slug, in the new order."""

    slugs = serializers.ListField(child=serializers.CharField(max_length=40))


class CustomerTagResultsSerializer(serializers.Serializer[dict[str, Any]]):
    results = CustomerTagSerializer(many=True)


class CustomerTagIdsSerializer(serializers.Serializer[dict[str, Any]]):
    """Body of ``PUT customers/{id}/tags/``: the customer's complete tag set (empty clears it)."""

    tag_ids = BoundedListField(
        child=serializers.IntegerField(min_value=1),
        max_items=MAX_CUSTOMER_TAGS,
        help_text=f"Ids of `customer-tags/`; at most {MAX_CUSTOMER_TAGS}; unknown id → `does_not_exist`.",
    )


__all__ = [
    "CustomerTagNameSerializer",
    "CustomerTagIdsSerializer",
    "CustomerTagOrderSerializer",
    "CustomerTagPatchSerializer",
    "CustomerTagResultsSerializer",
    "CustomerTagSerializer",
    "CustomerTagWriteSerializer",
]
