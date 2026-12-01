"""OpenAPI declarations for admin views of `reporting` for the shell: ``GET dashboard/`` and ``GET
nav-counts/`` (§2.10), ``GET audit-log/`` and ``GET audit-log/facets/`` (§2.13)."""

from __future__ import annotations

from drf_spectacular.utils import extend_schema

from glowderma.core.api.schema import ADMIN_ERRORS, EXPORT_PARAM
from glowderma.reporting.api.admin.serializers import (
    ActivityQuerySerializer,
    ActivitySerializer,
    AnalyticsSummarySerializer,
    AuditEntrySerializer,
    AuditFacetsSerializer,
    AuditLogQuerySerializer,
    DashboardQuerySerializer,
    DashboardSerializer,
    NavCountsSerializer,
    SearchQuerySerializer,
    SearchSerializer,
)

AUDIT_LOG_LIST = extend_schema(
    operation_id="admin_audit_log_list",
    parameters=[AuditLogQuerySerializer, EXPORT_PARAM],
    responses={200: AuditEntrySerializer(many=True), **ADMIN_ERRORS},
)

AUDIT_FACETS_GET = extend_schema(
    operation_id="admin_audit_log_facets",
    description=(
        "What the audit log shows the signed-in staff member: ordinary staff see business entries and "
        "their own sign-ins and exports, without IP addresses; managers add staff management and every "
        "staff sign-in, with IPs; superusers see everything. Entries outside the tier are simply absent "
        "from `audit-log/` and its export (a filter on them answers an empty list, never 403)."
    ),
    responses={200: AuditFacetsSerializer, **ADMIN_ERRORS},
)

NAV_COUNTS_GET = extend_schema(
    operation_id="admin_nav_counts", responses={200: NavCountsSerializer, **ADMIN_ERRORS}
)

ACTIVITY_GET = extend_schema(
    operation_id="admin_activity",
    description=(
        "A cheap poll for the panel: the nav counts plus the newest order and booking and how many of each "
        "were created after `since` (five index-backed queries; `Cache-Control: no-store`). Like "
        "`nav-counts/` it is for administrators; a specialist account gets 403."
    ),
    parameters=[ActivityQuerySerializer],
    responses={200: ActivitySerializer, **ADMIN_ERRORS},
)

SEARCH_GET = extend_schema(
    operation_id="admin_search",
    description=(
        "The panel's global search: at most five orders, customers, products and specialists. `q` is 2-64 "
        "characters (shorter or missing: four empty lists); `#123` or a number of at most 7 digits finds "
        "that order, 7+ digits (ignoring `+`, spaces, dashes) finds customers by phone, anything else is a "
        "name search (case, apostrophes and yo/ye folded). Phones come masked. Throttled per staff member "
        "(scope `admin_search`, 120/min)."
    ),
    parameters=[SearchQuerySerializer],
    responses={200: SearchSerializer, **ADMIN_ERRORS},
)

DASHBOARD_GET = extend_schema(
    operation_id="admin_dashboard",
    parameters=[DashboardQuerySerializer],
    responses={200: DashboardSerializer, **ADMIN_ERRORS},
)

ANALYTICS_SUMMARY_GET = extend_schema(
    operation_id="admin_analytics_summary",
    description=(
        "First-party visitor analytics over the dashboard's `range` (same `from`/`to` rules). Funnel steps "
        "count distinct sessions; `top_searches` counts `search` events by their folded `props.query`; "
        "`top_products` counts `product_view` events."
    ),
    parameters=[DashboardQuerySerializer],
    responses={200: AnalyticsSummarySerializer, **ADMIN_ERRORS},
)


__all__ = [
    "ACTIVITY_GET",
    "ANALYTICS_SUMMARY_GET",
    "SEARCH_GET",
    "AUDIT_FACETS_GET",
    "AUDIT_LOG_LIST",
    "DASHBOARD_GET",
    "NAV_COUNTS_GET",
]
