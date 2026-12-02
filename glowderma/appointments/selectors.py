"""Read-side helpers of `appointments` (design 03 §2.1 "Contract fields served")."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from django.conf import settings
from django.db.models import Count, IntegerField, Max, Min, Q, QuerySet, Subquery, Sum, Value
from django.db.models.functions import Coalesce, TruncDate, TruncDay, TruncHour

from glowderma.appointments.models import OPEN_STATUSES, Appointment
from glowderma.core import enums, timeutils
from glowderma.professionals.models import Location, Professional, Service
from glowderma.professionals.selectors import (
    DAY_END_LABEL,
    DaySchedule,
    active_locations,
    assigned_locations,
    booking_catalogue,
    day_schedules,
    format_clock,
    schedules_for_days,
    schedules_for_many,
)


def appointment_queryset() -> QuerySet[Appointment]:
    return Appointment.objects.select_related("customer", "service", "professional", "location")


def get_appointment(pk: int) -> Appointment | None:
    return appointment_queryset().filter(pk=pk).first()


def day_appointments(day: date) -> QuerySet[Appointment]:
    """Rows whose Tashkent day of ``start`` is ``day``, all statuses, ``ORDER BY start, id``."""
    start, end = timeutils.day_bounds(day)
    return appointment_queryset().filter(start__gte=start, start__lt=end).order_by("start", "id")


@dataclass(frozen=True, slots=True)
class DayView:
    date: date
    specialists: list[DaySchedule]
    appointments: list[Appointment]


def day_view(day: date) -> DayView:
    """``GET appointments/?date=``: the schedules (01 §5.8) of the active specialists and of every inactive
    one that still has an appointment that day (a specialist deactivated with ``force`` keeps a column for
    the appointments it left behind), and the day's appointments."""
    appointments = list(day_appointments(day))
    with_rows = {appointment.professional_id for appointment in appointments}
    professionals = Professional.objects.filter(Q(is_active=True) | Q(pk__in=with_rows))
    return DayView(date=day, specialists=day_schedules(day, professionals), appointments=appointments)


def specialist_day_view(professional: Professional, day: date) -> DayView:
    """``GET specialist/appointments/?date=``: the :func:`day_view` of one specialist — their schedule
    (listed even while the profile is a draft) and their own appointments of the day."""
    return DayView(
        date=day,
        specialists=day_schedules(day, Professional.objects.filter(pk=professional.pk)),
        appointments=list(day_appointments(day).filter(professional=professional)),
    )


# --- GET appointments/range/ (admin contract §2.9, feat/admin-ux: the week and month boards) -------------

RANGE_MAX_DAYS_COUNTS = 42  # six calendar weeks: a month grid
RANGE_MAX_DAYS_FULL = 7  # one week of columns with every appointment


@dataclass(frozen=True, slots=True)
class RangeDay:
    date: date
    counts: dict[str, int]
    total: int
    working: bool
    hours: tuple[str, str] | None  # earliest start and latest end of the listed specialists working that day


@dataclass(frozen=True, slots=True)
class RangeSchedule:
    specialist_id: int
    date: date
    schedule: DaySchedule


@dataclass(frozen=True, slots=True)
class RangeView:
    first: date
    last: date
    specialists: list[Professional]
    days: list[RangeDay]
    schedules: list[RangeSchedule] | None  # ``detail=full`` only
    appointments: list[Appointment] | None  # ``detail=full`` only


