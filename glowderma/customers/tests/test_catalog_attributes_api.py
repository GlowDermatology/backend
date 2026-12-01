"""The public catalog's attribute filters, price range, page sizes, card brand, facets and suggestions
(customer contract §2.3: ``catalog/products/``, ``catalog/facets/``, ``catalog/suggest/``)."""

from __future__ import annotations

from typing import Any

import pytest
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext

from glowderma.catalog.models import Product
from glowderma.catalog.tests.factories import (
    BrandFactory,
    CategoryFactory,
    ProductFactory,
    ProductImageFactory,
    ProductStockFactory,
    SkinConcernFactory,
    SkinTypeFactory,
)
from glowderma.core import enums
from glowderma.core.throttling import DEFAULT_THROTTLE_RATES
from glowderma.customers.tests.p1_support import app_client

pytestmark = pytest.mark.django_db
PRODUCTS = "/api/v1/catalog/products/"
FACETS = "/api/v1/catalog/facets/"
SUGGEST = "/api/v1/catalog/suggest/"


def ids(response: Any) -> list[int]:
    return [row["id"] for row in response.data["results"]]


def make(
    *,
    brand: Any = None,
    skin_types: tuple[Any, ...] = (),
    concerns: tuple[Any, ...] = (),
    quantity: int = 10,
    **fields: Any,
) -> Product:
    product = ProductFactory.create(brand=brand, **fields)
    ProductStockFactory.create(product=product, quantity=quantity)
    product.skin_types.add(*skin_types)
    product.concerns.add(*concerns)
    return product


def get(params: dict[str, Any], **extra: Any) -> Any:
    response = app_client(**extra).get(PRODUCTS, params)
    assert response.status_code == 200, response.data
    return response


def error_of(response: Any) -> tuple[str, str]:
    assert response.status_code == 400, response.data
    first = response.data["errors"][0]
    return first["field"], first["code"]


# --- filters ----------------------------------------------------------------------------------------------


def test_brand_filter_is_or_within_the_list() -> None:
    lab, vita, other = (
        BrandFactory.create(slug="lab"),
        BrandFactory.create(slug="vita"),
        BrandFactory.create(),
    )
    a, b, c = make(brand=lab), make(brand=vita), make(brand=other)
    bare = make()
    assert ids(get({"brand": "lab"})) == [a.pk]
    assert set(ids(get({"brand": "lab,vita"}))) == {a.pk, b.pk}
    assert set(ids(get({"brand": " lab , vita ,lab,"}))) == {a.pk, b.pk}  # blanks and repeats are dropped
    assert set(ids(get({"brand": ""}))) == {a.pk, b.pk, c.pk, bare.pk}  # empty = no filter


def test_skin_type_and_concern_filters_are_or_within_and_never_duplicate_rows() -> None:
    dry, oily, normal = (
        SkinTypeFactory.create(slug="dry"),
        SkinTypeFactory.create(slug="oily"),
        SkinTypeFactory.create(),
    )
    acne, pores = SkinConcernFactory.create(slug="acne"), SkinConcernFactory.create(slug="pores")
    both = make(skin_types=(dry, oily), concerns=(acne, pores))
    only_dry = make(skin_types=(dry,))
    other = make(skin_types=(normal,), concerns=(acne,))
    assert sorted(ids(get({"skin_type": "dry,oily"}))) == sorted([both.pk, only_dry.pk])  # `both` once
    assert get({"skin_type": "dry,oily"}).data["count"] == 2
    assert ids(get({"skin_type": "oily"})) == [both.pk]
    assert sorted(ids(get({"concern": "acne,pores"}))) == sorted([both.pk, other.pk])
    assert ids(get({"concern": "pores"})) == [both.pk]


