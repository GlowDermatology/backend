"""The booking calendar (``GET specialists/{id}/calendar/``) and the customer reschedule
(``POST appointments/{id}/reschedule/``, ``can_reschedule``)."""

import uuid
from datetime import date, time, timedelta
from typing import Any

import pytest
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from glowderma.accounts.models import Customer
from glowderma.appointments import services
from glowderma.appointments.models import Appointment, AppointmentEvent
from glowderma.appointments.tests.factories import AppointmentFactory
from glowderma.appointments.tests.test_customer_api import (
    ANCHOR,
    MONDAY,
    TUESDAY,
    at,
    body_for,
    book,
    clock,  # noqa: F401 - the pinned-clock fixture of the customer API tests
    field_errors,
    setup_link,
    slots,
    starts,
)
from glowderma.core.models import AuditEntry, OutboxMessage
from glowderma.professionals.models import Service
from glowderma.professionals.tests.factories import (
    BlockedPeriodFactory,
    LocationFactory,
    ServiceFactory,
    WorkingHoursFactory,
    WorkingHoursOverrideFactory,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("clock")]


def calendar(client: APIClient, link: Service, **params: Any) -> Any:
    query = {"service_id": link.pk, "location_id": link.professional.location_id, **params}
    return client.get(f"/api/v1/specialists/{link.professional_id}/calendar/", query)


def by_day(response: Any) -> dict[str, dict[str, Any]]:
    assert response.status_code == 200, response.content
    return {row["date"]: row for row in response.json()["days"]}


# --- calendar ---------------------------------------------------------------------------------------------


def test_calendar_statuses(public_client: APIClient) -> None:
    link = setup_link()  # Mondays 09:00-18:00, break 13:00-14:00, 30-minute service, step 30
    professional = link.professional
    WorkingHoursFactory.create(professional=professional, weekday=1)  # Tuesdays 09:00-18:00, no break
    WorkingHoursFactory.create(professional=professional, weekday=2)  # Wednesdays
    WorkingHoursFactory.create(professional=professional, weekday=3)  # Thursdays
    WorkingHoursOverrideFactory.create(
        professional=professional, date=date(2026, 11, 3), start=None, end=None
    )
    BlockedPeriodFactory.create(  # Wednesday: blocked from 00:00 to the next midnight
        professional=professional, start=at(date(2026, 11, 4), 0), end=at(date(2026, 11, 5), 0)
    )
    for hour in range(9, 18):  # Thursday: booked out
        for minute in (0, 30):
            AppointmentFactory.create(
                professional=professional, service=link, start=at(date(2026, 11, 5), hour, minute)
            )
    body = calendar(public_client, link, **{"from": "2026-11-02", "to": "2026-11-09"}).json()
    assert {k: v for k, v in body.items() if k not in ("days", "next_free")} == {
        "specialist_id": professional.pk,
        "location_id": professional.location_id,
        "service_id": link.pk,
        "duration_min": 30,
    }
    days = {row["date"]: row for row in body["days"]}
    assert len(days) == 8
    # Monday 08:00 + 60 min lead → 09:00; the 13:00-14:00 break removes two of the 18 starts
    assert days["2026-11-02"] == {
        "date": "2026-11-02",
        "status": "available",
        "free_count": 16,
        "first_slot": "09:00",
    }
    assert days["2026-11-03"] == {"date": "2026-11-03", "status": "off", "free_count": 0, "first_slot": None}
    assert days["2026-11-04"]["status"] == "off"  # the block covers the whole working day
    assert days["2026-11-05"] == {"date": "2026-11-05", "status": "full", "free_count": 0, "first_slot": None}
    assert days["2026-11-06"]["status"] == "off"  # Friday: no hours
    assert days["2026-11-09"]["status"] == "available"
    assert body["next_free"] == {"date": "2026-11-02", "start_at": "2026-11-02T09:00:00+05:00"}