def range_view(
    first: date,
    last: date,
    *,
    specialist_id: int | None = None,
    full: bool = False,
    always_list: bool = False,
) -> RangeView:
    """The days ``first`` … ``last`` (Tashkent, inclusive; the caller bounds the span): per day the status
    counts of the appointments starting that day, whether any listed specialist works and the union of their
    hours; with ``full`` also every specialist's day schedule and the appointments themselves.

    Specialists are listed by the rule of :func:`day_view` over the whole range (active ones, plus inactive
    ones with an appointment in it), narrowed to ``specialist_id`` when given; counts and appointments follow
    the same narrowing. ``always_list`` (with ``specialist_id``: the specialist's own board) lists that
    profile whether or not it is published or has appointments in the range. Five queries (counts,
    specialists, the three schedule tables), six with ``full``, whatever the span or the number of
    specialists.
    """
    start, _ = timeutils.day_bounds(first)
    _, end = timeutils.day_bounds(last)
    in_range = Appointment.objects.filter(start__gte=start, start__lt=end)
    if specialist_id is not None:
        in_range = in_range.filter(professional_id=specialist_id)
    grouped = (
        in_range.order_by()
        .annotate(day=TruncDate("start", tzinfo=timeutils.TASHKENT))
        .values_list("day", "status", "professional_id")
        .annotate(n=Count("id"))
    )
    counts: dict[date, dict[str, int]] = {}
    with_rows: set[int] = set()
    for day, status, professional_id, n in grouped:
        per_day = counts.setdefault(day, dict.fromkeys(enums.AppointmentStatus.values, 0))
        per_day[str(status)] += int(n)
        with_rows.add(int(professional_id))
    listed = Professional.objects.filter(Q(is_active=True) | Q(pk__in=with_rows))
    if specialist_id is not None:
        listed = (Professional.objects if always_list else listed).filter(pk=specialist_id)
    specialists = list(listed.order_by("position", "name", "id"))
    days = [first + timedelta(days=offset) for offset in range((last - first).days + 1)]
    schedules = schedules_for_many(specialists, days)
    result_days = []
    for day in days:
        hours: list[tuple[str, str]] = []
        for professional in specialists:
            working_hours = schedules[(professional.pk, day)].working_hours
            if working_hours is not None:
                hours.append(working_hours)
        day_counts = counts.get(day, dict.fromkeys(enums.AppointmentStatus.values, 0))
        result_days.append(
            RangeDay(
                date=day,
                counts=day_counts,
                total=sum(day_counts.values()),
                working=bool(hours),
                # "HH:MM" labels compare as text; "23:59" (a block to midnight) sorts last
                hours=(min(h[0] for h in hours), max(h[1] for h in hours)) if hours else None,
            )
        )
    if not full:
        return RangeView(first, last, specialists, result_days, None, None)
    return RangeView(
        first,
        last,
        specialists,
        result_days,
        [
            RangeSchedule(professional.pk, day, schedules[(professional.pk, day)])
            for professional in specialists
            for day in days
        ],
        list(
            in_range.select_related("customer", "service", "professional", "location").order_by("start", "id")
        ),
    )


def pending_summary(now: datetime | None = None, *, professional_id: int | None = None) -> dict[str, Any]:
    """``{"count", "next_at"}`` of the ``requested`` appointments that still await an answer (contract §2.9):
    those starting today (Tashkent) or later — today's requests whose time has already passed included, so
    the header never says "all reviewed" while one of them is unanswered; requests of earlier days are not
    counted. ``next_at`` is the earliest of them (it may lie earlier today). ``professional_id`` narrows it
    to one specialist's appointments (their own workspace)."""
    instant = timeutils.now() if now is None else now
    today_start, _ = timeutils.day_bounds(timeutils.local_date(instant))
    rows = Appointment.objects.filter(status=enums.AppointmentStatus.REQUESTED, start__gte=today_start)
    if professional_id is not None:
        rows = rows.filter(professional_id=professional_id)
    summary = rows.aggregate(count=Count("id"), next_at=Min("start"))
    return {"count": int(summary["count"] or 0), "next_at": summary["next_at"]}


def upcoming_counts_by_professional(professional_ids: Collection[int], instant: datetime) -> dict[int, int]:
    """``{professional_id: n}`` of the open (requested|confirmed) appointments starting at or after
    ``instant`` — the counter ``professionals.bookings`` asks before deactivating a specialist (one query)."""
    rows = (
        Appointment.objects.filter(
            professional_id__in=list(professional_ids), status__in=OPEN_STATUSES, start__gte=instant
        )
        .values("professional_id")
        .annotate(n=Count("id"))
        .order_by()
    )
    return {int(row["professional_id"]): int(row["n"]) for row in rows}


def location_has_upcoming(location_id: int, instant: datetime) -> bool:
    return Appointment.objects.filter(
        location_id=location_id, status__in=OPEN_STATUSES, start__gte=instant
    ).exists()


def schedule_conflicts(professional: Professional, now: datetime | None = None) -> list[Appointment]:
    """``GET specialists/{id}/conflicts/``: the specialist's open appointments starting now or later that its
    current schedule no longer covers — a day without hours (day off, no weekly row), a range outside that
    day's hours (an override wins), or an overlap with a blocked period or the recurring break. Schedule
    changes never move or cancel appointments; this is how staff find the ones to reschedule. Four queries
    whatever the number of days."""
    instant = timeutils.now() if now is None else now
    rows = list(
        appointment_queryset()
        .filter(professional=professional, status__in=OPEN_STATUSES, start__gte=instant)
        .order_by("start", "id")
    )
    if not rows:
        return []
    schedules = schedules_for_days(professional, {timeutils.local_date(row.start) for row in rows})
    return [row for row in rows if _conflicts(row, schedules[timeutils.local_date(row.start)])]


