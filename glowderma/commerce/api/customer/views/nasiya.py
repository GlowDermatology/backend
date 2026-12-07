"""Uzum Nasiya (docs/integrations/uzum-nasiya.md): whether the customer may buy in installments and the
installment plans of an unpaid order. Both ask Uzum Nasiya (no row lock is held)."""

from __future__ import annotations

from rest_framework.request import Request
from rest_framework.response import Response

from glowderma.accounts.api.customer_base import CustomerAPIView
from glowderma.accounts.api.throttles import CustomerRateThrottle
from glowderma.commerce import uzum_nasiya_flow
from glowderma.commerce.api.customer.schemas.nasiya import (
    UZUM_NASIYA_ELIGIBILITY_GET,
    UZUM_NASIYA_TARIFFS_POST,
)
from glowderma.commerce.api.customer.serializers import (
    UzumNasiyaEligibilitySerializer,
    UzumNasiyaTariffsSerializer,
)
from glowderma.commerce.api.customer.throttles import NasiyaThrottle
from glowderma.commerce.api.customer.views.common import fake_scenario_header, own_order, signed_in_customer


class UzumNasiyaEligibilityView(CustomerAPIView):
    throttle_classes = [CustomerRateThrottle, NasiyaThrottle]

    @UZUM_NASIYA_ELIGIBILITY_GET
    def get(self, request: Request) -> Response:
        header = fake_scenario_header(request) or {}
        scenario = header.get("uzum_nasiya")
        result = uzum_nasiya_flow.eligibility(
            signed_in_customer(request), scenario=scenario if isinstance(scenario, dict) else None
        )
        return Response(
            UzumNasiyaEligibilitySerializer(
                {
                    "category": result.category,
                    "status": result.status,
                    "can_buy": result.can_buy,
                    "balance": result.balance,
                    "registration_url": result.registration_url,
                }
            ).data
        )


class UzumNasiyaTariffsView(CustomerAPIView):
    throttle_classes = [CustomerRateThrottle, NasiyaThrottle]

    @UZUM_NASIYA_TARIFFS_POST
    def post(self, request: Request, pk: int) -> Response:
        customer = signed_in_customer(request)
        order = own_order(customer, pk)
        offer = uzum_nasiya_flow.tariffs(order, customer)
        return Response(
            UzumNasiyaTariffsSerializer(
                {"order_id": offer.order_id, "amount": offer.amount, "tariffs": offer.tariffs}
            ).data
        )


__all__ = [
    "UzumNasiyaEligibilityView",
    "UzumNasiyaTariffsView",
]
