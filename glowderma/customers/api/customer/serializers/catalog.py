"""Public catalog shapes (customer contract §2.3): the product list query, product cards and details, banners
and categories."""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from glowderma.catalog.models import Brand, SkinConcern, SkinType
from glowderma.core import enums
from glowderma.core.api.exceptions import field_error
from glowderma.core.api.fields import AwareDateTimeField, QueryBooleanField
from glowderma.core.api.renditions import ImageRenditionsSerializer
from glowderma.customers import selectors

SEARCH_MAX_LENGTH = 64


CATEGORY_SLUG_MAX_LENGTH = 64


ATTRIBUTE_SLUG_MAX_LENGTH = 40
PRICE_FILTER_MAX = 1_000_000_000_000


class SlugListField(serializers.CharField):
    """A comma-separated list of slugs (``?brand=a,b``): at most ``selectors.MAX_FACET_SLUGS`` (else
    ``max_items``), blanks dropped, repeats merged; an over-long slug can match nothing (``invalid_choice``).
    The value is a ``list[str]`` (``[]`` = no filter)."""

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("allow_blank", True)  # ``?brand=`` = no filter
        super().__init__(**kwargs)

    def to_internal_value(self, data: Any) -> list[str]:  # type: ignore[override]
        text = super().to_internal_value(data)
        slugs = list(dict.fromkeys(part.strip() for part in text.split(",") if part.strip()))
        if len(slugs) > selectors.MAX_FACET_SLUGS:
            raise serializers.ValidationError(field_error("max_items", limit=selectors.MAX_FACET_SLUGS))
        if any(len(slug) > ATTRIBUTE_SLUG_MAX_LENGTH for slug in slugs):
            raise serializers.ValidationError([field_error("invalid_choice")])
        return slugs


class CatalogFilterQuerySerializer(serializers.Serializer[dict[str, Any]]):
    """The filters ``catalog/products/`` and ``catalog/facets/`` share. Attribute filters take comma-separated
    slugs (at most 10): alternatives within one filter, all filters together; an unknown or inactive slug is
    400 `invalid_choice`."""

    search = serializers.CharField(required=False, allow_blank=True, trim_whitespace=True)
    category = serializers.CharField(required=False)
    in_stock = QueryBooleanField(required=False)
    promo = QueryBooleanField(required=False)
    brand = SlugListField(required=False, help_text="Brand slugs, comma-separated (at most 10).")
    skin_type = SlugListField(required=False, help_text="Skin-type slugs, comma-separated (at most 10).")
    concern = SlugListField(required=False, help_text="Concern slugs, comma-separated (at most 10).")
    price_min = serializers.IntegerField(
        required=False, min_value=0, max_value=PRICE_FILTER_MAX, help_text="Lowest price, in so'm."
    )
    price_max = serializers.IntegerField(
        required=False, min_value=0, max_value=PRICE_FILTER_MAX, help_text="Highest price, in so'm."
    )

    def validate_search(self, value: str) -> str:
        return value.strip()[:SEARCH_MAX_LENGTH]

    def validate_category(self, value: str) -> str:
        # An over-long slug can match no category: ``invalid_choice`` like any unknown slug (C§2.3).
        if len(value) > CATEGORY_SLUG_MAX_LENGTH:
            raise serializers.ValidationError([field_error("invalid_choice")])
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        low, high = attrs.get("price_min"), attrs.get("price_max")
        if low is not None and high is not None and low > high:
            raise serializers.ValidationError({"price_max": [field_error("min_value", limit=low)]})
        errors: dict[str, list[Any]] = {}
        for key, model in (("brand", Brand), ("skin_type", SkinType), ("concern", SkinConcern)):
            if not attrs.get(key):
                attrs.pop(key, None)
                continue
            ids = selectors.active_ids(model, attrs[key])
            if ids is None:
                errors[key] = [field_error("invalid_choice")]
            else:
                attrs[key] = ids
        if errors:
            raise serializers.ValidationError(errors)
        return attrs

    def to_filters(self, category: Any = None) -> selectors.CatalogFilters:
        """The validated query as ``CatalogFilters`` (``category``: the resolved active category, if any)."""
        data = self.validated_data
        return selectors.CatalogFilters(
            search=data.get("search", ""),
            category=category,
            in_stock=data.get("in_stock"),
            promo=data.get("promo"),
            brands=data.get("brand", ()),
            skin_types=data.get("skin_type", ()),
            concerns=data.get("concern", ()),
            price_min=data.get("price_min"),
            price_max=data.get("price_max"),
        )