def test_filters_combine_with_and_across_facets_and_with_the_old_filters() -> None:
    lab, vita = BrandFactory.create(slug="lab"), BrandFactory.create(slug="vita")
    dry, oily = SkinTypeFactory.create(slug="dry"), SkinTypeFactory.create(slug="oily")
    acne = SkinConcernFactory.create(slug="acne")
    category = CategoryFactory.create(slug="serums")
    match = make(brand=lab, skin_types=(dry,), concerns=(acne,), price=100_000, category=category, promo=True)
    make(brand=vita, skin_types=(dry,), concerns=(acne,), price=100_000, category=category, promo=True)
    make(brand=lab, skin_types=(oily,), concerns=(acne,), price=100_000, category=category, promo=True)
    make(brand=lab, skin_types=(dry,), price=100_000, category=category, promo=True)
    make(brand=lab, skin_types=(dry,), concerns=(acne,), price=100_000, promo=True)  # another category
    make(brand=lab, skin_types=(dry,), concerns=(acne,), price=100_000, category=category)  # not promo
    params = {"brand": "lab", "skin_type": "dry", "concern": "acne", "category": "serums", "promo": "true"}
    assert ids(get(params)) == [match.pk]
    assert ids(get({**params, "in_stock": "true"})) == [match.pk]
    assert ids(get({**params, "in_stock": "false"})) == []
    assert ids(get({**params, "search": "mahsulot"})) == [match.pk]  # the text search composes too


def test_price_range_is_inclusive_and_validated() -> None:
    cheap, mid, dear = make(price=50_000), make(price=100_000), make(price=300_000)
    assert set(ids(get({"price_min": 100_000}))) == {mid.pk, dear.pk}
    assert set(ids(get({"price_max": 100_000}))) == {cheap.pk, mid.pk}
    assert ids(get({"price_min": 100_000, "price_max": 100_000})) == [mid.pk]
    assert ids(get({"price_min": 0, "price_max": 49_999})) == []
    assert error_of(app_client().get(PRODUCTS, {"price_min": 200_000, "price_max": 100_000})) == (
        "price_max",
        "min_value",
    )
    assert error_of(app_client().get(PRODUCTS, {"price_min": -1})) == ("price_min", "min_value")
    assert error_of(app_client().get(PRODUCTS, {"price_max": "abc"})) == ("price_max", "invalid")
    assert error_of(app_client().get(PRODUCTS, {"price_min": "1.5"}))[0] == "price_min"


@pytest.mark.parametrize(
    ("param", "factory"),
    [("brand", BrandFactory), ("skin_type", SkinTypeFactory), ("concern", SkinConcernFactory)],
)
def test_unknown_inactive_or_too_many_slugs_are_400(param: str, factory: Any) -> None:
    factory.create(slug="live")
    factory.create(slug="hidden", is_active=False)
    for value in ("nope", "live,nope", "hidden", "live,hidden", "x" * 41):
        assert error_of(app_client().get(PRODUCTS, {param: value})) == (param, "invalid_choice"), value
    assert app_client().get(PRODUCTS, {param: "live"}).status_code == 200
    ten = ",".join(f"s{n}" for n in range(11))
    assert error_of(app_client().get(PRODUCTS, {param: ten})) == (param, "max_items")
    # the same refusals on the facets
    assert error_of(app_client().get(FACETS, {param: "nope"})) == (param, "invalid_choice")


def test_ten_slugs_are_accepted() -> None:
    rows = [BrandFactory.create(slug=f"b{n:02d}") for n in range(10)]
    product = make(brand=rows[9])
    assert ids(get({"brand": ",".join(row.slug for row in rows)})) == [product.pk]


def test_page_sizes() -> None:
    for _ in range(3):
        make()
    for size in (20, 40, 50, 60):
        assert get({"page_size": size}).data["page_size"] == size
    assert get({}).data["page_size"] == 20
    for bad in (30, 10, 100, "x"):
        assert error_of(app_client().get(PRODUCTS, {"page_size": bad}))[0] == "page_size"
    assert error_of(app_client().get(PRODUCTS, {"page_size": 30})) == ("page_size", "invalid_choice")


