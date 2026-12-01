"""The analytics table, its migration and its retention."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.core.management import call_command
from django.db import connection
from django.test import override_settings

from glowderma.accounts.tests.factories import CustomerFactory
from glowderma.analytics import tasks
from glowderma.analytics.models import AnalyticsEvent
from glowderma.analytics.tests.factories import AnalyticsEventFactory
from glowderma.core import timeutils
from glowderma.core.db import PURGEABLE_TABLES, purge_window


def age(row: AnalyticsEvent, days: int) -> AnalyticsEvent:
    AnalyticsEvent.objects.filter(pk=row.pk).update(occurred_at=timeutils.now() - timedelta(days=days))
    return row


@pytest.mark.django_db
def test_indexes_and_deleting_the_customer_keeps_the_event() -> None:
    with connection.cursor() as cursor:
        constraints = connection.introspection.get_constraints(cursor, AnalyticsEvent._meta.db_table)
    assert {"analytics_event_name_time", "analytics_event_time"} <= set(constraints)
    customer = CustomerFactory.create()
    row = AnalyticsEventFactory.create(customer=customer)
    customer.delete()
    row.refresh_from_db()
    assert row.customer_id is None


@pytest.mark.django_db(transaction=True)
def test_analytics_migrations_reverse_to_zero_and_forward_again() -> None:
    call_command("migrate", "analytics", "zero", verbosity=0)
    assert AnalyticsEvent._meta.db_table not in connection.introspection.table_names()
    call_command(
        "migrate", verbosity=0
    )  # the plain forward step: the app-scoped one leaves dependents behind
    assert AnalyticsEvent._meta.db_table in connection.introspection.table_names()


def test_the_table_is_purgeable() -> None:
    assert AnalyticsEvent._meta.db_table in PURGEABLE_TABLES


@pytest.mark.django_db
@override_settings(ANALYTICS_RETENTION_DAYS=30, RETENTION_BATCH_SIZE=100)
def test_the_task_deletes_only_rows_older_than_the_window() -> None:
    old = [age(AnalyticsEventFactory.create(), 31), age(AnalyticsEventFactory.create(), 400)]
    kept = [age(AnalyticsEventFactory.create(), 29), AnalyticsEventFactory.create()]
    assert tasks.purge_events() == 2
    assert set(AnalyticsEvent.objects.values_list("pk", flat=True)) == {row.pk for row in kept}
    assert not {row.pk for row in old} & set(AnalyticsEvent.objects.values_list("pk", flat=True))
    assert tasks.purge_events() == 0


@pytest.mark.django_db
@override_settings(ANALYTICS_RETENTION_DAYS=1, RETENTION_BATCH_SIZE=100)
def test_a_large_backlog_goes_in_batches() -> None:
    from glowderma.analytics import services

    for _ in range(5):
        age(AnalyticsEventFactory.create(), 10)
    assert services.purge_events(timeutils.now() - timedelta(days=1), batch_size=2) == 5
    assert AnalyticsEvent.objects.count() == 0


@pytest.mark.django_db
def test_the_default_retention_is_180_days_and_the_beat_entry_exists() -> None:
    from django.conf import settings

    from config.celery import app

    assert settings.ANALYTICS_RETENTION_DAYS == 180
    entry = app.conf.beat_schedule["analytics-purge-events"]
    assert entry["task"] == "analytics.purge_events"
    assert tasks.purge_events.name == "analytics.purge_events"


@pytest.mark.django_db
def test_the_purge_window_helper_is_what_opens_the_delete() -> None:
    """Rows are removed inside ``purge_window()`` (a SET LOCAL transaction); a plain DELETE works too on this
    non-append-only table, so the helper's presence is checked on the transaction it opens."""
    row = age(AnalyticsEventFactory.create(), 400)
    with purge_window(), connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('glowderma.allow_purge', true)")
        assert cursor.fetchone() == ("on",)
        cursor.execute(
            f"DELETE FROM {AnalyticsEvent._meta.db_table} WHERE id = %s",  # noqa: S608
            [row.pk],
        )
    assert not AnalyticsEvent.objects.filter(pk=row.pk).exists()
