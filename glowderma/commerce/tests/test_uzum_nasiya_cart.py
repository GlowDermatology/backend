"""The Uzum Nasiya cart builder (``commerce.uzum_nasiya_flow.build_cart``): a pure function, so these tests
need no database. Whatever the order, the lines add up to its total to the so'm and no price is negative."""

from __future__ import annotations

import random

import pytest

from glowderma.commerce.uzum_nasiya_flow import (
    DELIVERY_LINE_NAME,
    CartItem,
    CartLine,
    CartNotRepresentable,
    build_cart,
)


def item(product_id: int, quantity: int, unit_price: int, name: str = "") -> CartItem:
    return CartItem(product_id, name or f"product {product_id}", quantity, unit_price)


def total_of(lines: list[CartLine]) -> int:
    return sum(line.price * line.amount for line in lines)


def test_one_line_per_item_with_the_snapshot_price() -> None:
    lines = build_cart([item(1, 2, 50_000), item(2, 1, 30_000)], delivery_fee=0, cashback_used=0)
    assert lines == [
        CartLine("product 1", 50_000, 2, 1),
        CartLine("product 2", 30_000, 1, 2),
    ]


def test_a_delivery_line_is_added_for_a_fee() -> None:
    lines = build_cart([item(1, 1, 100_000)], delivery_fee=25_000, cashback_used=0)
    assert lines[-1] == CartLine(DELIVERY_LINE_NAME, 25_000, 1, None)
    assert total_of(lines) == 125_000


def test_no_delivery_line_without_a_fee() -> None:
    lines = build_cart([item(1, 1, 100_000)], delivery_fee=0, cashback_used=0)
    assert [line.product_id for line in lines] == [1]


def test_cashback_is_spread_proportionally_over_the_goods_and_never_touches_delivery() -> None:
    lines = build_cart([item(1, 1, 100_000), item(2, 1, 300_000)], delivery_fee=20_000, cashback_used=40_000)
    assert lines == [
        CartLine("product 1", 90_000, 1, 1),
        CartLine("product 2", 270_000, 1, 2),
        CartLine(DELIVERY_LINE_NAME, 20_000, 1, None),
    ]
    assert total_of(lines) == 100_000 + 300_000 + 20_000 - 40_000


def test_the_rounding_remainder_lands_on_the_largest_line() -> None:
    # 100 spread over 3 equal lines of 1000: 33 + 33 + 33 and the remaining 1 goes to the first (largest, tie
    # broken by position)
    lines = build_cart(
        [item(1, 1, 1000), item(2, 1, 1000), item(3, 1, 1000)], delivery_fee=0, cashback_used=100
    )
    assert [line.price for line in lines] == [1000 - 34, 1000 - 33, 1000 - 33]
    assert total_of(lines) == 3000 - 100


def test_a_line_that_cannot_be_split_evenly_becomes_two_lines() -> None:
    # 3 units at 1000, cashback 1: net 2999 is not a multiple of 3 -> 1 unit at 999 and 2 at 1000
    lines = build_cart([item(1, 3, 1000)], delivery_fee=0, cashback_used=1)
    assert lines == [CartLine("product 1", 999, 1, 1), CartLine("product 1", 1000, 2, 1)]
    assert total_of(lines) == 2999


def test_a_net_amount_below_the_quantity_is_one_unit() -> None:
    lines = build_cart([item(1, 5, 1)], delivery_fee=0, cashback_used=1)  # net 4 for 5 units
    assert lines == [CartLine("product 1", 4, 1, 1)]


def test_a_line_that_nets_to_zero_is_left_out() -> None:
    lines = build_cart([item(1, 1, 1000), item(2, 1, 5000)], delivery_fee=0, cashback_used=1000)
    assert total_of(lines) == 5000
    assert all(line.price > 0 for line in lines)


def test_cashback_covering_the_goods_leaves_the_delivery_line_only() -> None:
    lines = build_cart([item(1, 2, 1000)], delivery_fee=7000, cashback_used=2000)
    assert lines == [CartLine(DELIVERY_LINE_NAME, 7000, 1, None)]


def test_nothing_to_pay_is_not_representable() -> None:
    with pytest.raises(CartNotRepresentable):
        build_cart([item(1, 1, 1000)], delivery_fee=0, cashback_used=1000)


def test_cashback_above_the_goods_is_refused() -> None:
    with pytest.raises(CartNotRepresentable):
        build_cart([item(1, 1, 1000)], delivery_fee=500, cashback_used=1001)


@pytest.mark.parametrize(("fee", "cashback"), [(-1, 0), (0, -1)])
def test_negative_amounts_are_refused(fee: int, cashback: int) -> None:
    with pytest.raises(CartNotRepresentable):
        build_cart([item(1, 1, 1000)], delivery_fee=fee, cashback_used=cashback)


def test_the_sum_invariant_holds_for_random_carts() -> None:
    rng = random.Random(20261206)  # noqa: S311 - a reproducible test fixture, not a secret
    built = 0
    for _ in range(3000):
        count = rng.randint(1, 6)
        items = [item(n, rng.randint(1, 9), rng.randint(1, 400_000)) for n in range(1, count + 1)]
        subtotal = sum(i.quantity * i.unit_price for i in items)
        cashback = rng.choice([0, rng.randint(0, subtotal), subtotal, max(subtotal - 1, 0)])
        fee = rng.choice([0, 0, rng.randint(1, 60_000)])
        try:
            lines = build_cart(items, delivery_fee=fee, cashback_used=cashback)
        except CartNotRepresentable:
            assert subtotal + fee - cashback == 0  # the only cart that cannot be written: nothing to pay
            continue
        built += 1
        assert total_of(lines) == subtotal + fee - cashback
        assert all(line.price > 0 and line.amount > 0 for line in lines)
    assert built > 2000


def test_the_split_is_deterministic() -> None:
    items = [item(1, 3, 3333), item(2, 4, 777), item(3, 1, 101)]
    first = build_cart(items, delivery_fee=1234, cashback_used=999)
    assert build_cart(items, delivery_fee=1234, cashback_used=999) == first
