"""Admin routes of ``reporting`` (mounted under ``api/v1/admin/`` by ``config.urls``).

Every route name is prefixed ``admin-`` and unique across modules; the auth matrix test walks them all.
"""

from django.urls import URLPattern, URLResolver, path

from .views import (
    ActivityView,
    AnalyticsSummaryView,
    AuditFacetsView,
    AuditLogViewSet,
    DashboardView,
    NavCountsView,
    SearchView,
)

urlpatterns: list[URLPattern | URLResolver] = [
    path("audit-log/", AuditLogViewSet.as_view({"get": "list"}), name="admin-audit-log"),
    path("audit-log/facets/", AuditFacetsView.as_view(), name="admin-audit-log-facets"),
    path("nav-counts/", NavCountsView.as_view(), name="admin-nav-counts"),
    path("activity/", ActivityView.as_view(), name="admin-activity"),
    path("search/", SearchView.as_view(), name="admin-search"),
    path("dashboard/", DashboardView.as_view(), name="admin-dashboard"),
    path("analytics/summary/", AnalyticsSummaryView.as_view(), name="admin-analytics-summary"),
]
