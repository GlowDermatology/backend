"""The admin hero slides (admin contract §2.22): the landing carousel's promotional slides. Staff make a
slide for a product, give it pictures and texts, preview it and publish it; ``catalog.hero`` owns the rows,
``selectors.hero_slide`` builds what the panel reads."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.request import Request
from rest_framework.response import Response

from glowderma.accounts.api.base import AdminAPIView
from glowderma.catalog import hero as catalog_hero
from glowderma.catalog.models import HeroSlide
from glowderma.core.api.exceptions import field_error
from glowderma.core.api.parsers import JSONParser
from glowderma.core.idempotency import idempotent
from glowderma.customers import selectors
from glowderma.customers.api.admin.schemas.hero import (
    HERO_ACTIONS,
    HERO_SLIDE_ACTION_POST,
    HERO_SLIDE_DELETE,
    HERO_SLIDE_GET,
    HERO_SLIDE_PATCH,
    HERO_SLIDE_PICTURE_DELETE,
    HERO_SLIDE_PICTURE_PUT,
    HERO_SLIDES_GET,
    HERO_SLIDES_ORDER_PUT,
    HERO_SLIDES_POST,
)
from glowderma.customers.api.admin.serializers import (
    HeroPictureQuerySerializer,
    HeroPictureSerializer,
    HeroSlideCreateSerializer,
    HeroSlideOrderSerializer,
    HeroSlidePatchSerializer,
    HeroSlideSerializer,
    HeroSlidesQuerySerializer,
    HeroSlidesSerializer,
)

ACTIONS: dict[str, Callable[..., HeroSlide]] = {
    "publish": catalog_hero.publish,
    "unpublish": catalog_hero.unpublish,
    "discard": catalog_hero.discard_changes,
    "archive": catalog_hero.archive,
    "restore": catalog_hero.restore,
}
assert tuple(ACTIONS) == HERO_ACTIONS  # noqa: S101 - the schema's enum is this table's keys


def _slide(pk: int) -> HeroSlide:
    slide = catalog_hero.slide_queryset().filter(pk=pk).first()
    if slide is None:
        raise NotFound
    return slide


def _response(slide: HeroSlide, status: int = 200) -> Response:
    return Response(HeroSlideSerializer(selectors.hero_slide(slide)).data, status=status)


class HeroSlidesView(AdminAPIView):
    @HERO_SLIDES_GET
    def get(self, request: Request) -> Response:
        query = HeroSlidesQuerySerializer(data=request.query_params.dict())
        query.is_valid(raise_exception=True)
        results = selectors.hero_slides(archived=query.validated_data["archived"])
        return Response(HeroSlidesSerializer({"results": results}).data)

    @HERO_SLIDES_POST
    @idempotent(required=False)
    def post(self, request: Request) -> Response:
        body = HeroSlideCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        data = body.validated_data
        slide = catalog_hero.create_slide(
            data["product_id"],
            layout=data.get("layout"),
            tone=data.get("tone"),
            actor=request.user,
            request=request,
        )
        return _response(slide, 201)


class HeroSlidesOrderView(AdminAPIView):
    @HERO_SLIDES_ORDER_PUT
    @idempotent(required=False)
    def put(self, request: Request) -> Response:
        body = HeroSlideOrderSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        catalog_hero.reorder(body.validated_data["ids"], actor=request.user, request=request)
        return Response(HeroSlidesSerializer({"results": selectors.hero_slides()}).data)


class HeroSlideDetailView(AdminAPIView):
    @HERO_SLIDE_GET
    def get(self, request: Request, pk: int) -> Response:
        return _response(_slide(pk))

    @HERO_SLIDE_PATCH
    @idempotent(required=False)
    def patch(self, request: Request, pk: int) -> Response:
        _slide(pk)
        body = HeroSlidePatchSerializer(data=request.data, partial=True)
        body.is_valid(raise_exception=True)
        slide = catalog_hero.update_slide(pk, body.to_input(), actor=request.user, request=request)
        return _response(slide)

    @HERO_SLIDE_DELETE
    @idempotent(required=False)
    def delete(self, request: Request, pk: int) -> Response:
        _slide(pk)
        catalog_hero.delete_slide(pk, actor=request.user, request=request)
        return Response(status=204)


class HeroSlideActionView(AdminAPIView):
    @HERO_SLIDE_ACTION_POST
    @idempotent(required=False)
    def post(self, request: Request, pk: int, action: str) -> Response:
        run = ACTIONS.get(action)
        if run is None:
            raise NotFound
        _slide(pk)
        return _response(run(pk, actor=request.user, request=request))


class HeroSlidePictureView(AdminAPIView):
    parser_classes = [MultiPartParser, JSONParser]

    @HERO_SLIDE_PICTURE_PUT
    @idempotent(required=False)
    def put(self, request: Request, pk: int) -> Response:
        _slide(pk)
        sent = request.data if isinstance(request.data, dict) else {}
        form: dict[str, Any] = {
            key: sent.get(key) for key in ("shape", "crop") if sent.get(key) not in (None, "")
        }
        body = HeroPictureSerializer(data=form)
        body.is_valid(raise_exception=True)
        image = request.FILES.get("image")
        if image is None:
            raise ValidationError({"image": [field_error("required")]})
        slide = catalog_hero.set_picture(
            pk,
            body.validated_data["shape"],
            image,
            crop=body.validated_data.get("crop"),
            actor=request.user,
            request=request,
        )
        return _response(slide)

    @HERO_SLIDE_PICTURE_DELETE
    @idempotent(required=False)
    def delete(self, request: Request, pk: int) -> Response:
        _slide(pk)
        query = HeroPictureQuerySerializer(data=request.query_params.dict())
        query.is_valid(raise_exception=True)
        slide = catalog_hero.remove_picture(
            pk, query.validated_data["shape"], actor=request.user, request=request
        )
        return _response(slide)


__all__ = [
    "HeroSlideActionView",
    "HeroSlideDetailView",
    "HeroSlidePictureView",
    "HeroSlidesOrderView",
    "HeroSlidesView",
]
