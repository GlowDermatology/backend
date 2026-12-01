"""First-party analytics: the storefront and the mobile app report what visitors do (`POST events/`); the
admin summary (`reporting`) reads the counts. The module depends on `core` and `accounts` only."""

from django.apps import AppConfig


class AnalyticsConfig(AppConfig):
    name = "glowderma.analytics"
    verbose_name = "Tahlil"
