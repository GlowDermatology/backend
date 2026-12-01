"""catalog 0017 (brands, skin types, concerns): constraints, the product links, the migration round trip, the
Billz sync leaving the attributes alone and the demo seed."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction

from glowderma.catalog import seeds, services
from glowderma.catalog.models import Brand, Product, SkinConcern, SkinType
from glowderma.catalog.seeds import seed_catalog
from glowderma.catalog.tests.factories import (
    BrandFactory,
    ProductFactory,
    ProductStockFactory,
    SkinConcernFactory,
    SkinTypeFactory,
)
from glowderma.core import seeding, timeutils
from glowderma.core.seeding import SeedContext
from glowderma.integrations.billz.ports import BillzProduct

FACTORIES = [
    ("brand", BrandFactory, Brand),
    ("skintype", SkinTypeFactory, SkinType),
    ("skinconcern", SkinConcernFactory, SkinConcern),
]


def violates(constraint: str, create: Any, **kwargs: Any) -> None:
    with pytest.raises(IntegrityError, match=constraint), transaction.atomic():
        create(**kwargs)


@pytest.mark.django_db
@pytest.mark.parametrize(("name", "factory", "model"), FACTORIES, ids=[f[0] for f in FACTORIES])
def test_attribute_constraints_and_defaults(name: str, factory: Any, model: Any) -> None:
    second = factory.create(slug="second", name_uz="Ikkinchi", position=1)
    first = factory.create(slug="first", name_uz="Birinchi", position=0)
    assert str(first) == "first: Birinchi"
    assert list(model.objects.all()) == [first, second]  # position, then id
    assert first.is_active and first.name_ru == "" and first.name_en == ""
    violates(f"catalog_{name}_slug_key", factory.create, slug="first")
    for bad in ("a", "UPPER", "with space", "under_score"):
        violates(f"{name}_slug_format", factory.create, slug=bad)
    for reserved in ("order", "none"):
        violates(f"{name}_slug_not_reserved", factory.create, slug=reserved)
    violates(f"{name}_name_uz_required", factory.create, slug="no-name", name_uz="")


@pytest.mark.django_db
def test_product_links_to_its_attributes() -> None:
    brand = BrandFactory.create()
    dry, oily = SkinTypeFactory.create(), SkinTypeFactory.create()
    acne = SkinConcernFactory.create()
    product = ProductFactory.create(brand=brand)
    product.skin_types.add(dry, oily)
    product.concerns.add(acne)
    assert list(brand.products.all()) == [product]
    assert set(dry.products.all()) == {product}
    assert list(acne.products.all()) == [product]
    # a brand's deletion never deletes products: the FK is SET_NULL (the admin refuses the delete anyway)
    brand.delete()
    product.refresh_from_db()
    assert product.brand_id is None
    # deleting a skin type removes only the link
    dry.delete()
    assert list(product.skin_types.all()) == [oily]
    assert Product.objects.filter(pk=product.pk).exists()


def index_names(table: str) -> set[str]:
    with connection.cursor() as cursor:
        cursor.execute("SELECT indexname FROM pg_indexes WHERE tablename = %s", [table])
        return {row[0] for row in cursor.fetchall()}


def table_names() -> set[str]:
    with connection.cursor() as cursor:
        return set(connection.introspection.table_names(cursor))


ATTRIBUTE_TABLES = {
    "catalog_brand",
    "catalog_skintype",
    "catalog_skinconcern",
    "catalog_product_skin_types",
    "catalog_product_concerns",
}


@pytest.mark.django_db(transaction=True)
def test_attributes_migration_round_trip() -> None:
    """0017 reverses (tables, the brand column and the price indexes go) and applies again."""
    assert ATTRIBUTE_TABLES <= table_names()
    assert {"catalog_product_price", "catalog_product_cat_price"} <= index_names("catalog_product")
    try:
        call_command("migrate", "catalog", "0016", verbosity=0)
        assert not (ATTRIBUTE_TABLES & table_names())
        assert not {"catalog_product_price", "catalog_product_cat_price"} & index_names("catalog_product")
        with connection.cursor() as cursor:
            columns = {
                c.name for c in connection.introspection.get_table_description(cursor, "catalog_product")
            }
        assert "brand_id" not in columns
    finally:
        call_command("migrate", "catalog", verbosity=0)
        # the app-scoped forward step leaves the dependent apps unapplied for the rest of the phase
        call_command("migrate", verbosity=0)
    assert ATTRIBUTE_TABLES <= table_names()
    assert {"catalog_product_price", "catalog_product_cat_price", "catalog_brand_position"} <= (
        index_names("catalog_product") | index_names("catalog_brand")
    )
    product = ProductFactory.create(brand=BrandFactory.create())
    assert product.brand is not None


# --- the Billz sync never touches the attributes -------------------------------------------------------


@pytest.mark.django_db
def test_a_billz_import_keeps_brand_skin_types_and_concerns() -> None:
    brand = BrandFactory.create()
    dry, acne = SkinTypeFactory.create(), SkinConcernFactory.create()
    product = ProductFactory.create(billz_id="4607012301", billz_name="OLD", volume="30 ml", brand=brand)
    product.skin_types.add(dry)
    product.concerns.add(acne)
    ProductStockFactory.create(product=product, quantity=1)
    row = BillzProduct("4607012301", "NEW NAME", "50 ml", 120_000, 9, timeutils.now())
    assert services.upsert_from_billz(row) == "updated"
    assert services.import_products(
        [BillzProduct("4607012301", "NEWER", "60 ml", 130_000, 3, timeutils.now())]
    )
    product.refresh_from_db()
    assert (product.billz_name, product.volume) == ("NEWER", "60 ml")  # Billz did write its own fields
    assert product.brand_id == brand.pk
    assert list(product.skin_types.all()) == [dry]
    assert list(product.concerns.all()) == [acne]
    # a product Billz creates starts without any
    services.upsert_from_billz(BillzProduct("4607019998", "BRAND NEW", "", None, 0, timeutils.now()))
    created = Product.objects.get(billz_id="4607019998")
    assert created.brand_id is None and not created.skin_types.exists() and not created.concerns.exists()


# --- the demo seed -----------------------------------------------------------------------------------

CONTEXT = SeedContext(anchor=datetime.fromisoformat(seeding.DEFAULT_ANCHOR), keep_open=True)


@pytest.mark.django_db
def test_the_seed_creates_the_attributes_and_tags_products_idempotently() -> None:
    seed_catalog(CONTEXT)
    assert Brand.objects.count() == 5
    assert list(SkinType.objects.order_by("position").values_list("slug", flat=True)) == [
        "normal",
        "dry",
        "oily",
        "combination",
        "sensitive",
    ]
    assert list(SkinConcern.objects.order_by("position").values_list("slug", flat=True)) == [
        "acne",
        "pigmentation",
        "ageing",
        "dehydration",
        "redness",
        "pores",
    ]
    oily = SkinType.objects.get(slug="oily")
    assert (oily.name_uz, oily.name_ru, oily.name_en) == ("Yog‘li", "Жирная", "Oily")
    categorised = Product.objects.filter(category__isnull=False)
    assert categorised.count() > 200
    assert not categorised.filter(brand__isnull=True).exists()
    assert not categorised.filter(skin_types__isnull=True).exists()
    assert not categorised.filter(concerns__isnull=True).exists()
    assert (
        Product.objects.filter(category__isnull=True, brand__isnull=False).count() == 0
    )  # new-from-Billz rows
    assert set(Product.objects.exclude(brand=None).values_list("brand__slug", flat=True)) == {
        brand[0] for brand in seeds.BRANDS
    }
    skin_links = Product.skin_types.through.objects.count()
    brands_before = dict(Product.objects.values_list("pk", "brand_id"))
    # a product staff edited (any tag present) is left alone by a re-run, and nothing is duplicated
    edited = categorised.first()
    assert edited is not None
    Product.objects.filter(pk=edited.pk).update(brand=None)
    edited.skin_types.clear()
    seed_catalog(CONTEXT)
    assert Product.skin_types.through.objects.count() == skin_links - 2
    assert dict(Product.objects.values_list("pk", "brand_id")) == {**brands_before, edited.pk: None}
    assert Brand.objects.count() == 5 and SkinType.objects.count() == 5 and SkinConcern.objects.count() == 6
    # a product with no tag at all is tagged again (a database seeded before the attributes existed)
    edited.concerns.clear()
    seed_catalog(CONTEXT)
    edited.refresh_from_db()
    assert edited.brand_id is not None and edited.skin_types.count() == 2 and edited.concerns.count() == 2
