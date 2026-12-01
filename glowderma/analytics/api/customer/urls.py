"""Customer routes of `analytics`; mounted by ``config.urls`` at ``api/v1/``."""

from django.urls import URLPattern, URLResolver, path

from glowderma.analytics.api.customer.views import EventsView

urlpatterns: list[URLPattern | URLResolver] = [
    path("events/", EventsView.as_view()),
]