def _conflicts(row: Appointment, schedule: DaySchedule) -> bool:
    """Whether ``schedule`` (the day of ``row.start``) no longer covers the appointment."""
    if schedule.working_hours is None or schedule.location is None or schedule.location.pk != row.location_id:
        return True
    day = timeutils.local_date(row.start)
    hours_start, hours_end = (clock(day, label) for label in schedule.working_hours)
    blocks = [(clock(day, block.start), clock(day, block.end)) for block in schedule.blocks]
    return row.start < hours_start or row.end > hours_end or _overlaps(row.start, row.end, blocks)


def upcoming_conflicts(now: datetime, *, days: int) -> list[Appointment]:
    """:func:`schedule_conflicts` of every specialist at once, for the open appointments starting in
    ``[now, now + days)`` (the ops console): four queries whatever the number of specialists and days."""
    rows = list(
        appointment_queryset()
        .filter(status__in=OPEN_STATUSES, start__gte=now, start__lt=now + timedelta(days=days))
        .order_by("start", "id")
    )
    if not rows:
        return []
    professionals = {row.professional_id: row.professional for row in rows}
    schedules = schedules_for_many(
        list(professionals.values()), {timeutils.local_date(row.start) for row in rows}
    )
    return [
        row
        for row in rows
        if _conflicts(row, schedules[(row.professional_id, timeutils.local_date(row.start))])
    ]


def day_status_counts(day: date) -> dict[str, int]:
    """``{status: appointments}`` of the appointments of the Tashkent ``day`` (zeros included; one query)."""
    start, end = timeutils.day_bounds(day)
    rows = (
        Appointment.objects.filter(start__gte=start, start__lt=end)
        .order_by()
        .values("status")
        .annotate(n=Count("id"))
        .values_list("status", "n")
    )
    counts = dict.fromkeys(enums.AppointmentStatus.values, 0)
    counts.update({str(status): int(n) for status, n in rows})
    return counts


def upcoming_count(customer_id: int, now: datetime | None = None) -> int:
    """Customer card ``upcoming_appointments``: open (requested|confirmed) rows with ``start ≥ now``."""
    instant = timeutils.now() if now is None else now
    return Appointment.objects.filter(
        customer_id=customer_id, status__in=OPEN_STATUSES, start__gte=instant
    ).count()


@dataclass(frozen=True, slots=True)
class AppointmentActivity:
    """``admin/activity/``: the newest booking (customer and specialist loaded) and how many were created
    after the ``since`` instant (0 without one)."""

    latest: Appointment | None
    new_count: int


def appointment_activity(since: datetime | None) -> AppointmentActivity:
    """The newest booking (by ``created_at``) and the count created strictly after ``since`` in **one** query
    (a scalar subquery over ``appointment_created_idx``, evaluated for the single returned row)."""
    rows = Appointment.objects.select_related("customer", "professional").order_by("-created_at", "-id")
    if since is not None:
        newer = (
            Appointment.objects.filter(created_at__gt=since)
            .order_by()
            .annotate(group=Value(1))
            .values("group")
            .annotate(n=Count("id"))
            .values("n")
        )
        rows = rows.annotate(new_count=Coalesce(Subquery(newer, output_field=IntegerField()), Value(0)))
    latest = rows.first()
    return AppointmentActivity(latest, int(getattr(latest, "new_count", 0) or 0))


@dataclass(frozen=True, slots=True)
class AppointmentStats:
    """Appointment figures of a window (``reporting`` dashboard): see :func:`appointment_stats`."""

    booked: int
    completed: int
    cancelled: int
    no_show: int
    revenue: int


BOOKED_STATUSES = (
    enums.AppointmentStatus.REQUESTED,
    enums.AppointmentStatus.CONFIRMED,
    enums.AppointmentStatus.ATTENDED,
)
LOST_STATUSES = (enums.AppointmentStatus.CANCELLED, enums.AppointmentStatus.REJECTED)


