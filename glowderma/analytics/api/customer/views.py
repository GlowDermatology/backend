"""``POST events/`` (customer contract §2.17): the first-party analytics collector (**O**)."""

from __future__ import annotations

from rest_framework.request import Request
from rest_framework.response import Response

from glowderma.accounts.api.customer_base import PublicAPIView
from glowderma.accounts.api.throttles import EventsThrottle
from glowderma.accounts.models import Customer
from glowderma.analytics import services
from glowderma.analytics.api.customer.schemas import EVENTS_POST
from glowderma.analytics.api.customer.serializers import AnalyticsEventBatchSerializer


class EventsView(PublicAPIView):
    """Optional auth: a present bearer must be valid and attaches the customer. Never cached (the base view
    answers ``Cache-Control: no-store``)."""

    throttle_classes = [*PublicAPIView.throttle_classes, EventsThrottle]

    @EVENTS_POST
    def post(self, request: Request) -> Response:
        batch = AnalyticsEventBatchSerializer(data=request.data)
        batch.is_valid(raise_exception=True)
        user: object = request.user
        customer_id = user.pk if isinstance(user, Customer) else None
        recorded = services.record_events(
            batch.validated_data["session_id"], customer_id, batch.validated_data["events"]
        )
        return Response({"accepted": recorded.accepted, "dropped": recorded.dropped}, status=202)