def test_calendar_today_after_the_lead_time_cutoff_is_full(
    monkeypatch: pytest.MonkeyPatch, public_client: APIClient
) -> None:
    link = setup_link()
    monkeypatch.setattr("glowderma.core.timeutils.now", lambda: at(MONDAY, 17, 30))  # 18:30 > the last start
    body = calendar(public_client, link, **{"from": "2026-11-02", "to": "2026-11-09"}).json()
    days = {row["date"]: row for row in body["days"]}
    assert days["2026-11-02"] == {"date": "2026-11-02", "status": "full", "free_count": 0, "first_slot": None}
    assert days["2026-11-09"]["status"] == "available"
    # the next free slot is beyond the range asked for
    short = calendar(public_client, link, **{"from": "2026-11-02", "to": "2026-11-04"}).json()
    assert [row["status"] for row in short["days"]] == ["full", "off", "off"]
    assert short["next_free"] == {"date": "2026-11-09", "start_at": "2026-11-09T09:00:00+05:00"}


def test_calendar_next_free_is_null_without_any_free_slot(public_client: APIClient) -> None:
    link = setup_link()
    link.professional.working_hours.all().delete()
    body = calendar(public_client, link).json()
    assert body["next_free"] is None
    assert {row["status"] for row in body["days"]} == {"off"}


def test_calendar_range_defaults_validation_and_clamping(public_client: APIClient) -> None:
    link = setup_link()
    default = calendar(public_client, link).json()
    assert [default["days"][0]["date"], default["days"][-1]["date"]] == ["2026-11-02", "2026-12-02"]
    assert len(default["days"]) == 31
    # clamped to today … the booking horizon (today + 30)
    low = by_day(calendar(public_client, link, **{"from": "2026-10-30", "to": "2026-11-05"}))
    assert min(low) == "2026-11-02" and max(low) == "2026-11-05"
    high = by_day(calendar(public_client, link, **{"from": "2026-11-25", "to": "2026-12-10"}))
    assert min(high) == "2026-11-25" and max(high) == "2026-12-02"
    outside = calendar(public_client, link, **{"from": "2026-12-20", "to": "2026-12-25"})
    assert outside.status_code == 200 and outside.json()["days"] == []
    assert len(by_day(calendar(public_client, link, **{"from": "2026-11-02", "to": "2026-12-02"}))) == 31
    reversed_range = field_errors(calendar(public_client, link, **{"from": "2026-11-09", "to": "2026-11-02"}))
    assert reversed_range == [("to", "invalid", "Boshlanish sanasi tugash sanasidan keyin bo‘lmasin.")]
    too_long = field_errors(calendar(public_client, link, **{"from": "2026-11-02", "to": "2026-12-03"}))
    assert too_long == [("to", "invalid", "Oraliq 31 kundan oshmasin.")]
    too_long_past = calendar(public_client, link, **{"from": "2026-01-01", "to": "2026-11-02"})
    assert field_errors(too_long_past)[0][:2] == ("to", "invalid")
    bad = field_errors(calendar(public_client, link, **{"from": "02.11.2026"}))
    assert bad[0][:2] == ("from", "invalid")


def test_calendar_refusals_are_the_slots_ones(public_client: APIClient) -> None:
    link = setup_link()
    url = f"/api/v1/specialists/{link.professional_id}/calendar/"
    assert {(f, c) for f, c, _m in field_errors(public_client.get(url))} == {
        ("service_id", "required"),
        ("location_id", "required"),
    }
    other = ServiceFactory.create()  # another specialist's service
    assert field_errors(calendar(public_client, link, service_id=other.pk)) == [
        ("service_id", "does_not_exist", "Mutaxassis bu xizmatni ko‘rsatmaydi.")
    ]
    stranger = LocationFactory.create()  # a clinic the specialist is not assigned to
    assert field_errors(calendar(public_client, link, location_id=stranger.pk))[0][:2] == (
        "location_id",
        "does_not_exist",
    )
    link.professional.is_active = False
    link.professional.save()
    assert calendar(public_client, link).status_code == 404
    assert public_client.get("/api/v1/specialists/999999/calendar/").status_code == 404


