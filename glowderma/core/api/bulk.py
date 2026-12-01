"""Shared pieces of the admin bulk endpoints (``orders/bulk-status/``, ``products/bulk/``).

A bulk request names up to ``BULK_MAX_IDS`` rows and one action. Every row is processed in its own savepoint
by the module's single-row service, so a refusal (404, 409, validation) fails that row only; the response is
``200 {"results": [{id, ok, code?, message?}], "succeeded", "failed"}`` in request order.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Final

from django.db import transaction
from django.http import Http404
from rest_framework import exceptions, serializers
from rest_framework.request import Request

from glowderma.core.api.exceptions import field_error, refusal
from glowderma.core.uzsource import N_

BULK_MAX_IDS: Final = 50
MESSAGE_MIN_IDS: Final = N_("Kamida bitta element tanlang.")


class BulkIdsField(serializers.ListField):
    """1..``BULK_MAX_IDS`` positive integer ids; duplicates are dropped (first occurrence keeps its place).

    No ``max_length`` / ``min_length`` on the field: the codes are the contract's ``max_items`` and
    ``min_items``."""

    child = serializers.IntegerField(min_value=1)

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("help_text", f"1–{BULK_MAX_IDS} ids; duplicates are processed once.")
        super().__init__(**kwargs)

    def to_internal_value(self, data: Any) -> list[int]:
        if isinstance(data, (list, tuple)):
            if not data:
                raise serializers.ValidationError(field_error("min_items", MESSAGE_MIN_IDS))
            if len(data) > BULK_MAX_IDS:
                raise serializers.ValidationError(field_error("max_items", limit=BULK_MAX_IDS))
        return list(dict.fromkeys(super().to_internal_value(data)))


class BulkItemResultSerializer(serializers.Serializer[dict[str, Any]]):
    """One row of a bulk answer: ``ok`` or the refusal the single-row endpoint would have answered."""

    id = serializers.IntegerField()
    ok = serializers.BooleanField()
    code = serializers.CharField(required=False, help_text="The error code of the refusal; absent when `ok`.")
    message = serializers.CharField(
        required=False, help_text="The refusal's message in the request language; absent when `ok`."
    )


class BulkResultSerializer(serializers.Serializer[dict[str, Any]]):
    results = BulkItemResultSerializer(many=True)
    succeeded = serializers.IntegerField()
    failed = serializers.IntegerField()


def run_bulk(request: Request, ids: list[int], apply: Callable[[int], object]) -> dict[str, Any]:
    """Call ``apply(id)`` for every id, each in its own savepoint; a refusal becomes a failed result.

    Only API exceptions and ``Http404`` are refusals (:func:`refusal`); any other exception is a bug and
    propagates (the whole request, and with it the idempotent transaction, fails).
    """
    results: list[dict[str, Any]] = []
    for item_id in ids:
        try:
            with transaction.atomic():
                apply(item_id)
        except (exceptions.APIException, Http404) as exc:
            code, message = refusal(exc, request)
            results.append({"id": item_id, "ok": False, "code": code, "message": message})
        else:
            results.append({"id": item_id, "ok": True})
    succeeded = sum(1 for result in results if result["ok"])
    return {"results": results, "succeeded": succeeded, "failed": len(results) - succeeded}


__all__ = [
    "BULK_MAX_IDS",
    "BulkIdsField",
    "BulkItemResultSerializer",
    "BulkResultSerializer",
    "run_bulk",
]
