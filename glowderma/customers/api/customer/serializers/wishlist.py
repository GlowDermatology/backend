"""Wishlist shapes (customer contract §2.16); the cards are the catalog's ``ProductCardSerializer``."""

from __future__ import annotations

from typing import Any

from rest_framework import serializers


class WishlistIdsSerializer(serializers.Serializer[dict[str, Any]]):
    ids = serializers.ListField(
        child=serializers.IntegerField(),
        help_text="Saved product ids a customer can see, newest first, at most 500.",
    )


class WishlistEntrySerializer(serializers.Serializer[dict[str, Any]]):
    product_id = serializers.IntegerField()