def test_calendar_is_cached_publicly_for_a_minute(public_client: APIClient) -> None:
    link = setup_link()
    response = calendar(public_client, link)
    assert response.status_code == 200
    assert "max-age=60" in response["Cache-Control"] and "public" in response["Cache-Control"]


def test_calendar_other_clinic_day_is_off(public_client: APIClient) -> None:
    link = setup_link()
    second = LocationFactory.create()
    link.professional.additional_locations.add(second)
    WorkingHoursOverrideFactory.create(
        professional=link.professional, date=date(2026, 11, 9), start=time(10), end=time(12), location=second
    )
    here = by_day(calendar(public_client, link, **{"from": "2026-11-09", "to": "2026-11-09"}))
    there = by_day(
        calendar(public_client, link, location_id=second.pk, **{"from": "2026-11-09", "to": "2026-11-09"})
    )
    assert here["2026-11-09"]["status"] == "off"
    assert there["2026-11-09"] == {
        "date": "2026-11-09",
        "status": "available",
        "free_count": 4,
        "first_slot": "10:00",
    }


def test_calendar_matches_the_slots_of_every_day(public_client: APIClient) -> None:
    link = setup_link(step=15)
    professional = link.professional
    for weekday in (1, 2, 4):
        WorkingHoursFactory.create(
            professional=professional, weekday=weekday, start=time(8, 30), end=time(17, 0)
        )
    WorkingHoursOverrideFactory.create(
        professional=professional, date=date(2026, 11, 9), start=time(10), end=time(12)
    )
    WorkingHoursOverrideFactory.create(
        professional=professional, date=date(2026, 11, 10), start=None, end=None
    )
    BlockedPeriodFactory.create(
        professional=professional, start=at(date(2026, 11, 4), 11), end=at(date(2026, 11, 4), 15)
    )
    BlockedPeriodFactory.create(  # across midnight
        professional=professional, start=at(date(2026, 11, 12), 20), end=at(date(2026, 11, 13), 10)
    )
    for start in (at(MONDAY, 10), at(TUESDAY, 9, 45), at(date(2026, 11, 9), 10, 30)):
        AppointmentFactory.create(professional=professional, service=link, start=start)
    AppointmentFactory.create(
        professional=professional,
        service=link,
        start=at(date(2026, 11, 6), 9),
        status="rejected",
        rejected_at=ANCHOR,
    )
    rows = by_day(calendar(public_client, link, **{"from": "2026-11-02", "to": "2026-12-02"}))
    assert len(rows) == 31
    for day, row in rows.items():
        times = starts(slots(public_client, link, date.fromisoformat(day)))
        assert row["free_count"] == len(times), day
        assert row["first_slot"] == (times[0] if times else None), day
        assert (row["status"] == "available") == bool(times), day
    assert {row["status"] for row in rows.values()} >= {"available", "off"}


def test_calendar_queries_do_not_grow_with_the_range(public_client: APIClient) -> None:
    link = setup_link()
    for weekday in range(1, 7):
        WorkingHoursFactory.create(professional=link.professional, weekday=weekday)
    for offset in range(10):
        AppointmentFactory.create(
            professional=link.professional, service=link, start=at(MONDAY + timedelta(days=offset), 10)
        )
    counts = []
    for last in ("2026-11-02", "2026-11-09", "2026-12-02"):
        with CaptureQueriesContext(connection) as captured:
            response = calendar(public_client, link, **{"from": "2026-11-02", "to": last})
        assert response.status_code == 200
        counts.append(len(captured))
    assert counts[0] == counts[1] == counts[2], counts


# --- can_reschedule ---------------------------------------------------------------------------------------


def listing(client: APIClient, scope: str = "upcoming") -> list[dict[str, Any]]:
    response = client.get("/api/v1/me/appointments/", {"scope": scope})
    assert response.status_code == 200, response.content
    return list(response.json()["results"])