class ProductListQuerySerializer(CatalogFilterQuerySerializer):
    ordering = serializers.ChoiceField(
        choices=enums.CustomerProductOrdering.values,
        required=False,
        default=enums.CustomerProductOrdering.DEFAULT,
    )


class FacetsQuerySerializer(CatalogFilterQuerySerializer):
    pass


class SuggestQuerySerializer(serializers.Serializer[dict[str, Any]]):
    q = serializers.CharField(
        required=False,
        allow_blank=True,
        trim_whitespace=True,
        help_text="2 to 64 characters (after the search folding); shorter terms answer three empty lists.",
    )


class ProductFeedQuerySerializer(serializers.Serializer[dict[str, Any]]):
    cursor = serializers.CharField(
        required=False,
        allow_blank=True,
        trim_whitespace=True,
        help_text="Opaque: the `next_cursor` of the previous page; absent or empty = the first page.",
    )
    category = serializers.CharField(required=False, help_text="A category slug.")

    def validate_cursor(self, value: str) -> selectors.FeedCursor | None:
        if not value:
            return None
        cursor = selectors.decode_cursor(value)
        if cursor is None:
            raise serializers.ValidationError([field_error("invalid")])
        return cursor

    def validate_category(self, value: str) -> str:
        if len(value) > CATEGORY_SLUG_MAX_LENGTH:
            raise serializers.ValidationError([field_error("invalid_choice")])
        return value


class ProductCategorySerializer(serializers.Serializer[dict[str, Any]]):
    slug = serializers.CharField()
    name = serializers.CharField()


class ProductBrandSerializer(serializers.Serializer[dict[str, Any]]):
    slug = serializers.CharField()
    name = serializers.CharField(help_text="In the requested language, else Uzbek.")


class ProductCardSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField()
    slug = serializers.CharField(help_text="The website URL segment (B-W1); `catalog/products/{slug}/`.")
    name = serializers.CharField()
    content_language = serializers.ChoiceField(
        choices=enums.ContentLanguage.values,
        help_text=(
            "Language of `name` (and, where set, the other texts): the requested language, or `uz` when the "
            "name fell back to Uzbek or to the Billz name."
        ),
    )
    sku = serializers.CharField(
        allow_null=True,
        help_text="The Billz product id / barcode (`billz_id`), the shop's article code; null if unknown.",
    )
    volume = serializers.CharField()
    price = serializers.IntegerField()
    promo = serializers.BooleanField()
    category = ProductCategorySerializer(allow_null=True)
    brand = ProductBrandSerializer(allow_null=True, help_text="Null when the product has no active brand.")
    main_image_url = serializers.URLField(allow_null=True)
    main_image_thumbnail_url = serializers.URLField(allow_null=True, help_text="400 px WebP variant.")
    main_image_medium_url = serializers.URLField(allow_null=True, help_text="1000 px WebP variant.")
    main_image_renditions = ImageRenditionsSerializer(
        help_text="The main image's screen shapes; each null until staff set it (use the image then)."
    )
    available = serializers.IntegerField()
    stock_status = serializers.ChoiceField(choices=enums.StockStatus.values)
    in_cart_quantity = serializers.IntegerField()
    updated_at = AwareDateTimeField(help_text="Last change of the product page (sitemap `lastmod`).")


class FacetValueSerializer(serializers.Serializer[dict[str, Any]]):
    slug = serializers.CharField()
    name = serializers.CharField(help_text="In the requested language, else Uzbek.")
    count = serializers.IntegerField(help_text="Visible products with this value under every other filter.")


class FacetPriceSerializer(serializers.Serializer[dict[str, Any]]):
    min = serializers.IntegerField()
    max = serializers.IntegerField()


class FacetsSerializer(serializers.Serializer[dict[str, Any]]):
    brands = FacetValueSerializer(many=True)
    skin_types = FacetValueSerializer(many=True)
    concerns = FacetValueSerializer(many=True)
    price = FacetPriceSerializer(
        allow_null=True, help_text="Cheapest and dearest product under every other filter; null if none."
    )


class SuggestProductSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField()
    slug = serializers.CharField()
    name = serializers.CharField()
    price = serializers.IntegerField()
    main_image_thumbnail_url = serializers.URLField(allow_null=True, help_text="400 px WebP variant.")
    available = serializers.IntegerField(help_text="Units a customer can buy now (as on the product card).")


class SuggestNameSerializer(serializers.Serializer[dict[str, Any]]):
    slug = serializers.CharField()
    name = serializers.CharField()


