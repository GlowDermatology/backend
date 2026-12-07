"""Uzum Nasiya shapes (docs/integrations/uzum-nasiya.md): who may buy in installments and the plans of an
order."""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from glowderma.integrations.uzum_nasiya.ports import BUYER_NEEDS_REGISTRATION, BUYER_REFUSED, BUYER_VERIFIED


class UzumNasiyaEligibilitySerializer(serializers.Serializer[dict[str, Any]]):
    category = serializers.ChoiceField(
        choices=[BUYER_VERIFIED, BUYER_NEEDS_REGISTRATION, BUYER_REFUSED],
        help_text="`verified`: may buy; `needs_registration`: register in Nasiya's WebView first "
        "(`registration_url`); `refused`: Nasiya does not sell to this customer.",
    )
    status = serializers.IntegerField(help_text="Uzum Nasiya's own buyer status code (for support).")
    can_buy = serializers.BooleanField()
    balance = serializers.IntegerField(
        allow_null=True, help_text="The available installment limit in so'm, as Uzum Nasiya reports it."
    )
    registration_url = serializers.CharField(
        allow_null=True, help_text="Nasiya's registration WebView; only for `needs_registration`."
    )


class UzumNasiyaTariffSerializer(serializers.Serializer[dict[str, Any]]):
    tariff = serializers.CharField(help_text="The id to send as `tariff` to `orders/{id}/pay/`.")
    name = serializers.CharField()
    title_uz = serializers.CharField()
    title_ru = serializers.CharField()
    period_months = serializers.IntegerField()
    available = serializers.BooleanField()
    error_message = serializers.CharField(
        help_text="Why the plan is not available (empty when it is); show it, never hide the plan."
    )
    month = serializers.IntegerField(allow_null=True, help_text="The monthly payment in so'm.")
    total = serializers.IntegerField(
        allow_null=True, help_text="What the customer pays Nasiya in total (with markup), in so'm."
    )
    deposit = serializers.IntegerField(allow_null=True, help_text="The first payment in so'm.")
    first_payment_date = serializers.DateField(allow_null=True)


class UzumNasiyaTariffsSerializer(serializers.Serializer[dict[str, Any]]):
    order_id = serializers.IntegerField()
    amount = serializers.IntegerField(help_text="The order total in so'm (what the shop receives).")
    tariffs = UzumNasiyaTariffSerializer(many=True)


__all__ = [
    "UzumNasiyaEligibilitySerializer",
    "UzumNasiyaTariffSerializer",
    "UzumNasiyaTariffsSerializer",
]