def test_the_in_stock_filter_composes_in_sql() -> None:
    brand = BrandFactory.create(slug="lab")
    stocked, empty = make(brand=brand, quantity=5), make(brand=brand, quantity=0)
    no_row = ProductFactory.create(brand=brand)  # no stock row at all
    assert ids(get({"brand": "lab", "in_stock": "true"})) == [stocked.pk]
    assert set(ids(get({"brand": "lab", "in_stock": "false"}))) == {empty.pk, no_row.pk}
    assert get({"brand": "lab", "in_stock": "true"}).data["count"] == 1  # count and page agree


# --- card ---------------------------------------------------------------------------------------------------


def test_the_card_carries_the_brand_in_the_request_language() -> None:
    brand = BrandFactory.create(slug="lab", name_uz="Laboratoriya", name_ru="Лаборатория", name_en="")
    branded, bare = make(brand=brand), make()
    inactive = make(brand=BrandFactory.create(is_active=False))

    def card(lang: str, pk: int) -> dict[str, Any]:
        rows = get({"page_size": 50}, HTTP_ACCEPT_LANGUAGE=lang).data["results"]
        return next(row for row in rows if row["id"] == pk)

    assert card("uz", branded.pk)["brand"] == {"slug": "lab", "name": "Laboratoriya"}
    assert card("ru", branded.pk)["brand"] == {"slug": "lab", "name": "Лаборатория"}
    assert card("en", branded.pk)["brand"] == {"slug": "lab", "name": "Laboratoriya"}  # falls back to uz
    assert card("uz", bare.pk)["brand"] is None
    assert card("uz", inactive.pk)["brand"] is None  # an inactive brand is not shown
    detail = app_client().get(f"{PRODUCTS}{branded.pk}/")
    assert detail.data["brand"] == {"slug": "lab", "name": "Laboratoriya"}
    feed = app_client().get("/api/v1/catalog/feed/").data["results"]
    assert {row["id"]: row["brand"] for row in feed}[branded.pk] == {"slug": "lab", "name": "Laboratoriya"}


# --- query counts ---------------------------------------------------------------------------------------


def count_queries(params: dict[str, Any], expected_rows: int) -> int:
    with CaptureQueriesContext(connection) as captured:
        response = app_client().get(PRODUCTS, {"page_size": 50, **params})
    assert response.status_code == 200, response.data
    assert len(response.data["results"]) == expected_rows
    return len(captured.captured_queries)


def test_a_filtered_page_costs_a_bounded_number_of_queries() -> None:
    lab, dry, acne = (
        BrandFactory.create(slug="lab"),
        SkinTypeFactory.create(slug="dry"),
        SkinConcernFactory.create(slug="acne"),
    )

    def add(count: int) -> None:
        for _ in range(count):
            product = make(brand=lab, skin_types=(dry,), concerns=(acne,))
            ProductImageFactory.create(product=product)

    params = {
        "brand": "lab",
        "skin_type": "dry",
        "concern": "acne",
        "in_stock": "true",
        "price_min": 1,
        "price_max": 10_000_000,
        "search": "mahsulot",
    }
    add(3)
    small = count_queries(params, 3)
    add(9)
    large = count_queries(params, 12)
    assert small == large, (small, large)  # no query per product, and no id list for in_stock
    assert large <= 12, large


# --- facets -----------------------------------------------------------------------------------------------


def names(rows: list[dict[str, Any]]) -> list[tuple[str, int]]:
    return [(row["slug"], row["count"]) for row in rows]


def facets(params: dict[str, Any] | None = None, **extra: Any) -> dict[str, Any]:
    response = app_client(**extra).get(FACETS, params or {})
    assert response.status_code == 200, response.data
    return dict(response.data)


