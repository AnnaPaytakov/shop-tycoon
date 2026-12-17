import pytest
from django.test import Client

from game import config
from game.models import Game
from game.services.reconcile import reconcile
from game.services.setup import new_game

pytestmark = pytest.mark.django_db
HX = {"HTTP_HX_REQUEST": "true"}


@pytest.fixture
def multiplayer(settings):
    settings.SHOP_MULTIPLAYER = True
    settings.SHOP_MAX_GAMES = 3


def test_each_visitor_gets_own_game(multiplayer, client):
    other = Client()
    client.post("/new/", {"name": "A", "store_name": "Ларёк Анны"})
    other.post("/new/", {"name": "B", "store_name": "Ларёк Бориса"})
    assert Game.objects.count() == 2
    assert "Ларёк Анны" in client.get("/play/").content.decode()
    assert "Ларёк Бориса" in other.get("/play/").content.decode()

    client.post("/new/", {"name": "A2", "store_name": "Второй ларёк"})
    assert Game.objects.count() == 2  # прежняя игра A удалена, игра B на месте
    assert Game.objects.filter(name="B").exists()
    assert "Ларёк Бориса" in other.get("/play/").content.decode()


def test_visitor_without_game_starts_new_one(multiplayer, client, game):
    response = client.get("/play/")
    assert response.status_code == 302 and response.url.endswith("/new/")


def test_oldest_games_are_pruned(multiplayer):
    for i in range(5):
        new_game(name=f"Игра {i}")
    assert Game.objects.count() == 3
    assert set(Game.objects.values_list("name", flat=True)) == {"Игра 2", "Игра 3", "Игра 4"}


def test_local_mode_shows_game_created_by_command(client, game):
    assert client.get("/play/").status_code == 200


def test_demo_network_is_built_in_chunks(client, monkeypatch):
    monkeypatch.setattr(config, "DEMO_DAYS", 10)
    page = client.post("/new/demo/").content.decode()
    assert "Строим демо-сеть: 0 из 10" in page
    step = client.post("/demo/build/", {"total": "10", "done": "0"}, **HX)
    assert "5 из 10" in step.content.decode()
    last = client.post("/demo/build/", {"total": "10", "done": "5"}, **HX)
    assert last["HX-Redirect"] == "/play/"
    game = Game.objects.get()
    assert game.day == 11 and game.op_seq > 100
    assert reconcile(game).ok
