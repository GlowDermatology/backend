"""Admin routes of ``customers`` (mounted under ``api/v1/admin/`` by ``config.urls``).

Every route name is prefixed ``admin-`` and unique across modules; the auth matrix test walks them all.
"""

from django.urls import URLPattern, URLResolver, path

from glowderma.customers.api.admin.views import (
    CashbackAdjustmentView,
    CustomerSessionDetailView,
    CustomerSessionsViewSet,
    CustomerViewSet,
    HeroSlideActionView,
    HeroSlideDetailView,
    HeroSlidePictureView,
    HeroSlidesOrderView,
    HeroSlidesView,
    HomeSectionDetailView,
    HomeSectionsView,
)

customers = CustomerViewSet.as_view({"get": "list"})
customer = CustomerViewSet.as_view({"get": "retrieve"})

urlpatterns: list[URLPattern | URLResolver] = [
    path("customers/", customers, name="admin-customers-list"),
    path("customers/<int:pk>/", customer, name="admin-customers-detail"),
    path(
        "customers/<int:pk>/cashback-adjustments/",
        CashbackAdjustmentView.as_view(),
        name="admin-customers-cashback-adjustments",
    ),
    path(
        "customers/<int:pk>/sessions/",
        CustomerSessionsViewSet.as_view({"get": "list"}),
        name="admin-customers-sessions",
    ),
    path(
        "customers/<int:pk>/sessions/<uuid:session_id>/",
        CustomerSessionDetailView.as_view(),
        name="admin-customers-session-detail",
    ),
    path("home-sections/", HomeSectionsView.as_view(), name="admin-home-sections"),
    path("home-sections/<str:key>/", HomeSectionDetailView.as_view(), name="admin-home-section-detail"),
    # ``order/`` is declared before the detail routes so the reserved segment is never read as an id.
    path("hero-slides/", HeroSlidesView.as_view(), name="admin-hero-slides"),
    path("hero-slides/order/", HeroSlidesOrderView.as_view(), name="admin-hero-slides-order"),
    path("hero-slides/<int:pk>/", HeroSlideDetailView.as_view(), name="admin-hero-slide-detail"),
    path("hero-slides/<int:pk>/picture/", HeroSlidePictureView.as_view(), name="admin-hero-slide-picture"),
    path("hero-slides/<int:pk>/<str:action>/", HeroSlideActionView.as_view(), name="admin-hero-slide-action"),
]