def test_facets_count_visible_products_by_position_and_hide_empty_and_inactive() -> None:
    second = BrandFactory.create(slug="second", name_uz="Ikkinchi", name_ru="Второй", position=2)
    first = BrandFactory.create(slug="first", position=1)
    BrandFactory.create(slug="unused", position=0)
    BrandFactory.create(slug="off", position=3, is_active=False)
    dry, oily = (
        SkinTypeFactory.create(slug="dry", position=0),
        SkinTypeFactory.create(slug="oily", position=1),
    )
    acne = SkinConcernFactory.create(slug="acne")
    make(brand=second, skin_types=(dry, oily), concerns=(acne,), price=80_000)
    make(brand=second, skin_types=(oily,), price=120_000)
    make(brand=first, skin_types=(oily,), price=200_000)
    make(
        brand=BrandFactory.create(slug="off-too", is_active=False), price=10_000
    )  # inactive brand: not listed
    # never counted: hidden, too cheap, inactive category
    make(brand=first, status=enums.ProductStatus.HIDDEN)
    make(brand=first, price=999)
    make(brand=first, category=CategoryFactory.create(is_active=False))
    body = facets({}, HTTP_ACCEPT_LANGUAGE="ru")
    assert set(body) == {"brands", "skin_types", "concerns", "price"}
    assert names(body["brands"]) == [("first", 1), ("second", 2)]
    assert body["brands"][1]["name"] == "Второй"
    assert names(body["skin_types"]) == [("dry", 1), ("oily", 3)]
    assert names(body["concerns"]) == [("acne", 1)]
    assert body["price"] == {"min": 10_000, "max": 200_000}


def test_each_facet_is_counted_without_its_own_filter() -> None:
    lab, vita = BrandFactory.create(slug="lab", position=0), BrandFactory.create(slug="vita", position=1)
    dry, oily = (
        SkinTypeFactory.create(slug="dry", position=0),
        SkinTypeFactory.create(slug="oily", position=1),
    )
    acne = SkinConcernFactory.create(slug="acne")
    make(brand=lab, skin_types=(dry,), concerns=(acne,), price=50_000)
    make(brand=lab, skin_types=(oily,), price=100_000)
    make(brand=vita, skin_types=(dry,), concerns=(acne,), price=150_000)
    make(brand=vita, skin_types=(oily,), price=300_000)
    body = facets({"brand": "lab"})
    # brands: the brand filter itself is left out, so vita is still offered with its own count
    assert names(body["brands"]) == [("lab", 2), ("vita", 2)]
    # skin types and concerns: only lab's products
    assert names(body["skin_types"]) == [("dry", 1), ("oily", 1)]
    assert names(body["concerns"]) == [("acne", 1)]
    assert body["price"] == {"min": 50_000, "max": 100_000}
    body = facets({"brand": "lab", "skin_type": "dry"})
    assert names(body["brands"]) == [("lab", 1), ("vita", 1)]  # skin_type applies, brand is left out
    assert names(body["skin_types"]) == [("dry", 1), ("oily", 1)]  # brand applies, skin_type is left out
    assert names(body["concerns"]) == [("acne", 1)]
    assert body["price"] == {"min": 50_000, "max": 50_000}
    # the price range is the range of everything but the price filter itself
    body = facets({"price_min": 140_000})
    assert names(body["brands"]) == [("vita", 2)]
    assert body["price"] == {"min": 50_000, "max": 300_000}
    assert facets({"price_max": 120_000, "price_min": 90_000})["price"] == {"min": 50_000, "max": 300_000}


def test_selected_values_stay_listed_at_zero_and_an_empty_result_has_no_price() -> None:
    lab, vita = BrandFactory.create(slug="lab", position=0), BrandFactory.create(slug="vita", position=1)
    dry, oily = (
        SkinTypeFactory.create(slug="dry", position=0),
        SkinTypeFactory.create(slug="oily", position=1),
    )
    make(brand=lab, skin_types=(dry,))
    make(brand=vita, skin_types=(oily,))
    body = facets({"brand": "lab", "skin_type": "oily"})
    assert names(body["skin_types"]) == [("dry", 1), ("oily", 0)]  # selected, though nothing has both
    assert names(body["brands"]) == [("lab", 0), ("vita", 1)]  # lab is selected, though `oily` excludes it
    assert body["price"] is None
    empty: dict[str, Any] = facets({"price_min": 900_000_000})
    assert (empty["brands"], empty["skin_types"], empty["concerns"]) == ([], [], [])
    assert empty["price"] is not None  # the price filter does not narrow its own range
    nothing = facets({"search": "zzzzzz"})
    assert nothing == {"brands": [], "skin_types": [], "concerns": [], "price": None}


