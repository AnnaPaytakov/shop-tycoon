import pytest

from game import config
from game.services import adaptation, automation, checklist, simulation
from game.services.ledger import posting

from .helpers import stock_up

pytestmark = pytest.mark.django_db


def done(game):
    game.refresh_from_db()
    return {s.key for s in checklist.steps(game) if s.done}


def test_new_game_has_nothing_checked(game):
    assert done(game) == set()
    assert checklist.summary(game) == (0, 10)


def test_steps_are_checked_by_playing(client, game, store):
    stock_up(game, store, {"water": 20})
    assert "delivery" in done(game)

    with posting(game) as ledger:
        ledger.withdraw(store, 100 * config.RUB)
    assert "withdraw" in done(game)

    automation.create_default_rules(game)
    simulation.advance_day(game)
    simulation.advance_day(game)
    assert {"sale", "rule"} <= done(game)

    client.get("/journal/")
    assert "journal" in done(game)

    client.get("/reconcile/", {"run": "1"}, HTTP_HX_REQUEST="true")
    assert "reconcile" in done(game)

    client.get("/adaptation/")
    assert "adaptation" in done(game)

    adaptation.reset(game, store=store)
    assert "reset" in done(game)
    assert "big" not in done(game) and "growth" not in done(game)


def test_checklist_page_and_card(client, game):
    page = client.get("/check/").content.decode()
    assert "Как проверить задание" in page and "Принять поставку" in page
    assert "0/10" in client.get("/play/").content.decode()
    assert "Проверка задания" in client.get("/play/check/").content.decode()
