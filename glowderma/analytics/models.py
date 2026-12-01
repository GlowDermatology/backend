"""`AnalyticsEvent`: one visitor action. Purged after ``ANALYTICS_RETENTION_DAYS`` (not append-only)."""

from __future__ import annotations

from django.db import models

from glowderma.core import enums
from glowderma.core.models import timestamp_default


class AnalyticsEvent(models.Model):
    """What a visitor did. ``product_id`` is a plain number (no foreign key) so inserts stay cheap and a
    deleted product leaves its history; ``props`` is a flat object of at most 2 KB without personal data."""

    id = models.BigAutoField(primary_key=True)
    name = models.CharField("Nomi", max_length=40, choices=enums.AnalyticsEventName.choices)
    session_id = models.UUIDField("Sessiya")
    customer = models.ForeignKey(
        "accounts.Customer",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="Mijoz",
    )
    path = models.CharField("Yo‘l", max_length=300)
    product_id = models.BigIntegerField("Mahsulot", null=True, blank=True)
    props = models.JSONField("Parametrlar", default=dict, blank=True)
    occurred_at = models.DateTimeField("Sodir bo‘lgan vaqt")
    received_at = models.DateTimeField("Qabul qilingan vaqt", default=timestamp_default, editable=False)

    class Meta:
        verbose_name = "Tahlil hodisasi"
        verbose_name_plural = "Tahlil hodisalari"
        indexes = [
            models.Index(fields=["name", "occurred_at"], name="analytics_event_name_time"),
            models.Index(fields=["occurred_at"], name="analytics_event_time"),
        ]

    def __str__(self) -> str:
        return f"{self.name}@{self.occurred_at:%Y-%m-%d %H:%M}"
