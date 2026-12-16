"""Игровой день: «Открыть магазин» и перемотка."""

import json

from django.db.models import Count
from django.shortcuts import render
from django.views.decorators.http import require_POST

from .. import config
from ..models import CustomerVisit, RuleExecution
from ..services import reports, simulation
from ..services.replay import replay_data
from .common import form_int, game_required


def _changed(response, extra: dict | None = None):
    payload = {"state-changed": True}
    if extra:
        payload.update(extra)
    response["HX-Trigger-After-Settle"] = json.dumps(payload)
    return response


@require_POST
@game_required
def next_day(request):
    report = simulation.advance_day(request.game)
    request.game.refresh_from_db()
    context = {
        "report": report,
        "replay": replay_data(request.game, request.store, report.day),
        "next_day": report.day + 1,
    }
    # Шапку и сцену обновляет JS после анимации дня (событие state-changed),
    # чтобы покупатели «приходили» в утренний магазин, а не в вечерний.
    return render(request, "game/partials/day_report.html", context)


@require_POST
@game_required
def fast_forward(request):
    game = request.game
    total = max(1, min(form_int(request.POST, "days", 7), config.FAST_FORWARD_MAX))
    done = max(0, form_int(request.POST, "done", 0))
    from_day = form_int(request.POST, "from_day", game.day)
    ops_before = form_int(request.POST, "ops_before", game.op_seq)
    chunk = min(config.FAST_FORWARD_CHUNK, total - done)
    simulation.advance_days(game, chunk)
    done += chunk
    game.refresh_from_db()
    if done < total:
        context = {"total": total, "done": done, "from_day": from_day, "ops_before": ops_before, "percent": round(100 * done / total)}
        return _changed(render(request, "game/partials/fast_progress.html", context))
    to_day = game.day - 1
    period = reports.pnl(game, None, from_day, to_day)
    visits = CustomerVisit.objects.filter(store__game=game, day__gte=from_day, day__lte=to_day).aggregate(
        n=Count("id"), buyers=Count("operation")
    )
    rules_fired = RuleExecution.objects.filter(game=game, day__gte=from_day + 1, day__lte=game.day).count()
    context = {
        "period": period,
        "from_day": from_day,
        "to_day": to_day,
        "days": total,
        "visits": visits,
        "new_ops": game.op_seq - ops_before,
        "rules_fired": rules_fired,
        "series": reports.daily_series(game, None, from_day, to_day),
    }
    return _changed(render(request, "game/partials/fast_report.html", context))