def appointment_stats(
    windows: Sequence[tuple[datetime, datetime]], now: datetime | None = None
) -> list[AppointmentStats]:
    """:class:`AppointmentStats` of each ``[start, end)`` window of ``windows`` (appointments whose ``start``
    lies in it), all computed in **one** query. ``booked`` = requested, confirmed or attended (every
    appointment that was not cancelled or rejected); ``completed`` = attended; ``cancelled`` = cancelled or
    rejected; ``no_show`` = confirmed, never marked attended, and already over (``end <= now``);
    ``revenue`` = Σ ``price`` of the attended ones (so'm, the price snapshotted at booking)."""
    instant = timeutils.now() if now is None else now
    if not windows:
        return []
    aggregates: dict[str, Any] = {}
    for index, (start, end) in enumerate(windows):
        inside = Q(start__gte=start, start__lt=end)
        aggregates[f"booked_{index}"] = Count("id", filter=inside & Q(status__in=BOOKED_STATUSES))
        aggregates[f"completed_{index}"] = Count(
            "id", filter=inside & Q(status=enums.AppointmentStatus.ATTENDED)
        )
        aggregates[f"cancelled_{index}"] = Count("id", filter=inside & Q(status__in=LOST_STATUSES))
        aggregates[f"no_show_{index}"] = Count(
            "id", filter=inside & Q(status=enums.AppointmentStatus.CONFIRMED, end__lte=instant)
        )
        aggregates[f"revenue_{index}"] = Sum(
            "price", filter=inside & Q(status=enums.AppointmentStatus.ATTENDED)
        )
    low = min(start for start, _ in windows)
    high = max(end for _, end in windows)
    row = Appointment.objects.filter(start__gte=low, start__lt=high).order_by().aggregate(**aggregates)
    return [
        AppointmentStats(
            booked=int(row[f"booked_{index}"] or 0),
            completed=int(row[f"completed_{index}"] or 0),
            cancelled=int(row[f"cancelled_{index}"] or 0),
            no_show=int(row[f"no_show_{index}"] or 0),
            revenue=int(row[f"revenue_{index}"] or 0),
        )
        for index in range(len(windows))
    ]


def booked_in_buckets(start: datetime, end: datetime, unit: str) -> dict[datetime, int]:
    """``{bucket start (Tashkent, aware): booked appointments}`` whose ``start`` lies in ``[start, end)``
    (the ``booked`` rule of :func:`appointment_stats`); ``unit`` ``hour`` / ``day``. One query."""
    trunc = TruncHour if unit == enums.DashboardBucket.HOUR else TruncDay
    rows = (
        Appointment.objects.filter(start__gte=start, start__lt=end, status__in=BOOKED_STATUSES)
        .annotate(bucket=trunc("start", tzinfo=timeutils.TASHKENT))
        .order_by()
        .values("bucket")
        .annotate(n=Count("id"))
        .values_list("bucket", "n")
    )
    return {bucket.astimezone(timeutils.TASHKENT): int(n) for bucket, n in rows}


def customer_history(customer_id: int) -> QuerySet[Appointment]:
    """``GET customers/{id}/appointments/``: every appointment of the customer, any status, newest ``start``
    first (ties by id), with the specialist, service and clinic loaded."""
    return (
        Appointment.objects.filter(customer_id=customer_id)
        .select_related("service", "professional", "location")
        .order_by("-start", "-id")
    )


# --- M2 (plan §1 P0): the appointment part of the dormant-account rule (customer contract §2.2.3) ---


def last_activity_at(customer_id: int) -> datetime | None:
    """The customer's newest appointment activity, else ``None``.

    The newest of every appointment's ``created_at`` (booked in the app **or by staff**, any status) and the
    ``start`` of ``requested`` / ``confirmed`` / ``attended`` appointments (a future open appointment counts
    with its future start, so an account with one is never dormant). ``customers.selectors.last_activity_at``
    (P1) combines it with sign-ins, purchases and orders.
    """
    rows = Appointment.objects.filter(customer_id=customer_id)
    created = rows.aggregate(newest=Max("created_at"))["newest"]
    started = rows.filter(
        status__in=(
            enums.AppointmentStatus.REQUESTED,
            enums.AppointmentStatus.CONFIRMED,
            enums.AppointmentStatus.ATTENDED,
        )
    ).aggregate(newest=Max("start"))["newest"]
    candidates = [value for value in (created, started) if value is not None]
    return max(candidates) if candidates else None


# --- M2 customer API (customer contract §2.11, plan §4 P3) ---


def clock(day: date, label: str) -> datetime:
    """A ``"HH:MM"`` Tashkent wall-clock label of ``day`` as an aware instant (``23:59`` = the day's end:
    a block running to or past midnight is clipped to that label by ``day_schedules``)."""
    if label == DAY_END_LABEL:
        return timeutils.day_bounds(day)[1]
    hour, minute = (int(part) for part in label.split(":"))
    return datetime.combine(day, time(hour, minute), tzinfo=timeutils.TASHKENT)


def customer_today(now: datetime | None = None) -> date:
    return timeutils.local_date(timeutils.now() if now is None else now)


def booking_horizon_end(now: datetime | None = None) -> date:
    """The last bookable Tashkent day: today + ``BOOKING_HORIZON_DAYS``."""
    return customer_today(now) + timedelta(days=int(settings.BOOKING_HORIZON_DAYS))


def lead_time() -> timedelta:
    return timedelta(minutes=int(settings.BOOKING_MIN_LEAD_MINUTES))


