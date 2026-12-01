"""Admin views of `catalog` (contract §2.3 Products and Billz, §2.4 Categories, §2.5 Banners), one subject per
module: ``products`` (with the stats), ``product_images``, ``categories``, ``attributes`` (brands, skin
types, concerns), ``banners`` and ``billz_jobs`` (the Billz import and its jobs); ``forms`` holds the
multipart form helpers and ``common`` the per-action parsers and the plain query dict. Their OpenAPI
declarations live in ``glowderma.catalog.api.admin.schemas``.
"""

from glowderma.catalog.api.admin.views.attributes import (
    BrandViewSet,
    ConcernViewSet,
    SkinTypeViewSet,
)
from glowderma.catalog.api.admin.views.banners import (
    BannerViewSet,
)
from glowderma.catalog.api.admin.views.billz_jobs import (
    BillzImportView,
    JobDetailView,
)
from glowderma.catalog.api.admin.views.categories import (
    CategoryViewSet,
)
from glowderma.catalog.api.admin.views.product_images import (
    ProductImageDetailView,
    ProductImageRenditionsView,
    ProductImagesOrderView,
    ProductImagesView,
)
from glowderma.catalog.api.admin.views.products import (
    ProductBulkView,
    ProductStatsView,
    ProductViewSet,
)

__all__ = [
    "BannerViewSet",
    "BillzImportView",
    "BrandViewSet",
    "ConcernViewSet",
    "CategoryViewSet",
    "JobDetailView",
    "ProductImageDetailView",
    "ProductImageRenditionsView",
    "ProductImagesOrderView",
    "ProductImagesView",
    "ProductBulkView",
    "ProductStatsView",
    "ProductViewSet",
    "SkinTypeViewSet",
]
