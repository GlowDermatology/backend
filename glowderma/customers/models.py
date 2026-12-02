"""`customers` owns the signed-in customer's wishlist and, for the admin panel, the staff's notes about a
customer and the customer tags (the colour-coded labels staff attach). Everything else it shows comes from
lower modules through their selectors. The tag links are a through table of their own (``CustomerTagLink``)
instead of a ``ManyToManyField`` so that ``accounts.Customer`` stays untouched."""

from __future__ import annotations

from django.db import models

from glowderma.core import enums
from glowderma.core.models import TimeStampedModel, timestamp_default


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


class CustomerNote(TimeStampedModel):
    """A staff note on a customer's card. The author may edit and delete it (managers and superusers any);
    deleting the staff account keeps the note (``author`` becomes ``NULL``)."""

    customer = models.ForeignKey(
        "accounts.Customer",
        on_delete=models.CASCADE,
        related_name="staff_notes",
        verbose_name="Mijoz",
    )
    author = models.ForeignKey(
        "accounts.StaffUser",
        null=True,
        on_delete=models.SET_NULL,
        related_name="customer_notes",
        verbose_name="Muallif",
    )
    body = models.TextField("Matn")  # 1..2000 characters (serializer)

    class Meta:
        verbose_name = "Mijoz izohi"
        verbose_name_plural = "Mijoz izohlari"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["customer", "-created_at", "-id"], name="customers_note_customer_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.customer_id}: {self.body[:40]}"


class CustomerTag(TimeStampedModel):
    """A label staff attach to customers (VIP, allergy, …): a slug, a name per language, a colour token and a
    position."""

    slug = models.SlugField("Slug", max_length=40, unique=True)  # ^[a-z0-9-]{2,40}$
    name_uz = models.CharField("Nomi (uz)", max_length=40)
    name_ru = models.CharField("Nomi (ru)", max_length=40, blank=True)
    name_en = models.CharField("Nomi (en)", max_length=40, blank=True)
    color = models.CharField(
        "Rang", max_length=8, choices=enums.CustomerTagColor.choices, default=enums.CustomerTagColor.GRAY
    )
    position = models.PositiveIntegerField("Tartib", default=0)

    class Meta:
        verbose_name = "Mijoz yorlig‘i"
        verbose_name_plural = "Mijoz yorliqlari"
        ordering = ["position", "id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(slug__regex=r"^[a-z0-9-]{2,40}$"), name="customertag_slug_format"
            ),
            models.CheckConstraint(
                condition=~models.Q(slug__in=["order", "none"]), name="customertag_slug_not_reserved"
            ),
            models.CheckConstraint(condition=~models.Q(name_uz=""), name="customertag_name_uz_required"),
        ]
        indexes = [models.Index(fields=["position", "id"], name="customers_tag_position")]

    def __str__(self) -> str:
        return f"{self.slug}: {self.name_uz}"


class CustomerTagLink(models.Model):
    """A tag attached to a customer. Deleting the customer or the tag removes the link."""

    customer = models.ForeignKey(
        "accounts.Customer",
        on_delete=models.CASCADE,
        related_name="tag_links",
        verbose_name="Mijoz",
    )
    tag = models.ForeignKey(
        CustomerTag,
        on_delete=models.CASCADE,
        related_name="links",
        verbose_name="Yorliq",
    )
    created_at = models.DateTimeField("Qo‘shilgan vaqt", default=timestamp_default, editable=False)

    class Meta:
        verbose_name = "Mijoz yorlig‘i ulanishi"
        verbose_name_plural = "Mijoz yorlig‘i ulanishlari"
        constraints = [
            models.UniqueConstraint(fields=["customer", "tag"], name="customers_tag_link_unique"),
        ]
        indexes = [models.Index(fields=["tag", "customer"], name="customers_tag_link_tag_idx")]

    def __str__(self) -> str:
        return f"{self.customer_id}:{self.tag_id}"