@dataclass(frozen=True, slots=True)
class DayFrame:
    """The bookable frame of one specialist on one day: hours (``None`` = not working) and the busy ranges
    (blocked periods incl. the recurring break, and the open appointments of the specialist)."""

    hours: tuple[datetime, datetime] | None
    hours_labels: tuple[str, str] | None
    location_id: int | None
    busy: list[tuple[datetime, datetime]]
    blocks: list[tuple[datetime, datetime]]


def frame_of(schedule: DaySchedule, day: date, appointments: Iterable[tuple[datetime, datetime]]) -> DayFrame:
    """The :class:`DayFrame` of one schedule on ``day``: its hours and clinic, busy with its blocks (the
    recurring break included) and ``appointments`` (the specialist's open ones touching the day)."""
    if schedule.working_hours is None or schedule.location is None:
        return DayFrame(hours=None, hours_labels=None, location_id=None, busy=[], blocks=[])
    hours = (clock(day, schedule.working_hours[0]), clock(day, schedule.working_hours[1]))
    blocks = [(clock(day, block.start), clock(day, block.end)) for block in schedule.blocks]
    return DayFrame(
        hours=hours,
        hours_labels=schedule.working_hours,
        location_id=schedule.location.pk,
        busy=[*blocks, *appointments],
        blocks=blocks,
    )


def day_frame(professional_id: int, day: date, *, exclude_pk: int | None = None) -> DayFrame:
    [schedule] = day_schedules(day, Professional.objects.filter(pk=professional_id))
    if schedule.working_hours is None or schedule.location is None:
        return frame_of(schedule, day, [])
    day_start, day_end = timeutils.day_bounds(day)
    appointments = Appointment.objects.filter(
        professional_id=professional_id, status__in=OPEN_STATUSES, start__lt=day_end, end__gt=day_start
    )
    if exclude_pk is not None:
        appointments = appointments.exclude(pk=exclude_pk)
    return frame_of(schedule, day, appointments.values_list("start", "end"))


def _overlaps(start: datetime, end: datetime, ranges: list[tuple[datetime, datetime]]) -> bool:
    return any(other_start < end and other_end > start for other_start, other_end in ranges)


def frame_slots(frame: DayFrame, *, step_min: int, duration_min: int, earliest: datetime) -> list[datetime]:
    """The C§2.11 grid of one frame: candidates ``t = hours.start + k·step`` with ``t + duration ≤
    hours.end``, dropping ``t < earliest`` (now + the lead time) and any overlap of ``[t, t + duration)``
    with the frame's busy ranges. The single rule behind :func:`free_slots` and
    :func:`specialists_availability`."""
    if frame.hours is None:
        return []
    step = timedelta(minutes=step_min)
    duration = timedelta(minutes=duration_min)
    slots: list[datetime] = []
    candidate, hours_end = frame.hours
    while candidate + duration <= hours_end:
        if candidate >= earliest and not _overlaps(candidate, candidate + duration, frame.busy):
            slots.append(candidate)
        candidate += step
    return slots


@dataclass(frozen=True, slots=True)
class FreeSlots:
    """``GET specialists/{id}/slots/`` (C§2.11): the service's duration and price, the grid step, the day's
    hours and the free start times."""

    day: date
    professional_id: int
    service_id: int
    location_id: int | None
    duration_min: int
    price: int
    slot_step_min: int
    working_hours: tuple[str, str] | None
    slots: list[datetime]


def free_slots(
    professional: Professional,
    service: Service,
    day: date,
    now: datetime | None = None,
    *,
    location_id: int | None = None,
) -> FreeSlots:
    """The C§2.11 algorithm (:func:`frame_slots`) for one service at one clinic: blocked periods, the
    recurring break and the ``requested``/``confirmed`` appointments of the specialist (pending requests hold
    the slot) are busy; a day spent at another clinic has no slot."""
    instant = timeutils.now() if now is None else now
    frame = day_frame(professional.pk, day)
    selected_location = professional.location_id if location_id is None else location_id
    matching_location = frame.location_id == selected_location
    slots = (
        frame_slots(
            frame,
            step_min=professional.slot_step_min,
            duration_min=service.duration_min,
            earliest=instant + lead_time(),
        )
        if matching_location
        else []
    )
    return FreeSlots(
        day=day,
        professional_id=professional.pk,
        service_id=service.pk,
        location_id=selected_location,
        duration_min=service.duration_min,
        price=service.price,
        slot_step_min=professional.slot_step_min,
        working_hours=frame.hours_labels if matching_location else None,
        slots=slots,
    )