class SuggestSerializer(serializers.Serializer[dict[str, Any]]):
    products = SuggestProductSerializer(many=True, help_text="Up to 6.")
    categories = SuggestNameSerializer(many=True, help_text="Up to 3.")
    brands = SuggestNameSerializer(many=True, help_text="Up to 3.")


class ProductFeedSerializer(serializers.Serializer[dict[str, Any]]):
    results = ProductCardSerializer(many=True, help_text="Up to 24 cards, newest first.")
    next_cursor = serializers.CharField(allow_null=True, help_text="Pass as `cursor`; null on the last page.")


class CustomerProductImageSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField()
    url = serializers.URLField()
    thumbnail_url = serializers.URLField(help_text="400 px WebP variant.")
    medium_url = serializers.URLField(help_text="1000 px WebP variant.")
    position = serializers.IntegerField()
    renditions = ImageRenditionsSerializer()
    alt = serializers.CharField(
        help_text="Alt text in this language (else Uzbek); without one, the product name."
    )


class ProductDetailSerializer(ProductCardSerializer):
    short_description = serializers.CharField(
        help_text='One-paragraph summary in this language (else Uzbek); "" = none.'
    )
    description = serializers.CharField()
    ingredients = serializers.CharField()
    usage = serializers.CharField()
    images = CustomerProductImageSerializer(many=True)
    max_quantity = serializers.IntegerField()
    seo_title = serializers.CharField(help_text='Staff-written page title in this language; "" = none.')
    seo_description = serializers.CharField(help_text='Staff-written meta description; "" = none.')


class CustomerBannerLinkSerializer(serializers.Serializer[dict[str, Any]]):
    kind = serializers.ChoiceField(choices=enums.BannerLinkKind.values)
    product_id = serializers.IntegerField(allow_null=True)
    category = serializers.CharField(allow_null=True)
    url = serializers.CharField(
        allow_null=True, help_text="Kind `url`: the https link the app opens; else null."
    )


class CustomerBannerSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField()
    title = serializers.CharField()
    image_url = serializers.URLField(allow_null=True)
    image_thumbnail_url = serializers.URLField(allow_null=True, help_text="400 px WebP variant.")
    image_medium_url = serializers.URLField(allow_null=True, help_text="1000 px WebP variant.")
    image_width = serializers.IntegerField()
    image_height = serializers.IntegerField()
    link = CustomerBannerLinkSerializer()


class CustomerBannerListSerializer(serializers.Serializer[dict[str, Any]]):
    results = CustomerBannerSerializer(many=True)


class CustomerCategorySerializer(serializers.Serializer[dict[str, Any]]):
    slug = serializers.CharField()
    name = serializers.CharField()
    content_language = serializers.ChoiceField(
        choices=enums.ContentLanguage.values,
        help_text="Language of `name`: the requested language, or `uz` when it fell back to Uzbek.",
    )
    image_url = serializers.URLField(allow_null=True)
    image_thumbnail_url = serializers.URLField(allow_null=True, help_text="400 px WebP variant.")
    image_medium_url = serializers.URLField(allow_null=True, help_text="1000 px WebP variant.")
    product_count = serializers.IntegerField()
    updated_at = AwareDateTimeField()
    seo_title = serializers.CharField()
    seo_description = serializers.CharField()


class CustomerCategoryListSerializer(serializers.Serializer[dict[str, Any]]):
    results = CustomerCategorySerializer(many=True)


__all__ = [
    "ATTRIBUTE_SLUG_MAX_LENGTH",
    "CATEGORY_SLUG_MAX_LENGTH",
    "PRICE_FILTER_MAX",
    "SEARCH_MAX_LENGTH",
    "CatalogFilterQuerySerializer",
    "CustomerBannerLinkSerializer",
    "CustomerBannerListSerializer",
    "CustomerBannerSerializer",
    "CustomerCategoryListSerializer",
    "CustomerCategorySerializer",
    "CustomerProductImageSerializer",
    "FacetPriceSerializer",
    "FacetValueSerializer",
    "FacetsQuerySerializer",
    "FacetsSerializer",
    "ProductBrandSerializer",
    "ProductCardSerializer",
    "ProductCategorySerializer",
    "ProductDetailSerializer",
    "ProductFeedQuerySerializer",
    "ProductFeedSerializer",
    "ProductListQuerySerializer",
    "SlugListField",
    "SuggestNameSerializer",
    "SuggestProductSerializer",
    "SuggestQuerySerializer",
    "SuggestSerializer",
]
