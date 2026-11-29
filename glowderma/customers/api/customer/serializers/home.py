"""The storefront landing page (``GET home/``): the shop's numbers, the spotlight, the product rails and the
cashback tiers. Response shapes for the OpenAPI schema only (the view returns the selector's dictionary)."""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from glowderma.core import enums
from glowderma.core.api.fields import PercentField
from glowderma.customers.api.customer.serializers.catalog import ProductCardSerializer


class HomeStatsSerializer(serializers.Serializer[dict[str, Any]]):
    products = serializers.IntegerField(help_text="Visible products.")
    products_in_stock = serializers.IntegerField(
        allow_null=True,
        help_text="Visible products a customer can buy now; null while online selling is off.",
    )
    categories = serializers.IntegerField(help_text="Active categories (as `catalog/categories/` lists).")
    specialists = serializers.IntegerField(help_text="Listed specialists (as `specialists/` lists).")
    clinics = serializers.IntegerField(help_text="Active clinics (as `clinics/` lists).")


class HomeSpotlightSerializer(serializers.Serializer[dict[str, Any]]):
    reason = serializers.ChoiceField(
        choices=enums.HomeSpotlightReason.values,
        allow_null=True,
        help_text="Why the product is shown; null = a frame staff picked that has none of the reasons.",
    )
    product = ProductCardSerializer()


class HomeHeroBenefitSerializer(serializers.Serializer[dict[str, Any]]):
    icon = serializers.ChoiceField(choices=enums.HeroBenefitIcon.values)
    text = serializers.CharField()


class HomeHeroSlideSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField()
    image_url = serializers.CharField(help_text="The 5:4 picture (WebP, up to 2000 px wide): no text in it.")
    image_width = serializers.IntegerField()
    image_height = serializers.IntegerField()
    image_mobile_url = serializers.CharField(
        allow_null=True, help_text="Its 4:5 composition for phones; null = show `image_url` cropped."
    )
    image_mobile_width = serializers.IntegerField(allow_null=True)
    image_mobile_height = serializers.IntegerField(allow_null=True)
    layout = serializers.ChoiceField(
        choices=enums.HeroLayout.values, help_text="Where the text sits and where the picture's product is."
    )
    tone = serializers.ChoiceField(choices=enums.HeroTone.values)
    overlay = serializers.IntegerField(help_text="0-100: how strong the veil behind the text is.")
    badge = serializers.CharField(allow_blank=True)
    headline = serializers.CharField()
    subtitle = serializers.CharField(allow_blank=True)
    benefits = HomeHeroBenefitSerializer(many=True, help_text="Up to 3.")
    product = ProductCardSerializer(help_text="The product as it is now: price, promotion, stock.")


class HomeRailSerializer(serializers.Serializer[dict[str, Any]]):
    key = serializers.ChoiceField(choices=enums.HomeRailKey.values)
    items = ProductCardSerializer(many=True)


class HomeCashbackTierSerializer(serializers.Serializer[dict[str, Any]]):
    from_amount = serializers.IntegerField(help_text="Lifetime purchases from (so'm, inclusive).")
    to_amount = serializers.IntegerField(
        allow_null=True, help_text="Up to (exclusive); null = no upper bound."
    )
    percent = PercentField()


class HomeCashbackSerializer(serializers.Serializer[dict[str, Any]]):
    min_percent = PercentField()
    max_percent = PercentField()
    tiers = HomeCashbackTierSerializer(many=True)


class HomeSerializer(serializers.Serializer[dict[str, Any]]):
    content_language = serializers.ChoiceField(
        choices=enums.ContentLanguage.values, help_text="The response language (Accept-Language)."
    )
    online_sales_enabled = serializers.BooleanField()
    stats = HomeStatsSerializer()
    hero = HomeHeroSlideSerializer(
        many=True,
        help_text=(
            "The promotional slides staff published that show now (inside their dates, their product "
            "visible), in order, at most 8. The website's hero shows them; empty = it shows `spotlight`."
        ),
    )
    spotlight = HomeSpotlightSerializer(
        many=True,
        help_text=(
            "Up to 6 products with an image, each once, taken one per reason in turn (promo, bestseller, "
            "low_stock, new), rotated by the Tashkent hour; or the frames staff picked, in their order."
        ),
    )
    rails = HomeRailSerializer(
        many=True,
        help_text=(
            "`new`, `promo`, `bestsellers` (at least 4 items unless staff picked them) in that order; empty "
            "rails are left out. A rail staff filled by hand shows their products (still visible, and on "
            "promo for `promo`)."
        ),
    )
    categories = serializers.ListField(
        child=serializers.CharField(),
        allow_null=True,
        help_text=(
            "The category slugs staff picked for «Nimadan boshlaymiz?», in order (active ones only); "
            "null = every active category, as `catalog/categories/` lists them."
        ),
    )
    specialists = serializers.ListField(
        child=serializers.IntegerField(),
        allow_null=True,
        help_text=(
            "The specialist ids staff picked for the landing, in order (listed ones only); null = every "
            "specialist `specialists/` lists."
        ),
    )
    cashback = HomeCashbackSerializer(allow_null=True, help_text="The active cashback policy; null = none.")
    feed_cursor = serializers.CharField(
        allow_null=True,
        help_text=(
            "The `catalog/feed/` cursor right after the `new` rail's last product (the landing's unfiltered "
            "feed starts there, so it does not repeat the rail); null = start at the newest (no products, "
            "or a `new` rail staff filled by hand)."
        ),
    )


__all__ = [
    "HomeCashbackSerializer",
    "HomeHeroBenefitSerializer",
    "HomeHeroSlideSerializer",
    "HomeCashbackTierSerializer",
    "HomeRailSerializer",
    "HomeSerializer",
    "HomeSpotlightSerializer",
    "HomeStatsSerializer",
]
