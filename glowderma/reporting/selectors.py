"""Read-side helpers of `reporting` for the shell (contract §2.10 ``dashboard/`` and ``nav-counts/``, §2.13
``audit-log/``, ``activity/`` and ``search/``). ``reporting`` owns no tables: it composes the lower
modules' selectors (design 03 §6.4).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from typing import Any, TypedDict

from django.db.models import Count, Q, QuerySet

from glowderma.accounts.models import Customer
from glowderma.analytics import selectors as analytics_selectors
from glowderma.appointments import selectors as appointment_selectors
from glowderma.catalog import selectors as catalog_selectors
from glowderma.commerce import delivery_admin
from glowderma.commerce import selectors as commerce_selectors
from glowderma.core import audit_scopes, enums, timeutils
from glowderma.core.models import AuditEntry
from glowderma.core.timeutils import TASHKENT
from glowderma.delivery import selectors as delivery_selectors
from glowderma.integrations import selectors as integration_selectors
from glowderma.loyalty import selectors as loyalty_selectors
from glowderma.payments import selectors as payment_selectors


class AuditLogFilters(TypedDict, total=False):
    actor: int
    action: str
    object_type: str
    object_id: str
    request_id: str
    date_from: date
    date_to: date
    ordering: str


def audit_log(filters: AuditLogFilters, viewer: Any) -> QuerySet[AuditEntry]:
    """``GET audit-log/`` and its export: the entries ``viewer`` may read (``core.audit_scopes``: tiers by
    action, ordinary staff see staff sign-ins and exports only when they are their own), filtered by
    ``actor`` (staff id), ``action``, ``object_type``, ``object_id``, ``request_id`` (prefix of a stored
    request id), ``date_from`` / ``date_to`` (Tashkent days, inclusive); ordering ``-at`` (default) or ``at``.
    A filter on something the viewer may not read simply matches nothing."""
    qs = AuditEntry.objects.all()
    visible = audit_scopes.visible_q(viewer)
    if visible is not None:
        qs = qs.filter(visible)
    if "actor" in filters:
        qs = qs.filter(actor_type="staff", actor_id=filters["actor"])
    if "action" in filters:
        qs = qs.filter(action=filters["action"])
    if "object_type" in filters:
        qs = qs.filter(entity_type=filters["object_type"])
    if "object_id" in filters:
        qs = qs.filter(entity_id=filters["object_id"])
    if "request_id" in filters:
        # ``<> ''`` restates the partial index predicate (core.0014) so the planner may use it
        qs = qs.filter(~Q(request_id=""), request_id__startswith=filters["request_id"])
    if "date_from" in filters:
        qs = qs.filter(created_at__gte=timeutils.day_bounds(filters["date_from"])[0])
    if "date_to" in filters:
        qs = qs.filter(created_at__lt=timeutils.day_bounds(filters["date_to"])[1])
    if filters.get("ordering") == "at":
        return qs.order_by("created_at", "id")
    return qs.order_by("-created_at", "-id")


def latest_audits(actions: list[str]) -> dict[str, AuditEntry]:
    """The newest audit row of each of ``actions`` that has one, ``{action: AuditEntry}`` (one ``DISTINCT
    ON`` statement over the ``action`` index): the ops console reads the nightly report and the ledger
    reconciliation from their audit rows instead of running them."""
    rows = (
        AuditEntry.objects.filter(action__in=actions)
        .order_by("action", "-created_at", "-id")
        .distinct("action")
    )
    return {entry.action: entry for entry in rows}


def audit_actor(entry: AuditEntry) -> dict[str, Any] | None:
    """``Actor | null``: staff entries carry the id and the label stored at write time; system is ``null``."""
    if entry.actor_type != "staff" or entry.actor_id is None:
        return None
    return {"id": entry.actor_id, "display_name": entry.actor_label}


def audit_data(entry: AuditEntry, viewer: Any = None) -> Any:
    """The ``after`` image, else the ``before`` image (contract §7 item 18); ``null`` when neither exists.
    For a viewer who may not see network details its ``ip`` / ``user_agent`` / ``location`` keys are
    masked (``core.audit_scopes.mask_network``)."""
    data = entry.after if entry.after is not None else entry.before
    if viewer is not None and not audit_scopes.ip_visible(viewer):
        return audit_scopes.mask_network(data)
    return data


def audit_ip(entry: AuditEntry, viewer: Any) -> str | None:
    """The client IP of the entry, or ``None`` for a viewer who may not see it (ordinary staff)."""
    return entry.ip if audit_scopes.ip_visible(viewer) else None


def audit_facets(viewer: Any) -> dict[str, Any]:
    """``GET audit-log/facets/``: what the audit log offers ``viewer`` (``core.audit_scopes.facets``)."""
    return audit_scopes.facets(viewer)


def nav_counts() -> dict[str, int]:
    """``GET nav-counts/``: all-time ``processing`` orders, the pending-summary count and the open delivery
    issues (the panel's queue badge)."""
    return {
        "orders_processing": commerce_selectors.processing_count(),
        "appointments_pending": appointment_selectors.pending_summary()["count"],
        "delivery_issues_open": delivery_selectors.issue_counts()["open"],
    }


ACTIVITY_MAX_AGE = timedelta(hours=24)


def activity(since: datetime | None, now: datetime | None = None) -> dict[str, Any]:
    """``GET activity/``: the nav counts, the newest order and booking and how many of each were created
    strictly after ``since`` (an instant older than 24 hours is clamped to 24 hours ago, one in the future
    to now; no ``since`` -> 0). Five queries: the three nav counts and one per newest-row lookup (each carries
    its own ``new`` count)."""
    instant = now or timeutils.now()
    if since is not None:
        since = min(max(since, instant - ACTIVITY_MAX_AGE), instant)
    order_activity = commerce_selectors.order_activity(since)
    visit_activity = appointment_selectors.appointment_activity(since)
    order = order_activity.latest
    visit = visit_activity.latest
    return {
        **nav_counts(),
        "latest_order": None
        if order is None
        else {
            "id": order.pk,
            "created_at": order.created_at,
            "total": order.total,
            "customer_name": order.customer.name,
        },
        "latest_appointment": None
        if visit is None
        else {
            "id": visit.pk,
            "created_at": visit.created_at,
            "start": visit.start,
            "specialist_name": visit.professional.name,
            "customer_name": visit.customer.name,
        },
        "new_orders": order_activity.new_count,
        "new_appointments": visit_activity.new_count,
        "generated_at": instant,
    }


# --- dashboard (contract §2.10, design 03 §6.4) -------------------------------------------------------------

TOP_PRODUCTS = 5
HOUR_BUCKET_MAX_DAYS = 2  # custom ranges of ≤ 2 days are bucketed by hour
CUSTOM_MAX_DAYS = 366
WEEK_DAYS = 7
MONTH_DAYS = 30
DAY = enums.DashboardBucket.DAY


@dataclass(frozen=True, slots=True)
class DashboardWindow:
    """The resolved ``range``: inclusive Tashkent days ``[first, last]``, the bucket unit and the previous
    period of the same length just before ``first``."""

    range: str
    first: date
    last: date
    bucket: str

    @property
    def start(self) -> datetime:
        return timeutils.day_bounds(self.first)[0]

    @property
    def end(self) -> datetime:
        return timeutils.day_bounds(self.last)[1]

    @property
    def days(self) -> int:
        return (self.last - self.first).days + 1

    @property
    def previous(self) -> tuple[datetime, datetime]:
        first = self.first - timedelta(days=self.days)
        return timeutils.day_bounds(first)[0], self.start


def dashboard_window(
    range_: str, today: date, first: date | None = None, last: date | None = None
) -> DashboardWindow:
    """``today`` → 24 hour buckets of today; ``week`` → 7 days ending today; ``month`` → 30 days ending today
    (rolling); ``custom`` → ``[first, last]`` (validated by the caller), hour buckets iff ≤ 2 days."""
    if range_ == enums.DashboardRange.TODAY:
        return DashboardWindow(range_, today, today, enums.DashboardBucket.HOUR)
    if range_ == enums.DashboardRange.WEEK:
        return DashboardWindow(
            range_, today - timedelta(days=WEEK_DAYS - 1), today, enums.DashboardBucket.DAY
        )
    if range_ == enums.DashboardRange.MONTH:
        return DashboardWindow(
            range_, today - timedelta(days=MONTH_DAYS - 1), today, enums.DashboardBucket.DAY
        )
    if first is None or last is None:
        raise ValueError("A custom range needs from and to")
    days = (last - first).days + 1
    bucket = enums.DashboardBucket.HOUR if days <= HOUR_BUCKET_MAX_DAYS else enums.DashboardBucket.DAY
    return DashboardWindow(range_, first, last, bucket)


def bucket_starts(window: DashboardWindow) -> list[datetime]:
    """Every bucket start in the window (Tashkent has no DST, so hours are regular)."""
    step = timedelta(hours=1) if window.bucket == enums.DashboardBucket.HOUR else timedelta(days=1)
    starts: list[datetime] = []
    cursor = window.start
    while cursor < window.end:
        starts.append(cursor.astimezone(TASHKENT))
        cursor += step
    return starts


def customer_stats(start: datetime, end: datetime) -> dict[str, int]:
    """``new_customers`` (registered in the window, including since-deleted) and the all-time totals."""
    row = Customer.objects.aggregate(
        new=Count("id", filter=Q(registered_at__gte=start, registered_at__lt=end)),
        total=Count("id"),
        deleted=Count("id", filter=Q(status=enums.CustomerStatus.DELETED)),
    )
    return {
        "new_customers": int(row["new"] or 0),
        "total_customers": int(row["total"] or 0),
        "deleted_customers": int(row["deleted"] or 0),
    }


def customers_registered(start: datetime, end: datetime) -> int:
    """Customers registered in ``[start, end)`` (since-deleted ones included)."""
    return Customer.objects.filter(registered_at__gte=start, registered_at__lt=end).count()


def bts_polling_failing() -> bool:
    """``attention.bts_polling_failing`` (admin §2.10, customer contract §2.13.3): the last BTS polling run
    stopped on transport failures or tracked no parcel (``IntegrationState(bts).consecutive_failures >
    0``)."""
    state = integration_selectors.provider_state("bts")
    return state is not None and state.consecutive_failures > 0


def dashboard(window: DashboardWindow, now: datetime | None = None) -> dict[str, Any]:
    """``GET dashboard/``: buckets (``revenue`` = payments confirmed in the bucket net of their succeeded
    refunds; ``orders`` = orders created in the bucket), the previous period's orders, stats, attention."""
    instant = now or timeutils.now()
    previous_orders = commerce_selectors.count_created(*window.previous)
    orders = commerce_selectors.orders_in_buckets(window.start, window.end, window.bucket)
    revenue = payment_selectors.revenue_buckets(window.start, window.end, window.bucket)
    buckets = [
        {"start": start, "revenue": revenue.get(start, 0), "orders": orders.get(start, 0)}
        for start in bucket_starts(window)
    ]
    products = catalog_selectors.product_counts()
    pending = appointment_selectors.pending_summary(instant)
    previous_start, previous_end = window.previous
    current_visits, previous_visits = appointment_selectors.appointment_stats(
        [(window.start, window.end), (previous_start, previous_end)], instant
    )
    booked = appointment_selectors.booked_in_buckets(window.start, window.end, window.bucket)
    orders_count = sum(orders.get(start, 0) for start in bucket_starts(window))
    return {
        "range": window.range,
        "from": window.first,
        "to": window.last,
        "bucket": window.bucket,
        "buckets": buckets,
        "previous_period_orders": previous_orders,
        "stats": {
            "orders": orders_count,
            "revenue": sum(bucket["revenue"] for bucket in buckets),
            **customer_stats(window.start, window.end),
            "out_of_stock": products["out_of_stock"],
        },
        "attention": {
            "bts_failed": delivery_selectors.bts_failed_count(),
            "pending_appointments": pending["count"],
            "next_appointment_at": pending["next_at"],
            "new_from_billz": products["new_from_billz"],
            "refunds_needing_action": payment_selectors.refunds_needing_action(),
            "bts_polling_failing": bts_polling_failing(),
            "cashback_policy_missing": loyalty_selectors.cashback_policy_missing(instant),
            "yandex_failing": delivery_admin.yandex_failing(),
        },
        "previous": {
            "orders": previous_orders,
            "revenue": sum(payment_selectors.revenue_buckets(previous_start, previous_end, DAY).values()),
            "new_customers": customers_registered(previous_start, previous_end),
        },
        "appointments": asdict(current_visits),
        "previous_appointments": asdict(previous_visits),
        "appointment_buckets": [
            {"start": start, "count": booked.get(start, 0)} for start in bucket_starts(window)
        ],
        "top_products": [
            {"id": row.product_id, "name": row.name, "quantity": row.quantity, "revenue": row.revenue}
            for row in commerce_selectors.top_products(window.start, window.end, limit=TOP_PRODUCTS)
        ],
        "orders_by_status": commerce_selectors.status_breakdown(window.start, window.end),
        # order-state counters as the orders stand now (not windowed by ``range``)
        "fulfilment": delivery_admin.fulfilment_counts(instant),
        "generated_at": instant,
    }


# --- analytics summary (``GET analytics/summary/``) ------------------------------------------------------

SALES_FUNNEL = (
    enums.AnalyticsEventName.PRODUCT_VIEW,
    enums.AnalyticsEventName.ADD_TO_CART,
    enums.AnalyticsEventName.CHECKOUT_START,
    enums.AnalyticsEventName.PURCHASE,
)
BOOKING_FUNNEL = (enums.AnalyticsEventName.BOOKING_START, enums.AnalyticsEventName.BOOKING_CONFIRMED)


def analytics_summary(window: DashboardWindow) -> dict[str, Any]:
    """The funnels (distinct sessions per step), the visitor count, the top searches and the top products
    (names through ``catalog.selectors.product_names``) of the window: five queries and one more for names."""
    start, end = window.start, window.end
    steps = analytics_selectors.step_sessions(start, end, [*SALES_FUNNEL, *BOOKING_FUNNEL])
    top = analytics_selectors.top_viewed_products(start, end)
    names = catalog_selectors.product_names(row["product_id"] for row in top) if top else {}
    return {
        "range": window.range,
        "from": window.first,
        "to": window.last,
        "funnel": {str(step): steps[step] for step in SALES_FUNNEL},
        "booking_funnel": {str(step): steps[step] for step in BOOKING_FUNNEL},
        "sessions": analytics_selectors.session_count(start, end),
        "top_searches": analytics_selectors.top_searches(start, end),
        "top_products": [
            {"product_id": row["product_id"], "name": names[row["product_id"]], "views": row["views"]}
            for row in top
            if row["product_id"] in names
        ],
    }
