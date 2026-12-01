"""`customers` owns one table: the signed-in customer's wishlist. Everything else it shows comes from lower
modules through their selectors."""

from __future__ import annotations

from django.db import models

from glowderma.core.models import timestamp_default


class WishlistItem(models.Model):
    """A product a customer saved. Rows of hidden or deleted products stay (they reappear when the product is
    visible again); the API skips them. Deleting the customer or the product removes the row."""

    customer = models.ForeignKey(
        "accounts.Customer",
        on_delete=models.CASCADE,
        related_name="wishlist_items",
        verbose_name="Mijoz",
    )
    product = models.ForeignKey(
        "catalog.Product",
        on_delete=models.CASCADE,
        related_name="wishlist_items",
        verbose_name="Mahsulot",
    )
    created_at = models.DateTimeField("Qo‘shilgan vaqt", default=timestamp_default, editable=False)

    class Meta:
        verbose_name = "Sevimli mahsulot"
        verbose_name_plural = "Sevimli mahsulotlar"
        constraints = [
            models.UniqueConstraint(fields=["customer", "product"], name="customers_wishlist_unique"),
        ]
        indexes = [
            models.Index(fields=["customer", "-created_at"], name="customers_wishlist_recent"),
        ]

    def __str__(self) -> str:
        return f"{self.customer_id}:{self.product_id}"