def test_facets_honour_the_other_catalog_filters() -> None:
    lab = BrandFactory.create(slug="lab")
    category = CategoryFactory.create(slug="serums")
    make(brand=lab, category=category, promo=True, quantity=3)
    make(brand=lab, quantity=0)
    assert names(facets({"category": "serums"})["brands"]) == [("lab", 1)]
    assert names(facets({"promo": "true"})["brands"]) == [("lab", 1)]
    assert names(facets({"in_stock": "true"})["brands"]) == [("lab", 1)]
    assert names(facets({"in_stock": "false"})["brands"]) == [("lab", 1)]
    assert names(facets({"search": "mahsulot"})["brands"]) == [("lab", 2)]
    assert error_of(app_client().get(FACETS, {"category": "nope"})) == ("category", "invalid_choice")
    assert error_of(app_client().get(FACETS, {"price_min": 5, "price_max": 1})) == ("price_max", "min_value")


def test_facets_are_cached_for_a_minute_and_cost_a_bounded_number_of_queries() -> None:
    lab = BrandFactory.create(slug="lab")
    dry, acne = SkinTypeFactory.create(), SkinConcernFactory.create()
    for _ in range(3):
        make(brand=lab, skin_types=(dry,), concerns=(acne,))

    def measure() -> int:
        with CaptureQueriesContext(connection) as captured:
            response = app_client().get(
                FACETS, {"brand": "lab", "skin_type": dry.slug, "concern": acne.slug, "in_stock": "true"}
            )
        assert response.status_code == 200
        assert response["Cache-Control"] == "public, max-age=60"
        return len(captured.captured_queries)

    small = measure()
    for _ in range(9):
        make(brand=lab, skin_types=(dry,), concerns=(acne,))
    assert measure() == small
    assert small <= 16, small


# --- suggestions --------------------------------------------------------------------------------------------


def suggest(q: str, **extra: Any) -> dict[str, Any]:
    response = app_client(**extra).get(SUGGEST, {"q": q})
    assert response.status_code == 200, response.data
    return dict(response.data)


def test_short_or_missing_terms_answer_three_empty_lists() -> None:
    make(name_uz="Serum")
    empty: dict[str, list[Any]] = {"products": [], "categories": [], "brands": []}
    assert suggest("") == empty
    assert suggest("s") == empty
    assert suggest(" s ") == empty
    assert suggest("''") == empty  # the search key of an apostrophe is empty
    assert app_client().get(SUGGEST).data == empty
    assert set(suggest("se")["products"][0]) == {
        "id",
        "slug",
        "name",
        "price",
        "main_image_thumbnail_url",
        "available",
    }


def test_suggestions_rank_by_similarity_then_prefix_then_name() -> None:
    close = make(name_uz="Serum", billz_name="X1")
    longer = make(name_uz="Hyaluron serum intensiv 30 ml", billz_name="X2")
    prefix = make(name_uz="Serumli krem", billz_name="X3")
    make(name_uz="Boshqa mahsulot", billz_name="X4")
    rows = suggest("serum")["products"]
    assert [row["id"] for row in rows][0] == close.pk  # the shortest text is the most similar
    assert {row["id"] for row in rows} == {close.pk, longer.pk, prefix.pk}
    assert rows[0]["slug"] == close.slug and rows[0]["price"] == close.price
    assert rows[0]["available"] == 10
    # the Uzbek apostrophe folds: kopik finds ko‘pik
    foam = make(name_uz="Yumshoq ko‘pik")
    assert [row["id"] for row in suggest("kopik")["products"]] == [foam.pk]
    assert [row["id"] for row in suggest("KOʻPIK")["products"]] == [foam.pk]


