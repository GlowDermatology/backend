"""Admin routes of ``catalog`` (mounted under ``api/v1/admin/`` by ``config.urls``).

Every route name is prefixed ``admin-`` and unique across modules; the auth matrix test walks them all.
``categories/order/``, ``brands/order/``, ``skin-types/order/``, ``concerns/order/`` and ``banners/order/``
are declared before the detail routes so the reserved segment is never read as a slug / id (the views also
refuse ``order`` as a slug). The Billz import and ``jobs/`` routes of contract §2.3 / §2.14 are declared
here too, because their views need the admin view base from ``accounts``, which ``integrations`` may not
import (layer contract).
"""

from django.urls import URLPattern, URLResolver, path

from .views import (
    BannerViewSet,
    BillzImportView,
    BrandViewSet,
    CategoryViewSet,
    ConcernViewSet,
    JobDetailView,
    ProductBulkView,
    ProductImageDetailView,
    ProductImageRenditionsView,
    ProductImagesOrderView,
    ProductImagesView,
    ProductStatsView,
    ProductViewSet,
    SkinTypeViewSet,
)

products = ProductViewSet.as_view({"get": "list", "post": "create"})
product = ProductViewSet.as_view({"get": "retrieve", "patch": "partial_update"})
categories = CategoryViewSet.as_view({"get": "list", "post": "create"})
categories_order = CategoryViewSet.as_view({"put": "reorder"})
category = CategoryViewSet.as_view({"get": "retrieve", "patch": "partial_update", "delete": "destroy"})
brands = BrandViewSet.as_view({"get": "list", "post": "create"})
brands_order = BrandViewSet.as_view({"put": "reorder"})
brand = BrandViewSet.as_view({"get": "retrieve", "patch": "partial_update", "delete": "destroy"})
skin_types = SkinTypeViewSet.as_view({"get": "list", "post": "create"})
skin_types_order = SkinTypeViewSet.as_view({"put": "reorder"})
skin_type = SkinTypeViewSet.as_view({"get": "retrieve", "patch": "partial_update", "delete": "destroy"})
concerns = ConcernViewSet.as_view({"get": "list", "post": "create"})
concerns_order = ConcernViewSet.as_view({"put": "reorder"})
concern = ConcernViewSet.as_view({"get": "retrieve", "patch": "partial_update", "delete": "destroy"})
banners = BannerViewSet.as_view({"get": "list", "post": "create"})
banners_order = BannerViewSet.as_view({"put": "reorder"})
banner = BannerViewSet.as_view({"get": "retrieve", "patch": "partial_update", "delete": "destroy"})

urlpatterns: list[URLPattern | URLResolver] = [
    path("products/", products, name="admin-products-list"),
    path("products/bulk/", ProductBulkView.as_view(), name="admin-products-bulk"),
    path("products/stats/", ProductStatsView.as_view(), name="admin-products-stats"),
    path("products/<int:pk>/", product, name="admin-products-detail"),
    path("products/<int:pk>/images/", ProductImagesView.as_view(), name="admin-product-images"),
    path(
        "products/<int:pk>/images/order/", ProductImagesOrderView.as_view(), name="admin-product-images-order"
    ),
    path(
        "products/<int:pk>/images/<int:image_id>/",
        ProductImageDetailView.as_view(),
        name="admin-product-image-detail",
    ),
    path(
        "products/<int:pk>/images/<int:image_id>/renditions/",
        ProductImageRenditionsView.as_view(),
        name="admin-product-image-renditions",
    ),
    path("categories/", categories, name="admin-categories-list"),
    path("categories/order/", categories_order, name="admin-categories-order"),
    path("categories/<slug:slug>/", category, name="admin-categories-detail"),
    path("brands/", brands, name="admin-brands-list"),
    path("brands/order/", brands_order, name="admin-brands-order"),
    path("brands/<slug:slug>/", brand, name="admin-brands-detail"),
    path("skin-types/", skin_types, name="admin-skin-types-list"),
    path("skin-types/order/", skin_types_order, name="admin-skin-types-order"),
    path("skin-types/<slug:slug>/", skin_type, name="admin-skin-types-detail"),
    path("concerns/", concerns, name="admin-concerns-list"),
    path("concerns/order/", concerns_order, name="admin-concerns-order"),
    path("concerns/<slug:slug>/", concern, name="admin-concerns-detail"),
    path("banners/", banners, name="admin-banners-list"),
    path("banners/order/", banners_order, name="admin-banners-order"),
    path("banners/<int:pk>/", banner, name="admin-banners-detail"),
    # Billz import and job polling (the views sit in catalog: see views.py "Billz import and jobs").
    path("integrations/billz/import/", BillzImportView.as_view(), name="admin-billz-import"),
    path("jobs/<int:pk>/", JobDetailView.as_view(), name="admin-jobs-detail"),
]
