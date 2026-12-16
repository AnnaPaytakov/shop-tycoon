import pytest

from game import config
from game.models import OpKind
from game.services import automation, reports, simulation
from game.services.journal import JournalFilter, filtered, totals
from game.services.ledger import posting
from game.services.reconcile import reconcile

pytestmark = pytest.mark.django_db
RUB = config.RUB


@pytest.fixture
def played(game, store):
    automation.create_default_rules(game)
    for day in range(10):
        simulation.advance_day(game)
        if day == 5:
            with posting(game) as ledger:
                ledger.withdraw(store, 500 * RUB)
    game.refresh_from_db()
    return game


def test_journal_totals_match_report_for_same_filter(played):
    game = played
    report = reports.pnl(game, None, 3, 8)
    t = totals(filtered(game, JournalFilter(day_from=3, day_to=8)))
    assert t["revenue"] == report.revenue
    assert t["cogs"] == report.cogs
    assert t["expenses"] == report.expenses
    assert t["result"] == report.result
    assert t["withdrawals"] == report.withdrawals == 500 * RUB
    assert t["cash"] == report.cash_end - report.cash_start


def test_reports_are_additive_over_periods(played):
    game = played
    whole = reports.pnl(game, None, 1, 10)
    parts = [reports.pnl(game, None, a, b) for a, b in [(1, 3), (4, 7), (8, 10)]]
    for field in ("revenue", "cogs", "expenses", "purchases", "withdrawals", "result"):
        assert sum(getattr(p, field) for p in parts) == getattr(whole, field), field
    assert parts[0].cash_end == parts[1].cash_start
    assert parts[1].inventory_end == parts[2].inventory_start


def test_withdrawal_does_not_change_result(played):
    game = played
    report = reports.pnl(game, None, 7, 7)  # вывод сделан утром 7-го дня
    assert report.withdrawals == 500 * RUB
    assert report.result == report.revenue - report.cogs - report.expenses
    assert report.cash_bridge_end == report.cash_end


def test_daily_series_matches_period_report(played):
    game = played
    series = reports.daily_series(game, None, 1, 10)
    report = reports.pnl(game, None, 1, 10)
    assert sum(d["result"] for d in series) == report.result
    assert series[-1]["cash"] == report.cash_end


def test_full_reconcile_after_play(played):
    result = reconcile(played)
    assert result.ok, result.problems
    assert {c.code for c in result.checks} >= {"reports", "cash_chain", "stock_chain", "conservation", "rules", "orders"}


def test_products_page_filters(client, played):
    page = client.get("/products/").content.decode()
    assert "Вода 0,5 л" in page and "Запас по себестоимости" in page
    found = client.get("/products/", {"q": "чипс"}).content.decode()
    assert "Чипсы" in found and "Жвачка" not in found
    assert client.get("/products/", {"status": "out", "sort": "sold"}).status_code == 200
    partial = client.get("/products/", {"q": "вода"}, HTTP_HX_REQUEST="true", HTTP_HX_TARGET="products-table")
    assert "<html" not in partial.content.decode()


def test_finance_page_and_links(client, played):
    page = client.get("/finance/", {"period": "7"}).content.decode()
    assert "Результат за период" in page and "Кошелёк владельца" in page
    assert "kind=sale" in page
    assert "Мост сходится" in page
    assert client.get("/finance/", {"period": "all"}).status_code == 200
    expense_link = client.get("/journal/", {"kind": "expense", "category": "rent"}).content.decode()
    assert "Аренда места" in expense_link


def test_reconcile_page(client, played):
    assert "Проверить сейчас" in client.get("/reconcile/").content.decode()
    result = client.get("/reconcile/", {"run": "1"}, HTTP_HX_REQUEST="true").content.decode()
    assert "Всё сходится" in result


def test_journal_kind_filter_excludes_other_kinds(played):
    qs = filtered(played, JournalFilter(kind=OpKind.EXPENSE))
    assert qs.exists() and not qs.exclude(kind=OpKind.EXPENSE).exists()