def test_can_reschedule_follows_the_cancel_rule(
    customer: Customer,
    customer_client: APIClient,
) -> None:
    open_one = AppointmentFactory.create(customer=customer, start=at(MONDAY, 12))
    confirmed = AppointmentFactory.create(
        customer=customer, start=at(TUESDAY, 12), status="confirmed", confirmed_at=ANCHOR
    )
    soon = AppointmentFactory.create(customer=customer, start=at(MONDAY, 8, 30))
    rows = {row["id"]: row for row in listing(customer_client)}
    assert [rows[pk]["can_reschedule"] for pk in (open_one.pk, confirmed.pk, soon.pk)] == [True, True, True]
    assert all(row["can_reschedule"] == row["can_cancel"] for row in rows.values())
    with override_settings(BOOKING_CANCEL_MIN_LEAD_MINUTES=120):
        rows = {row["id"]: row for row in listing(customer_client)}
    assert (rows[soon.pk]["can_reschedule"], rows[open_one.pk]["can_reschedule"]) == (False, True)
    cancelled = AppointmentFactory.create(
        customer=customer,
        start=at(TUESDAY, 15),
        status="cancelled",
        cancelled_at=ANCHOR,
        cancelled_by="customer",
    )
    past = {row["id"]: row for row in listing(customer_client, "past")}
    assert past[cancelled.pk]["can_reschedule"] is False
    detail = customer_client.get(f"/api/v1/me/appointments/{open_one.pk}/").json()
    assert detail["can_reschedule"] is True


# --- reschedule -------------------------------------------------------------------------------------------


def move(client: APIClient, pk: int, body: dict[str, Any], key: str | None = None) -> Any:
    return client.post(
        f"/api/v1/appointments/{pk}/reschedule/",
        body,
        format="json",
        HTTP_IDEMPOTENCY_KEY=key or str(uuid.uuid4()),
    )


def test_reschedule_happy_path(
    customer: Customer,
    customer_client: APIClient,
    public_client: APIClient,
) -> None:
    link = setup_link()
    booked = book(customer_client, body_for(link, at(MONDAY, 10))).json()
    response = move(customer_client, booked["id"], {"start": at(MONDAY, 11).isoformat()})
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["id"] == booked["id"] and body["status"] == "requested"
    assert body["start"] == "2026-11-02T11:00:00+05:00" and body["end"] == "2026-11-02T11:30:00+05:00"
    assert (body["specialist"]["id"], body["service"]["id"], body["can_reschedule"]) == (
        link.professional_id,
        link.pk,
        True,
    )
    assert set(body) == set(customer_client.get("/api/v1/me/appointments/").json()["results"][0])
    appointment = Appointment.objects.get(pk=booked["id"])
    assert appointment.reschedule_count == 1 and appointment.start == at(MONDAY, 11)
    times = starts(slots(public_client, link, MONDAY))
    assert "10:00" in times and "11:00" not in times  # the old slot is free, the new one held
    event = AppointmentEvent.objects.get(appointment=appointment, type="rescheduled")
    assert (event.source, event.actor_id) == ("customer", None)
    assert event.data["by"] == "customer"
    assert (event.data["from_start"], event.data["to_start"]) == (
        "2026-11-02T10:00:00+05:00",
        "2026-11-02T11:00:00+05:00",
    )
    assert (event.data["from_professional_id"], event.data["to_professional_id"]) == (
        link.professional_id,
        link.professional_id,
    )
    message = OutboxMessage.objects.get(topic="push.appointment")
    assert message.payload["action"] == "rescheduled" and message.payload["reschedule_no"] == 1
    assert message.payload["event_id"] == event.pk and message.payload["customer_id"] == customer.pk
    entry = AuditEntry.objects.get(action="appointment.rescheduled")
    assert entry.actor_type == "customer" and (entry.after or {})["reschedule_no"] == 1


