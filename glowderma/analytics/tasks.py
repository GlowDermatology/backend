"""Beat task of `analytics`: the nightly retention of visitor events."""

from __future__ import annotations

import logging
from datetime import timedelta

from celery import shared_task  # type: ignore[import-untyped]
from django.conf import settings

from glowderma.analytics import services
from glowderma.core import timeutils

logger = logging.getLogger(__name__)


@shared_task(name="analytics.purge_events")  # type: ignore[untyped-decorator]
def purge_events() -> int:
    """Delete the events older than ``ANALYTICS_RETENTION_DAYS`` (beat ``analytics-purge-events``, 03:30);
    returns how many rows went."""
    before = timeutils.now() - timedelta(days=int(settings.ANALYTICS_RETENTION_DAYS))
    deleted = services.purge_events(before, batch_size=int(settings.RETENTION_BATCH_SIZE))
    logger.info("retention.analytics_purged rows=%s before=%s", deleted, before.isoformat())
    return deleted
