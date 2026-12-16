import pytest

from game import config
from game.models import Game, Operation, OpKind, StockItem

pytestmark = pytest.mark.django_db
HX = {"HTTP_HX_REQUEST": "true"}


def test_root_redirects_to_new_game_without_save(client):
    response = client.get("/")
    assert response.status_code == 302
    assert response.url.endswith("/new/")


def test_new_game_form_creates_game(client):
    response = client.post("/new/", {"name": "Тест", "store_name": "Мой ларёк", "seed": "7"})
    assert response.status_code == 302
    game = Game.objects.get()
    assert game.seed == 7
    page = client.get("/play/")
    assert page.status_code == 200
    assert "Мой ларёк" in page.content.decode()


def test_buy_and_sell_through_ui(client, game, store, products, suppliers):
    water = products["water"]
    response = client.post(
        "/act/buy/", {"supplier": suppliers["market"].pk, f"qty_{water.pk}": "10"}, **HX
    )
    body = response.content.decode()
    assert "Товар закуплен" in body
    assert "state-changed" in response["HX-Trigger"]
    assert StockItem.objects.get(store=store, product=water).qty == 10

    response = client.post("/act/sell/", {f"qty_{water.pk}": "4"}, **HX)
    assert "Продано" in response.content.decode()
    sale = Operation.objects.get(kind=OpKind.SALE)
    assert sale.lines.get().stock_after == 6


def test_selling_missing_goods_shows_error_and_changes_nothing(client, game, store, products):
    chips = products["chips"]
    count = Operation.objects.count()
    response = client.post("/act/sell/", {f"qty_{chips.pk}": "1"}, **HX)
    body = response.content.decode()
    assert "Не получилось" in body
    assert "только 0" in body
    assert "HX-Trigger" not in response
    assert Operation.objects.count() == count


def test_buy_without_money_explains_how_much_is_affordable(client, game, store, products, suppliers):
    cheese = products["cheese"]
    response = client.post("/act/buy/", {"supplier": suppliers["market"].pk, f"qty_{cheese.pk}": "1"}, **HX)
    # Сыр на ларьке недоступен: его нет в ассортименте.
    assert "нет в ассортименте" in response.content.decode()
    chips = products["chips"]
    response = client.post("/act/buy/", {"supplier": suppliers["market"].pk, f"qty_{chips.pk}": "150"}, **HX)
    body = response.content.decode()
    assert "Не хватает денег" in body
    assert "можно купить 83 шт." in body  # 5000 ₽ / 60 ₽


def test_withdraw_goes_to_owner_wallet(client, game, store):
    response = client.post("/act/withdraw/", {"amount": "1 000"}, **HX)
    assert "Деньги у вас в кошельке" in response.content.decode()
    game.refresh_from_db()
    assert game.owner_wallet == 1_000 * config.RUB


def test_price_change(client, game, store, products):
    water = products["water"]
    response = client.post("/act/price/", {"product": water.pk, "price": "45"}, **HX)
    assert "Новая цена" in response.content.decode()
    assert StockItem.objects.get(store=store, product=water).price == 45 * config.RUB
    response = client.post("/act/price/", {"product": water.pk, "price": "1"}, **HX)
    assert "должна быть от" in response.content.decode()


def test_journal_filters_detail_and_csv(client, game, store, products, suppliers):
    water = products["water"]
    client.post("/act/buy/", {"supplier": suppliers["market"].pk, f"qty_{water.pk}": "5"}, **HX)
    client.post("/act/sell/", {f"qty_{water.pk}": "2"}, **HX)
    page = client.get("/journal/")
    assert page.status_code == 200
    assert "Стартовый капитал" in page.content.decode()

    only_sales = client.get("/journal/", {"kind": "sale"}).content.decode()
    assert "Продажа у прилавка" in only_sales
    assert "Стартовый капитал: личные" not in only_sales

    sale = Operation.objects.get(kind=OpKind.SALE)
    detail = client.get(f"/journal/{sale.pk}/", **HX).content.decode()
    assert "5 → <b>3</b>" in detail

    csv_response = client.get("/journal/export.csv")
    assert csv_response.status_code == 200
    assert "Продажа у прилавка" in csv_response.content.decode("utf-8-sig")


def test_pages_render(client, game):
    for url in ["/play/", "/play/scene/", "/play/panels/", "/hud/", "/feed/", "/journal/", "/new/"]:
        assert client.get(url).status_code == 200, url