def on_grid(professional: Professional, frame: DayFrame, start: datetime) -> bool:
    """``(start − hours.start) mod slot_step_min = 0`` with zero seconds (a day off has no grid)."""
    if frame.hours is None or start.second or start.microsecond:
        return False
    offset = start - frame.hours[0]
    return offset % timedelta(minutes=professional.slot_step_min) == timedelta(0)


def overlaps_busy(frame: DayFrame, start: datetime, end: datetime) -> bool:
    return _overlaps(start, end, frame.busy)


def customer_open_overlap(
    customer_id: int, start: datetime, end: datetime, *, exclude_pk: int | None = None
) -> bool:
    rows = Appointment.objects.filter(
        customer_id=customer_id, status__in=OPEN_STATUSES, start__lt=end, end__gt=start
    )
    if exclude_pk is not None:
        rows = rows.exclude(pk=exclude_pk)
    return rows.exists()


def customer_open_future_count(customer_id: int, now: datetime | None = None) -> int:
    """Open (``requested``/``confirmed``) appointments of the customer whose start is still ahead (the
    ``BOOKING_MAX_OPEN_PER_CUSTOMER`` count)."""
    return upcoming_count(customer_id, now)


def _horizon_filter(qs: QuerySet[Appointment], horizon: datetime | None) -> QuerySet[Appointment]:
    return qs if horizon is None else qs.filter(created_at__gte=horizon)


def customer_appointment_queryset() -> QuerySet[Appointment]:
    return Appointment.objects.select_related("service", "professional", "location")


def customer_appointments(
    customer_id: int, scope: str, *, horizon: datetime | None, now: datetime | None = None
) -> QuerySet[Appointment]:
    """``GET me/appointments/?scope=``: ``upcoming`` = open with ``start ≥ now``, ascending by start;
    ``past`` = the rest, newest start first; both limited to the history horizon (rows created before
    ``Customer.history_from`` belong to a previous holder of the number, C§2.2.3)."""
    instant = timeutils.now() if now is None else now
    upcoming = Q(status__in=OPEN_STATUSES, start__gte=instant)
    qs = _horizon_filter(customer_appointment_queryset().filter(customer_id=customer_id), horizon)
    if scope == enums.AppointmentScope.UPCOMING:
        return qs.filter(upcoming).order_by("start", "id")
    return qs.exclude(upcoming).order_by("-start", "-id")


def customer_appointment(customer_id: int, pk: int, *, horizon: datetime | None) -> Appointment | None:
    """One own appointment inside the horizon, else ``None`` (the view answers 404)."""
    qs = customer_appointment_queryset().filter(customer_id=customer_id, pk=pk)
    return _horizon_filter(qs, horizon).first()


def can_cancel(appointment: Appointment, now: datetime | None = None) -> bool:
    """Open ∧ ``start − now ≥ BOOKING_CANCEL_MIN_LEAD_MINUTES`` (C§2.11)."""
    instant = timeutils.now() if now is None else now
    lead = timedelta(minutes=int(settings.BOOKING_CANCEL_MIN_LEAD_MINUTES))
    return appointment.status in OPEN_STATUSES and appointment.start - instant >= lead


def can_reschedule(appointment: Appointment, now: datetime | None = None) -> bool:
    """``POST appointments/{id}/reschedule/``: the cancel rule (open ∧ ``start − now ≥
    BOOKING_CANCEL_MIN_LEAD_MINUTES``), so a customer moves only what they may still cancel."""
    return can_cancel(appointment, now)


# --- the booking calendar (``GET specialists/{id}/calendar/``) ---

CALENDAR_MAX_DAYS = 31


@dataclass(frozen=True, slots=True)
class CalendarDay:
    day: date
    status: str  # enums.CalendarDayStatus
    free_count: int
    first_slot: str | None  # "HH:MM" Tashkent


@dataclass(frozen=True, slots=True)
class SpecialistCalendar:
    professional_id: int
    location_id: int
    service_id: int
    duration_min: int
    days: list[CalendarDay]
    next_free: datetime | None  # the first free slot of the whole booking horizon


def _blocked_all_day(frame: DayFrame) -> bool:
    """Whether the blocks (blocked periods and the recurring break) cover every minute of the day's hours."""
    if frame.hours is None:
        return False
    cursor, hours_end = frame.hours
    for start, end in sorted(frame.blocks):
        if start > cursor:
            return False
        cursor = max(cursor, end)
    return cursor >= hours_end


