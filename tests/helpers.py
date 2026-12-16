import hashlib

from game.models import Operation, OperationLine, Supplier
from game.services.ledger import posting
from game.services.orders import place_order


def journal_hash(game) -> str:
    """Отпечаток журнала без id, времени и текстов (в описаниях есть номера
    заказов из базы): одинаков для одинаковых игр."""
    h = hashlib.sha256()
    for row in Operation.objects.filter(game=game).order_by("seq").values_list(
        "seq", "day", "store__number", "kind", "source", "category", "amount", "cogs",
        "cash_before", "cash_after", "wallet_before", "wallet_after",
    ):
        h.update(repr(row).encode())
    for row in OperationLine.objects.filter(operation__game=game).order_by("operation__seq", "id").values_list(
        "operation__seq", "product__code", "qty", "unit_price", "amount", "cost_amount", "stock_before", "stock_after"
    ):
        h.update(repr(row).encode())
    return h.hexdigest()


def stock_up(game, store, qty: dict[str, int]):
    """Закупка на оптовом рынке по кодам товаров."""
    from game.models import Product

    market = Supplier.objects.get(code="market")
    products = {p.code: p for p in Product.objects.all()}
    with posting(game) as ledger:
        place_order(ledger, store, market, [(products[c], q) for c, q in qty.items()])