def test_reschedule_a_confirmed_appointment_keeps_its_status(
    customer: Customer,
    customer_client: APIClient,
) -> None:
    link = setup_link()
    row = AppointmentFactory.create(
        customer=customer,
        professional=link.professional,
        service=link,
        start=at(MONDAY, 10),
        status="confirmed",
        confirmed_at=ANCHOR,
    )
    response = move(customer_client, row.pk, {"start": at(TUESDAY + timedelta(days=6), 9).isoformat()})
    assert response.status_code == 200, response.content
    assert response.json()["status"] == "confirmed"


def test_reschedule_into_its_own_old_slot_range(
    customer: Customer,
    customer_client: APIClient,
) -> None:
    link = setup_link(step=15)
    booked = book(customer_client, body_for(link, at(MONDAY, 10))).json()
    response = move(customer_client, booked["id"], {"start": at(MONDAY, 10, 15).isoformat()})
    assert response.status_code == 200, response.content  # overlaps only its own old slot
    again = move(customer_client, booked["id"], {"start": at(MONDAY, 10, 15).isoformat()})
    assert field_errors(again)[0][:2] == ("start", "invalid")  # the very same slot is no move
    assert Appointment.objects.get(pk=booked["id"]).reschedule_count == 1


def test_reschedule_of_another_customers_appointment_is_404(
    customer_client: APIClient,
) -> None:
    foreign = AppointmentFactory.create(start=at(TUESDAY, 11))
    assert move(customer_client, foreign.pk, {"start": at(TUESDAY, 12).isoformat()}).status_code == 404
    assert move(customer_client, 999_999, {"start": at(TUESDAY, 12).isoformat()}).status_code == 404
    foreign.refresh_from_db()
    assert foreign.start == at(TUESDAY, 11) and foreign.reschedule_count == 0


def test_reschedule_refusals_are_409_reschedule_not_allowed(
    customer: Customer,
    customer_client: APIClient,
) -> None:
    link = setup_link()
    target = {"start": at(MONDAY, 15).isoformat()}
    cases = {
        "rejected": AppointmentFactory.create(
            customer=customer,
            professional=link.professional,
            service=link,
            start=at(MONDAY, 10),
            status="rejected",
            rejected_at=ANCHOR,
        ),
        "cancelled": AppointmentFactory.create(
            customer=customer,
            professional=link.professional,
            service=link,
            start=at(MONDAY, 11),
            status="cancelled",
            cancelled_at=ANCHOR,
            cancelled_by="customer",
        ),
        "attended": AppointmentFactory.create(
            customer=customer,
            professional=link.professional,
            service=link,
            start=at(MONDAY, 12),
            status="attended",
            confirmed_at=ANCHOR,
            attended_at=ANCHOR,
        ),
        "started": AppointmentFactory.create(
            customer=customer, professional=link.professional, service=link, start=at(MONDAY, 7, 30)
        ),
    }
    for label, row in cases.items():
        response = move(customer_client, row.pk, target)
        assert response.status_code == 409, label
        assert (response.json()["code"], response.json()["message"]) == (
            "reschedule_not_allowed",
            "Bu qabulning vaqtini o‘zgartirib bo‘lmaydi.",
        )
        assert Appointment.objects.get(pk=row.pk).reschedule_count == 0
    soon = AppointmentFactory.create(
        customer=customer, professional=link.professional, service=link, start=at(MONDAY, 9, 30)
    )
    with override_settings(BOOKING_CANCEL_MIN_LEAD_MINUTES=120):
        assert move(customer_client, soon.pk, target).status_code == 409
    ru = customer_client.post(
        f"/api/v1/appointments/{cases['rejected'].pk}/reschedule/",
        target,
        format="json",
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
        HTTP_ACCEPT_LANGUAGE="ru",
    )
    assert ru.json()["message"] == "Время этой записи изменить нельзя."
    assert not OutboxMessage.objects.filter(topic="push.appointment").exists()