def specialist_calendar(
    professional: Professional,
    service: Service,
    location_id: int,
    date_from: date,
    date_to: date,
    now: datetime | None = None,
) -> SpecialistCalendar:
    """Day statuses of ``date_from … date_to`` (already clamped to today … the horizon) and the first free
    slot of the whole horizon, by the rule of :func:`free_slots` (:func:`frame_slots`) for every day.

    Five queries whatever the length of the range: the specialist's overrides, weekly rows and blocks over the
    whole horizon (:func:`schedules_for_days`, 3) and one read of the specialist's open appointments touching
    it. ``off`` = the specialist does not work that day (no hours, a closed clinic, blocks covering all
    the hours, another clinic that day), ``full`` = working but no free slot (lead-time cut-offs included)."""
    instant = timeutils.now() if now is None else now
    today = customer_today(instant)
    horizon = [
        today + timedelta(days=offset) for offset in range((booking_horizon_end(instant) - today).days + 1)
    ]
    schedules = schedules_for_days(professional, horizon)
    span_start, _ = timeutils.day_bounds(horizon[0])
    _, span_end = timeutils.day_bounds(horizon[-1])
    busy = list(
        Appointment.objects.filter(
            professional_id=professional.pk, status__in=OPEN_STATUSES, start__lt=span_end, end__gt=span_start
        ).values_list("start", "end")
    )
    earliest = instant + lead_time()
    cache: dict[date, tuple[DayFrame, list[datetime]]] = {}

    def day_slots(day: date) -> tuple[DayFrame, list[datetime]]:
        if day not in cache:
            day_start, day_end = timeutils.day_bounds(day)
            frame = frame_of(schedules[day], day, [(s, e) for s, e in busy if s < day_end and e > day_start])
            slots = (
                frame_slots(
                    frame,
                    step_min=professional.slot_step_min,
                    duration_min=service.duration_min,
                    earliest=earliest,
                )
                if frame.location_id == location_id
                else []
            )
            cache[day] = (frame, slots)
        return cache[day]

    days: list[CalendarDay] = []
    current = date_from
    while current <= date_to:
        frame, slots = day_slots(current)
        if frame.location_id != location_id:
            status = enums.CalendarDayStatus.OFF
        elif slots:
            status = enums.CalendarDayStatus.AVAILABLE
        elif _blocked_all_day(frame):
            status = enums.CalendarDayStatus.OFF
        else:
            status = enums.CalendarDayStatus.FULL
        days.append(
            CalendarDay(
                day=current,
                status=status,
                free_count=len(slots),
                first_slot=format_clock(slots[0].astimezone(timeutils.TASHKENT).time()) if slots else None,
            )
        )
        current += timedelta(days=1)
    next_free = next((slots[0] for _, slots in map(day_slots, horizon) if slots), None)
    return SpecialistCalendar(
        professional_id=professional.pk,
        location_id=location_id,
        service_id=service.pk,
        duration_min=service.duration_min,
        days=days,
        next_free=next_free,
    )


# --- the public booking catalogue (C§2.11: specialists and services) ---


def bookable_services(professional: Professional) -> list[Service]:
    """The specialist's active services prefetched by ``booking_catalogue``."""
    return list(getattr(professional, "bookable_services", []))


def specialists() -> list[Professional]:
    """Active professionals by position, name, with their bookable services and location."""
    return list(booking_catalogue())


def specialist(pk: int) -> Professional | None:
    return booking_catalogue().filter(pk=pk).first()


def specialist_by_slug(slug: str) -> Professional | None:
    """B-W1: the website addresses a specialist by slug (never only digits, so ``specialists/{id}/`` and
    ``specialists/{slug}/`` cannot collide)."""
    return booking_catalogue().filter(slug=slug).first()


def offered_service(professional_id: int, service_id: int) -> Service | None:
    """The active service ``service_id`` of the active professional ``professional_id``, else ``None``."""
    return (
        Service.objects.select_related("professional")
        .filter(
            pk=service_id,
            professional_id=professional_id,
            professional__is_active=True,
            is_active=True,
        )
        .first()
    )


@dataclass(frozen=True, slots=True)
class ServiceOffer:
    service: Service
    price_from: int
    price_to: int
    specialist_ids: list[int]


def service_offers() -> list[ServiceOffer]:
    """Every active service of an active specialist with an active clinic: one offer per specialist's
    service (``price_from == price_to``, one specialist id), by specialist (position, name) then the
    service's position and name."""
    rows = (
        Service.objects.filter(is_active=True, professional__is_active=True)
        .filter(
            Q(professional__location__is_active=True) | Q(professional__additional_locations__is_active=True)
        )
        .distinct()
        .order_by(
            "professional__position", "professional__name", "professional_id", "position", "name_uz", "id"
        )
    )
    return [
        ServiceOffer(service, service.price, service.price, [service.professional_id]) for service in rows
    ]


# --- the storefront landing page: next free slots and the clinics (public, O) ---

AVAILABILITY_MAX_DAYS = 14
AVAILABILITY_DEFAULT_DAYS = 7


