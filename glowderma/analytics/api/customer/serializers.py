"""Shapes of ``POST events/`` (customer contract §2.17): the visitor's batch and the collector's count."""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from glowderma.core import enums
from glowderma.core.api.exceptions import field_error
from glowderma.core.api.fields import BoundedListField

MAX_EVENTS = 20
MAX_PATH_LENGTH = 300
MAX_NAME_LENGTH = 64
BIGINT_MAX = 2**63 - 1


class EventNameField(serializers.ChoiceField):
    """The allowed names are listed for the schema, but an unknown name is not an error: the collector drops
    that event and counts it (``dropped``), so a newer client never breaks an older server."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(choices=enums.AnalyticsEventName.values, **kwargs)

    def to_internal_value(self, data: Any) -> str:
        if isinstance(data, str) and 0 < len(data) <= MAX_NAME_LENGTH:
            return data
        raise serializers.ValidationError(field_error("invalid"))


class AnalyticsEventSerializer(serializers.Serializer[dict[str, Any]]):
    name = EventNameField()
    occurred_at = serializers.DateTimeField(
        required=False,
        help_text=(
            "ISO 8601. Clamped: outside [now - 24 h, now + 5 min] (or absent) it is replaced by the "
            "server's time."
        ),
    )
    path = serializers.CharField(
        max_length=MAX_PATH_LENGTH, help_text="The page or screen path; starts with `/`."
    )
    product_id = serializers.IntegerField(required=False, allow_null=True, min_value=1, max_value=BIGINT_MAX)
    props = serializers.JSONField(
        required=False,
        allow_null=True,
        help_text=(
            "A flat object: at most 20 keys named `[a-z_]{1,40}`, values string (≤ 200 chars), number, "
            "boolean or null, at most 2 KB. A value that looks like a phone number (7+ digits once spaces, "
            "`+`, `-` and brackets are removed) or an e-mail address drops the whole event."
        ),
    )

    def validate_path(self, value: str) -> str:
        if not value.startswith("/"):
            raise serializers.ValidationError(field_error("invalid"))
        return value


class AnalyticsEventBatchSerializer(serializers.Serializer[dict[str, Any]]):
    session_id = serializers.UUIDField(
        help_text="A random id the client keeps for one visit; never a user id."
    )
    events = BoundedListField(
        child=AnalyticsEventSerializer(), max_items=MAX_EVENTS, allow_empty=False, help_text="1 to 20 events."
    )


class AnalyticsAcceptedSerializer(serializers.Serializer[dict[str, int]]):
    accepted = serializers.IntegerField(help_text="Events stored.")
    dropped = serializers.IntegerField(help_text="Events refused by the collector's rules (not an error).")
