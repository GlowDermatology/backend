"""``me/wishlist/*`` of the customer API (customer contract §2.16): the saved products, as catalog cards."""

from __future__ import annotations

from typing import Any

from rest_framework.request import Request
from rest_framework.response import Response

from glowderma.core.api.pagination import EnvelopePagination
from glowderma.customers import selectors, services
from glowderma.customers.api.customer.schemas.wishlist import (
    WISHLIST_IDS_GET,
    WISHLIST_ITEM_DELETE,
    WISHLIST_ITEM_PUT,
    WISHLIST_LIST_GET,
)
from glowderma.customers.api.customer.views.common import MeBase


class WishlistBase(MeBase):
    """Wishlist state is personal: nothing here may be cached by a browser, a CDN or a proxy."""

    def finalize_response(self, request: Request, response: Response, *args: Any, **kwargs: Any) -> Response:
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response


class WishlistListView(WishlistBase):
    # Declared so drf-spectacular wraps the 200 in the ``Page<ProductCard>`` envelope; the view paginates
    # explicitly below.
    pagination_class = EnvelopePagination
    page_size_options = (20, 50)
    default_page_size = 20

    @WISHLIST_LIST_GET
    def get(self, request: Request) -> Response:
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(selectors.visible_items(self.customer.pk), request, view=self)
        return paginator.get_paginated_response(
            selectors.wishlist_cards(page, self.language, self.customer.pk)
        )


class WishlistIdsView(WishlistBase):
    @WISHLIST_IDS_GET
    def get(self, request: Request) -> Response:
        return Response({"ids": selectors.wishlist_ids(self.customer.pk)})


class WishlistItemView(WishlistBase):
    @WISHLIST_ITEM_PUT
    def put(self, request: Request, product_id: int) -> Response:
        added = services.add_to_wishlist(self.customer.pk, product_id, sid=self.sid)
        return Response({"product_id": product_id}, status=201 if added else 200)

    @WISHLIST_ITEM_DELETE
    def delete(self, request: Request, product_id: int) -> Response:
        services.remove_from_wishlist(self.customer.pk, product_id)
        return Response(status=204)


__all__ = ["WishlistIdsView", "WishlistItemView", "WishlistListView"]
