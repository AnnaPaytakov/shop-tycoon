import pytest

from game.models import Product, Store, Supplier
from game.services.setup import new_game


@pytest.fixture
def game(db):
    return new_game(name="Тестовый бизнес", seed=42)


@pytest.fixture
def store(game) -> Store:
    return game.stores.get(number=1)


@pytest.fixture
def products(db) -> dict[str, Product]:
    return {p.code: p for p in Product.objects.all()}


@pytest.fixture
def suppliers(db) -> dict[str, Supplier]:
    return {s.code: s for s in Supplier.objects.all()}


def refresh(*objs):
    for obj in objs:
        obj.refresh_from_db()
