import pytest
from django.db import IntegrityError, transaction

from game import config
from game.models import Game, Operation, OpKind, Product, Source, StockItem, Store, Supplier

pytestmark = pytest.mark.django_db


def test_catalog_is_synced_after_migrations():
    assert Product.objects.count() == len(config.PRODUCTS)
    assert Supplier.objects.count() == len(config.SUPPLIERS)
    water = Product.objects.get(code="water")
    assert water.base_cost == 20 * config.RUB


def test_supplier_unit_cost_uses_integer_kopecks():
    distributor = Supplier.objects.get(code="distributor")
    coffee = Product.objects.get(code="coffee")
    assert distributor.unit_cost(coffee) == coffee.base_cost * 85 // 100
    assert isinstance(distributor.unit_cost(coffee), int)


def _store():
    game = Game.objects.create(name="Тест", seed=1)
    return Store.objects.create(game=game, number=1, name="Ларёк", district="metro")


def test_database_rejects_negative_stock():
    store = _store()
    product = Product.objects.first()
    with pytest.raises(IntegrityError), transaction.atomic():
        StockItem.objects.create(store=store, product=product, qty=-1, price=100)


def test_database_rejects_broken_cash_arithmetic():
    store = _store()
    with pytest.raises(IntegrityError), transaction.atomic():
        Operation.objects.create(
            game=store.game, store=store, seq=1, day=1, kind=OpKind.SALE, source=Source.PLAYER,
            amount=100, cash_delta=100, cash_before=0, cash_after=99, description="сломано",
        )