def test_reschedule_checks_the_start_like_booking(
    customer: Customer,
    customer_client: APIClient,
) -> None:
    link = setup_link()
    mine = AppointmentFactory.create(
        customer=customer, professional=link.professional, service=link, start=at(MONDAY, 10)
    )
    AppointmentFactory.create(professional=link.professional, service=link, start=at(MONDAY, 15))  # taken
    AppointmentFactory.create(  # my other open appointment, with another specialist
        customer=customer, start=at(MONDAY, 16)
    )
    BlockedPeriodFactory.create(professional=link.professional, start=at(MONDAY, 17), end=at(MONDAY, 17, 30))

    def refused(start: str) -> tuple[str, str]:
        return field_errors(move(customer_client, mine.pk, {"start": start}))[0][:2]

    assert refused(at(MONDAY, 15).isoformat()) == ("start", "slot_unavailable")
    assert refused(at(MONDAY, 17).isoformat()) == ("start", "slot_unavailable")  # blocked
    assert refused(at(MONDAY, 13).isoformat()) == ("start", "slot_unavailable")  # the break
    assert refused(at(MONDAY, 16, 15).isoformat()) == ("start", "invalid")  # off the 30-minute grid
    assert refused(at(MONDAY, 18).isoformat()) == ("start", "outside_working_hours")
    assert refused(at(MONDAY, 8).isoformat()) == ("start", "in_past")
    assert refused(at(MONDAY, 8, 30).isoformat()) == ("start", "in_past")  # inside the 60-minute lead
    assert refused(at(TUESDAY, 10).isoformat()) == ("start", "outside_working_hours")  # no hours
    assert refused(at(MONDAY + timedelta(days=45), 10).isoformat()) == ("start", "out_of_range")
    assert refused("2026-11-02T11:00:00") == ("start", "invalid")  # naive
    assert field_errors(move(customer_client, mine.pk, {}))[0][:2] == ("start", "required")
    assert Appointment.objects.get(pk=mine.pk).start == at(MONDAY, 10)
    assert not AppointmentEvent.objects.filter(type="rescheduled").exists()
    # the other appointment of the customer is a refusal of its own
    other = Appointment.objects.filter(customer=customer).exclude(pk=mine.pk).get()
    assert other.start == at(MONDAY, 16)


def test_reschedule_cannot_overlap_the_customers_other_open_appointment(
    customer: Customer,
    customer_client: APIClient,
) -> None:
    link = setup_link()
    other_link = setup_link()
    mine = AppointmentFactory.create(
        customer=customer, professional=link.professional, service=link, start=at(MONDAY, 10)
    )
    AppointmentFactory.create(
        customer=customer, professional=other_link.professional, service=other_link, start=at(MONDAY, 11)
    )
    errors = field_errors(move(customer_client, mine.pk, {"start": at(MONDAY, 11).isoformat()}))
    assert errors == [("start", "slot_unavailable", "Sizda bu vaqtda boshqa qabul bor.")]