def test_suggestions_show_only_what_a_customer_may_see() -> None:
    visible = make(name_uz="Krem ko'rinadi")
    make(name_uz="Krem yashirin", status=enums.ProductStatus.HIDDEN)
    make(name_uz="Krem arzon", price=999)
    make(name_uz="Krem kategoriyasiz", category=None)
    make(name_uz="Krem nofaol", category=CategoryFactory.create(is_active=False))
    assert [row["id"] for row in suggest("krem")["products"]] == [visible.pk]
    empty = make(name_uz="Krem tugagan", quantity=0)
    rows = {row["id"]: row for row in suggest("krem")["products"]}
    assert rows[empty.pk]["available"] == 0


def test_suggestions_are_capped_at_six_products_and_three_names() -> None:
    for number in range(8):
        make(name_uz=f"Toner {number}")
    for number in range(5):
        CategoryFactory.create(slug=f"toner-cat-{number}", name_uz=f"Toner toifasi {number}", position=number)
        BrandFactory.create(slug=f"toner-brand-{number}", name_uz=f"Toner brendi {number}", position=number)
    body = suggest("toner")
    assert len(body["products"]) == 6 and len(body["categories"]) == 3 and len(body["brands"]) == 3
    assert [row["slug"] for row in body["categories"]] == ["toner-cat-0", "toner-cat-1", "toner-cat-2"]


def test_suggested_categories_and_brands_match_any_language_prefix_first() -> None:
    CategoryFactory.create(slug="a-cat", name_uz="Yuz kremi", name_ru="Крем для лица", position=0)
    CategoryFactory.create(slug="b-cat", name_uz="Kremlar", name_en="Creams", position=1)
    CategoryFactory.create(slug="off-cat", name_uz="Kremli", is_active=False, position=2)
    BrandFactory.create(slug="lab", name_uz="Glow Lab", name_ru="Глоу Лаб", position=0)
    BrandFactory.create(slug="hidden", name_uz="Glow Hidden", is_active=False, position=1)
    body = suggest("krem")
    assert [row["slug"] for row in body["categories"]] == ["b-cat", "a-cat"]  # the prefix match first
    assert body["brands"] == []
    assert suggest("ГЛОУ", HTTP_ACCEPT_LANGUAGE="ru")["brands"] == [{"slug": "lab", "name": "Глоу Лаб"}]
    assert suggest("glow")["brands"] == [{"slug": "lab", "name": "Glow Lab"}]  # inactive brands are skipped
    assert suggest("creams", HTTP_ACCEPT_LANGUAGE="en")["categories"] == [{"slug": "b-cat", "name": "Creams"}]


def test_suggest_costs_a_bounded_number_of_queries_and_is_cached() -> None:
    def measure() -> int:
        with CaptureQueriesContext(connection) as captured:
            response = app_client().get(SUGGEST, {"q": "serum"})
        assert response.status_code == 200 and response["Cache-Control"] == "public, max-age=30"
        return len(captured.captured_queries)

    for number in range(3):
        product = make(name_uz=f"Serum {number}")
        ProductImageFactory.create(product=product)
    small = measure()
    for number in range(9):
        product = make(name_uz=f"Serum plus {number}")
        ProductImageFactory.create(product=product)
    CategoryFactory.create(slug="serums", name_uz="Serumlar")
    BrandFactory.create(slug="serum-lab", name_uz="Serum Lab")
    assert measure() == small
    assert small <= 8, small


def test_suggest_has_its_own_throttle_scope(settings: Any) -> None:
    assert DEFAULT_THROTTLE_RATES["catalog_suggest"] == "120/min"
    settings.THROTTLE_RATES = {"catalog_suggest": "2/min", "public": "100/min", "public_ip": "100/min"}
    cache.clear()
    client = app_client()
    assert [client.get(SUGGEST, {"q": "serum"}).status_code for _ in range(3)] == [200, 200, 429]
    # another visitor (device) has its own bucket, and the other catalog routes are not counted against it
    assert app_client(fid="fid-other-0001").get(SUGGEST, {"q": "serum"}).status_code == 200
    assert client.get("/api/v1/catalog/categories/").status_code == 200
    cache.clear()
