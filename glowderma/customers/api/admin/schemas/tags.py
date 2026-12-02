"""OpenAPI declarations for the admin customer tags (admin contract §2.6)."""

from __future__ import annotations

from drf_spectacular.utils import extend_schema

from glowderma.core.api.schema import ADMIN_ERRORS
from glowderma.customers.api.admin.serializers import (
    CustomerTagIdsSerializer,
    CustomerTagOrderSerializer,
    CustomerTagPatchSerializer,
    CustomerTagResultsSerializer,
    CustomerTagSerializer,
    CustomerTagWriteSerializer,
)

CUSTOMER_TAG_LIST = extend_schema(
    operation_id="admin_customer_tags_list",
    description="Every tag in display order (`position`).",
    responses={200: CustomerTagSerializer(many=True), **ADMIN_ERRORS},
)

CUSTOMER_TAG_CREATE = extend_schema(
    operation_id="admin_customer_tags_create",
    description="Appended after the last position. Audited `customer_tag.created`.",
    request=CustomerTagWriteSerializer,
    responses={201: CustomerTagSerializer, **ADMIN_ERRORS},
)

CUSTOMER_TAG_PARTIAL_UPDATE = extend_schema(
    operation_id="admin_customer_tags_partial_update",
    description="The slug never changes (sending it is `slug` `read_only`); `name` merges per language.",
    request=CustomerTagPatchSerializer,
    responses={200: CustomerTagSerializer, **ADMIN_ERRORS},
)

CUSTOMER_TAG_DESTROY = extend_schema(
    operation_id="admin_customer_tags_destroy",
    description="Detaches the tag from its customers, then deletes it (positions are compacted).",
    responses={204: None, **ADMIN_ERRORS},
)

CUSTOMER_TAG_REORDER = extend_schema(
    operation_id="admin_customer_tags_reorder",
    description="`slugs` lists every current slug in the new order (`mismatch` otherwise).",
    request=CustomerTagOrderSerializer,
    responses={200: CustomerTagResultsSerializer, **ADMIN_ERRORS},
)

CUSTOMER_TAGS_SET = extend_schema(
    operation_id="admin_customers_tags_set",
    description=(
        "Replaces the customer's tag set with `tag_ids` (at most 20, duplicates collapse, `[]` clears it) "
        "and answers the resulting tags in display order. An unknown id → 400 `does_not_exist` on `tag_ids`; "
        "unknown customer → 404. Audited `customer.tags_set` when the set changes."
    ),
    request=CustomerTagIdsSerializer,
    responses={200: CustomerTagResultsSerializer, **ADMIN_ERRORS},
)


__all__ = [
    "CUSTOMER_TAGS_SET",
    "CUSTOMER_TAG_CREATE",
    "CUSTOMER_TAG_DESTROY",
    "CUSTOMER_TAG_LIST",
    "CUSTOMER_TAG_PARTIAL_UPDATE",
    "CUSTOMER_TAG_REORDER",
]