def test_reschedule_lost_race_is_slot_taken(
    customer: Customer,
    customer_client: APIClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    link = setup_link()
    mine = AppointmentFactory.create(
        customer=customer, professional=link.professional, service=link, start=at(MONDAY, 10)
    )

    def someone_else_wins() -> None:
        AppointmentFactory.create(professional=link.professional, service=link, start=at(MONDAY, 11))

    monkeypatch.setattr(services, "_before_write", someone_else_wins)
    response = move(customer_client, mine.pk, {"start": at(MONDAY, 11).isoformat()})
    assert response.status_code == 409 and response.json()["code"] == "slot_taken"
    assert Appointment.objects.get(pk=mine.pk).start == at(MONDAY, 10)
    assert not OutboxMessage.objects.filter(topic="push.appointment").exists()


def test_reschedule_is_idempotent(
    customer: Customer,
    customer_client: APIClient,
) -> None:
    link = setup_link()
    mine = AppointmentFactory.create(
        customer=customer, professional=link.professional, service=link, start=at(MONDAY, 10)
    )
    body = {"start": at(MONDAY, 11).isoformat()}
    missing = customer_client.post(f"/api/v1/appointments/{mine.pk}/reschedule/", body, format="json")
    assert missing.status_code == 400 and missing.json()["code"] == "idempotency_key_required"
    key = str(uuid.uuid4())
    first = move(customer_client, mine.pk, body, key)
    again = move(customer_client, mine.pk, body, key)
    assert first.status_code == again.status_code == 200
    assert first.json() == again.json()
    assert Appointment.objects.get(pk=mine.pk).reschedule_count == 1
    assert AppointmentEvent.objects.filter(appointment=mine, type="rescheduled").count() == 1
    assert OutboxMessage.objects.filter(topic="push.appointment").count() == 1
    reused = move(customer_client, mine.pk, {"start": at(MONDAY, 12).isoformat()}, key)
    assert reused.status_code == 422 and reused.json()["code"] == "idempotency_key_reused"


def test_reschedule_changes_the_service_and_validates_it(
    customer: Customer,
    customer_client: APIClient,
) -> None:
    link = setup_link()
    longer = ServiceFactory.create(professional=link.professional, duration_min=60, price=300_000)
    retired = ServiceFactory.create(professional=link.professional, duration_min=30, is_active=False)
    foreign = ServiceFactory.create()
    mine = AppointmentFactory.create(
        customer=customer, professional=link.professional, service=link, start=at(MONDAY, 10)
    )
    for bad in (retired.pk, foreign.pk):
        errors = field_errors(
            move(customer_client, mine.pk, {"start": at(MONDAY, 11).isoformat(), "service_id": bad})
        )
        assert errors == [("service_id", "does_not_exist", "Mutaxassis bu xizmatni ko‘rsatmaydi.")]
    response = move(customer_client, mine.pk, {"start": at(MONDAY, 12).isoformat(), "service_id": longer.pk})
    assert response.status_code == 200, response.content
    body = response.json()
    assert (body["service"]["id"], body["duration_min"], body["price"]) == (longer.pk, 60, 300_000)
    assert body["end"] == "2026-11-02T13:00:00+05:00"
    assert body["specialist"]["id"] == link.professional_id
    event = AppointmentEvent.objects.get(appointment=mine, type="rescheduled")
    assert (event.data["from_service_id"], event.data["to_service_id"]) == (link.pk, longer.pk)
    # the longer service no longer fits before the break
    errors = field_errors(move(customer_client, mine.pk, {"start": at(MONDAY, 12, 30).isoformat()}))
    assert errors[0][:2] == ("start", "slot_unavailable")  # 12:30-13:30 hits the break


def test_reschedule_changes_the_clinic_and_validates_it(
    customer: Customer,
    customer_client: APIClient,
) -> None:
    link = setup_link()
    professional = link.professional
    second = LocationFactory.create()
    professional.additional_locations.add(second)
    WorkingHoursOverrideFactory.create(
        professional=professional, date=date(2026, 11, 9), start=time(10), end=time(16), location=second
    )
    stranger = LocationFactory.create()
    mine = AppointmentFactory.create(
        customer=customer, professional=professional, service=link, start=at(MONDAY, 10)
    )
    body = {"start": at(date(2026, 11, 9), 10).isoformat()}
    errors = field_errors(move(customer_client, mine.pk, {**body, "location_id": stranger.pk}))
    assert errors[0][:2] == ("location_id", "does_not_exist")
    errors = field_errors(
        move(customer_client, mine.pk, body)
    )  # that day the specialist is at the second clinic
    assert errors[0][:2] == ("location_id", "invalid")
    response = move(customer_client, mine.pk, {**body, "location_id": second.pk})
    assert response.status_code == 200, response.content
    assert response.json()["location"]["id"] == second.pk
    event = AppointmentEvent.objects.get(appointment=mine, type="rescheduled")
    assert (event.data["from_location_id"], event.data["to_location_id"]) == (
        professional.location_id,
        second.pk,
    )


def test_reschedule_requires_a_signed_in_customer(public_client: APIClient) -> None:
    row = AppointmentFactory.create(start=at(TUESDAY, 11))
    response = move(public_client, row.pk, {"start": at(TUESDAY, 12).isoformat()})
    assert response.status_code == 401
