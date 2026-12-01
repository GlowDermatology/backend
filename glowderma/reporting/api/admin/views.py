"""Admin views of `reporting` for the shell: ``GET dashboard/`` and ``GET nav-counts/`` (§2.10), ``GET
audit-log/`` and ``GET audit-log/facets/`` (§2.13), ``GET analytics/summary/`` (first-party analytics)."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any, cast

from django.db.models import QuerySet
from rest_framework import mixins
from rest_framework.request import Request
from rest_framework.response import Response

from glowderma.accounts.api.base import AdminAPIView, AdminGenericViewSet
from glowderma.accounts.api.throttles import StaffRateThrottle
from glowderma.core import labels, timeutils
from glowderma.core.exports import ExportMixin, format_export_datetime
from glowderma.core.models import AuditEntry
from glowderma.core.uzsource import N_
from glowderma.reporting import global_search, selectors
from glowderma.reporting.api.admin.schemas import (
    ACTIVITY_GET,
    ANALYTICS_SUMMARY_GET,
    AUDIT_FACETS_GET,
    AUDIT_LOG_LIST,
    DASHBOARD_GET,
    NAV_COUNTS_GET,
    SEARCH_GET,
)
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


class AuditLogViewSet(ExportMixin, mixins.ListModelMixin, AdminGenericViewSet):
    serializer_class = AuditEntrySerializer
    page_size_options = (20, 50, 100)
    default_page_size = 20
    export_name = N_("harakatlar-jurnali")
    export_filter_keys = frozenset(AuditLogQuerySerializer().fields)
    export_resource = "audit-log"
    export_headers = labels.AUDIT_LOG_EXPORT_HEADERS

    def get_queryset(self) -> QuerySet[AuditEntry]:
        query = AuditLogQuerySerializer(data=self.request.query_params.dict())
        query.is_valid(raise_exception=True)
        return selectors.audit_log(
            cast(selectors.AuditLogFilters, dict(query.validated_data)), self.request.user
        )

    def get_export_rows(self, items: Iterable[AuditEntry]) -> Iterable[Sequence[Any]]:
        viewer = self.request.user
        for entry in items:
            actor = selectors.audit_actor(entry)
            yield (
                entry.pk,
                format_export_datetime(entry.created_at),
                actor["display_name"] if actor is not None else "",
                entry.action,
                entry.entity_type,
                entry.entity_id,
                selectors.audit_ip(entry, viewer) or "",
                entry.request_id,
            )

    @AUDIT_LOG_LIST
    def list(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().list(request, *args, **kwargs)


class AuditFacetsView(AdminAPIView):
    @AUDIT_FACETS_GET
    def get(self, request: Request) -> Response:
        return Response(AuditFacetsSerializer(selectors.audit_facets(request.user)).data)


class NavCountsView(AdminAPIView):
    @NAV_COUNTS_GET
    def get(self, request: Request) -> Response:
        return Response(NavCountsSerializer(selectors.nav_counts()).data)


class ActivityView(AdminAPIView):
    @ACTIVITY_GET
    def get(self, request: Request) -> Response:
        query = ActivityQuerySerializer(data=request.query_params.dict())
        query.is_valid(raise_exception=True)
        response = Response(ActivitySerializer(selectors.activity(query.validated_data.get("since"))).data)
        response["Cache-Control"] = "no-store"
        return response


class AdminSearchThrottle(StaffRateThrottle):
    """``search/`` per staff member (every keystroke of a debounced search box may call it)."""

    scope = "admin_search"


class SearchView(AdminAPIView):
    throttle_classes = [StaffRateThrottle, AdminSearchThrottle]

    @SEARCH_GET
    def get(self, request: Request) -> Response:
        query = SearchQuerySerializer(data=request.query_params.dict())
        query.is_valid(raise_exception=True)
        response = Response(SearchSerializer(global_search.search(query.validated_data.get("q", ""))).data)
        response["Cache-Control"] = "no-store"
        return response


class DashboardView(AdminAPIView):
    @DASHBOARD_GET
    def get(self, request: Request) -> Response:
        query = DashboardQuerySerializer(data=request.query_params.dict())
        query.is_valid(raise_exception=True)
        params = query.validated_data
        now = timeutils.now()
        window = selectors.dashboard_window(
            params["range"], timeutils.local_date(now), params.get("from"), params.get("to")
        )
        return Response(DashboardSerializer(selectors.dashboard(window, now)).data)


class AnalyticsSummaryView(AdminAPIView):
    """First-party analytics over the dashboard's ranges (``today``, ``week``, ``month``, ``custom``)."""

    @ANALYTICS_SUMMARY_GET
    def get(self, request: Request) -> Response:
        query = DashboardQuerySerializer(data=request.query_params.dict())
        query.is_valid(raise_exception=True)
        params = query.validated_data
        window = selectors.dashboard_window(
            params["range"], timeutils.local_date(timeutils.now()), params.get("from"), params.get("to")
        )
        return Response(AnalyticsSummarySerializer(selectors.analytics_summary(window)).data)