def shortest_service(professional: Professional) -> Service | None:
    """The specialist's quickest bookable service (ties by position, then id), else ``None``."""
    services = bookable_services(professional)
    if not services:
        return None
    return min(services, key=lambda service: (service.duration_min, service.position, service.pk))


@dataclass(frozen=True, slots=True)
class NextSlot:
    start: datetime
    location_id: int
    service_id: int


@dataclass(frozen=True, slots=True)
class SpecialistAvailability:
    specialist_id: int
    next_slot: NextSlot | None
    slots_today: int


def specialists_availability(days: int, now: datetime | None = None) -> list[SpecialistAvailability]:
    """Every listed specialist's first free slot over ``days`` Tashkent days from today (never past the
    booking horizon) and the number of free slots today, both for the specialist's shortest active service at
    the clinic the day's schedule names (one of the specialist's active clinics), by :func:`frame_slots`.

    Seven queries whatever the number of specialists and days: the catalogue (3), the schedules
    (:func:`schedules_for_many`, 3) and one read of the open appointments touching the span."""
    instant = timeutils.now() if now is None else now
    today = customer_today(instant)
    last = min(today + timedelta(days=max(1, days) - 1), booking_horizon_end(instant))
    wanted = [today + timedelta(days=offset) for offset in range((last - today).days + 1)]
    rows = specialists()
    schedules = schedules_for_many(rows, wanted)
    span_start, _ = timeutils.day_bounds(wanted[0])
    _, span_end = timeutils.day_bounds(wanted[-1])
    busy: dict[int, list[tuple[datetime, datetime]]] = defaultdict(list)
    if rows:
        for professional_id, start, end in Appointment.objects.filter(
            professional_id__in=[row.pk for row in rows],
            status__in=OPEN_STATUSES,
            start__lt=span_end,
            end__gt=span_start,
        ).values_list("professional_id", "start", "end"):
            busy[professional_id].append((start, end))
    earliest = instant + lead_time()
    result: list[SpecialistAvailability] = []
    for professional in rows:
        service = shortest_service(professional)
        clinics = {location.pk for location in assigned_locations(professional, active_only=True)}
        next_slot: NextSlot | None = None
        slots_today = 0
        for day in wanted:
            if service is None:
                break
            day_start, day_end = timeutils.day_bounds(day)
            appointments = [(s, e) for s, e in busy[professional.pk] if s < day_end and e > day_start]
            frame = frame_of(schedules[(professional.pk, day)], day, appointments)
            if frame.location_id is None or frame.location_id not in clinics:
                continue
            slots = frame_slots(
                frame,
                step_min=professional.slot_step_min,
                duration_min=service.duration_min,
                earliest=earliest,
            )
            if day == today:
                slots_today = len(slots)
            if slots:
                next_slot = NextSlot(start=slots[0], location_id=frame.location_id, service_id=service.pk)
                break
        result.append(
            SpecialistAvailability(
                specialist_id=professional.pk, next_slot=next_slot, slots_today=slots_today
            )
        )
    return result


@dataclass(frozen=True, slots=True)
class ClinicToday:
    location: Location
    specialist_count: int
    today_hours: tuple[str, str] | None  # earliest start, latest end of the clinic's specialists today
    open_now: bool


def clinics_today(now: datetime | None = None) -> list[ClinicToday]:
    """The active clinics in display order with their listed specialists (primary or additional clinic) and
    today's opening: the union of today's working hours of the listed specialists whose schedule names the
    clinic (earliest start, latest end; ``None`` = nobody works there today). Seven queries."""
    instant = timeutils.now() if now is None else now
    today = customer_today(instant)
    locations = list(active_locations())
    rows = specialists()
    schedules = schedules_for_many(rows, [today])
    counts: dict[int, int] = defaultdict(int)
    hours: dict[int, tuple[str, str]] = {}
    for professional in rows:
        for location in assigned_locations(professional, active_only=True):
            counts[location.pk] += 1
        schedule = schedules[(professional.pk, today)]
        if schedule.working_hours is None or schedule.location is None:
            continue
        start, end = schedule.working_hours
        known = hours.get(schedule.location.pk)
        hours[schedule.location.pk] = (
            (start, end) if known is None else (min(known[0], start), max(known[1], end))
        )
    result: list[ClinicToday] = []
    for location in locations:
        today_hours = hours.get(location.pk)
        open_now = today_hours is not None and (
            clock(today, today_hours[0]) <= instant < clock(today, today_hours[1])
        )
        result.append(
            ClinicToday(
                location=location,
                specialist_count=counts[location.pk],
                today_hours=today_hours,
                open_now=open_now,
            )
        )
    return result
