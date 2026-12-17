import csv

from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render

from ..models import Operation, OpKind, Product, Source
from ..services.checklist import mark
from ..services.journal import JournalFilter, filtered, totals
from .common import game_required

PER_PAGE = 50


@game_required
def journal(request):
    game = request.game
    mark(game, "journal")
    f = JournalFilter.from_params(request.GET)
    qs = filtered(game, f).select_related("store", "rule", "order").order_by("-seq")
    page = Paginator(qs, PER_PAGE).get_page(request.GET.get("page"))
    context = {
        "f": f,
        "page": page,
        "totals": totals(qs),
        "kinds": OpKind.choices,
        "sources": Source.choices,
        "products": Product.objects.filter(stage__lte=game.stage),
        "all_stores": game.stores.all(),
    }
    template = "game/partials/journal_table.html" if request.htmx and request.htmx.target == "journal-table" else "game/journal.html"
    return render(request, template, context)


@game_required
def operation_detail(request, op_id: int):
    op = get_object_or_404(
        Operation.objects.select_related("store", "rule__product", "order__supplier").prefetch_related("lines__product"),
        pk=op_id,
        game=request.game,
    )
    return render(request, "game/partials/op_detail.html", {"op": op})


@game_required
def journal_csv(request):
    f = JournalFilter.from_params(request.GET)
    qs = filtered(request.game, f).select_related("store").prefetch_related("lines__product").order_by("seq")
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="journal.csv"'
    response.write("﻿")  # чтобы Excel понял UTF-8
    writer = csv.writer(response, delimiter=";")
    writer.writerow([
        "№", "День", "Точка", "Тип", "Источник", "Описание", "Сумма, ₽", "Себестоимость, ₽",
        "Касса до, ₽", "Касса после, ₽", "Кошелёк до, ₽", "Кошелёк после, ₽", "Позиции (товар: кол-во, остаток до→после)",
    ])

    def rub(v):
        return "" if v is None else f"{v / 100:.2f}".replace(".", ",")

    for op in qs:
        lines = "; ".join(
            f"{line.product.name}: {line.qty} ({line.stock_before}→{line.stock_after})" for line in op.lines.all()
        )
        writer.writerow([
            op.seq, op.day, op.store.name, op.get_kind_display(), op.get_source_display(), op.description,
            rub(op.amount), rub(op.cogs), rub(op.cash_before), rub(op.cash_after),
            rub(op.wallet_before), rub(op.wallet_after), lines,
        ])
    return response
