"""OpenAPI declarations for the Uzum Nasiya routes (docs/integrations/uzum-nasiya.md)."""

from __future__ import annotations

from drf_spectacular.utils import extend_schema

from glowderma.commerce.api.customer.serializers import (
    UzumNasiyaEligibilitySerializer,
    UzumNasiyaTariffsSerializer,
)
from glowderma.core.api.schema import CUSTOMER_ERRORS, DEVICE_HEADERS

UZUM_NASIYA_ELIGIBILITY_GET = extend_schema(
    operation_id="customer_uzum_nasiya_eligibility",
    parameters=DEVICE_HEADERS,
    responses={200: UzumNasiyaEligibilitySerializer, **CUSTOMER_ERRORS},
)

UZUM_NASIYA_TARIFFS_POST = extend_schema(
    operation_id="customer_orders_uzum_nasiya_tariffs",
    parameters=DEVICE_HEADERS,
    request=None,
    responses={200: UzumNasiyaTariffsSerializer, **CUSTOMER_ERRORS},
)


__all__ = [
    "UZUM_NASIYA_ELIGIBILITY_GET",
    "UZUM_NASIYA_TARIFFS_POST",
]
