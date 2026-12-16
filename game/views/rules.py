"""Экран «Автоматизация»: правила автозаказа и лог срабатываний."""

from django import forms
from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from ..models import AutomationRule, Decision, OnShort, Product, RuleExecution, RuleMode, Supplier
from ..services import automation
from ..services.events import emit
from ..services.ledger import Ledger
from .common import game_required


class RuleForm(forms.Form):
    product = forms.ModelChoiceField(queryset=Product.objects.none(), label="Товар")
    scope = forms.ChoiceField(label="Где действует")
    supplier = forms.ModelChoiceField(queryset=Supplier.objects.none(), label="Поставщик")
    mode = forms.ChoiceField(choices=RuleMode.choices, label="Режим")
    threshold = forms.IntegerField(min_value=0, max_value=5000, initial=10, label="Порог, шт.")
    target = forms.IntegerField(min_value=1, max_value=5000, initial=30, label="Заказать до, шт.")
    safety_days = forms.IntegerField(min_value=0, max_value=14, initial=1, label="Страховой запас, дней")
    cover_days = forms.IntegerField(min_value=1, max_value=30, initial=3, label="Заказывать на, дней")
    on_short = forms.ChoiceField(choices=OnShort.choices, label="Если не хватает денег")
    priority = forms.IntegerField(min_value=0, max_value=999, initial=100, label="Приоритет (меньше — раньше)")

    def __init__(self, *args, game=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.game = game
        self.fields["product"].queryset = Product.objects.filter(stage__lte=game.stage)
        self.fields["supplier"].queryset = Supplier.objects.filter(stage__lte=game.stage)
        stores = list(game.stores.all())
        choices = [("all", "Во всех точках")] if len(stores) > 1 else []
        choices += [(str(s.number), s.name) for s in stores]
        self.fields["scope"].choices = choices

    def clean(self):
        data = super().clean()
        if data.get("mode") == RuleMode.FIXED and data.get("threshold") is not None and data.get("target") is not None:
            if data["target"] <= data["threshold"]:
                self.add_error("target", "«Заказать до» должно быть больше порога, иначе заказ ничего не пополнит.")
        if data.get("mode") == RuleMode.FORECAST and data.get("safety_days") is not None and data.get("cover_days") is not None:
            if data["cover_days"] <= data["safety_days"]:
                self.add_error("cover_days", "Дней покрытия должно быть больше, чем страховых дней.")
        return data

    def apply(self, rule: AutomationRule) -> AutomationRule:
        d = self.cleaned_data
        rule.product = d["product"]
        rule.supplier = d["supplier"]
        rule.store = None if d["scope"] == "all" else self.game.stores.get(number=int(d["scope"]))
        for key in ("mode", "threshold", "target", "safety_days", "cover_days", "on_short", "priority"):
            setattr(rule, key, d[key])
        return rule


def _initial(rule: AutomationRule | None, request) -> dict:
    if rule is None:
        covered = AutomationRule.objects.filter(game=request.game, archived=False).values_list("product_id", flat=True)
        first_free = Product.objects.filter(stage__lte=request.game.stage).exclude(pk__in=list(covered)).first()
        return {"scope": str(request.store.number), "mode": RuleMode.FORECAST, "on_short": OnShort.PARTIAL,
                "supplier": automation.best_supplier(request.game), "product": first_free}
    return {
        "product": rule.product, "supplier": rule.supplier, "mode": rule.mode,
        "scope": "all" if rule.store_id is None else str(rule.store.number),
        "threshold": rule.threshold, "target": rule.target, "safety_days": rule.safety_days,
        "cover_days": rule.cover_days, "on_short": rule.on_short, "priority": rule.priority,
    }


@game_required
def rules_page(request, form=None, editing=None):
    game = request.game
    if editing is None and request.GET.get("edit"):
        editing = get_object_or_404(AutomationRule, pk=request.GET["edit"], game=game, archived=False)
    if form is None:
        form = RuleForm(initial=_initial(editing, request), game=game)
    rules = list(AutomationRule.objects.filter(game=game, archived=False).select_related("product", "supplier", "store"))
    stats = automation.rule_stats(game)
    decision = request.GET.get("decision", "")
    log = RuleExecution.objects.filter(game=game).select_related("store", "product", "order", "rule")
    if decision in Decision.values:
        log = log.filter(decision=decision)
    page = Paginator(log, 30).get_page(request.GET.get("page"))
    context = {
        "rules": [(r, stats.get(r.pk, {})) for r in rules],
        "form": form,
        "editing": editing,
        "page": page,
        "decision": decision,
        "decisions": Decision.choices,
        "multi": game.stores.count() > 1,
    }
    return render(request, "game/rules.html", context)


@require_POST
@game_required
def rule_save(request, rule_id=None):
    game = request.game
    rule = get_object_or_404(AutomationRule, pk=rule_id, game=game) if rule_id else AutomationRule(game=game, created_day=game.day)
    form = RuleForm(request.POST, game=game)
    if not form.is_valid():
        return rules_page(request, form=form, editing=rule if rule_id else None)
    created = rule.pk is None
    form.apply(rule).save()
    emit(game, "rule", "🤖", f"Правило {'создано' if created else 'изменено'}: {rule.product.name} — {rule.get_mode_display().lower()}.")
    messages.success(request, "Правило сохранено. Оно проверит остатки завтра утром.")
    return redirect("rules")


@require_POST
@game_required
def rule_toggle(request, rule_id):
    rule = get_object_or_404(AutomationRule, pk=rule_id, game=request.game)
    rule.enabled = not rule.enabled
    rule.save(update_fields=["enabled"])
    return redirect("rules")


@require_POST
@game_required
def rule_delete(request, rule_id):
    rule = get_object_or_404(AutomationRule, pk=rule_id, game=request.game)
    if rule.orders.exists() or rule.operations.exists():
        # Правило уже создавало заказы — журнал ссылается на него, поэтому
        # оно не удаляется, а уходит в архив (выключенным).
        rule.archived = True
        rule.enabled = False
        rule.save(update_fields=["archived", "enabled"])
    else:
        rule.delete()
    messages.success(request, "Правило удалено.")
    return redirect("rules")


@require_POST
@game_required
def rules_quick(request):
    count = automation.create_default_rules(request.game)
    messages.success(request, f"Создано правил: {count}." if count else "На все товары уже есть правила.")
    return redirect("rules")


@require_POST
@game_required
def rule_preview(request):
    game = request.game
    form = RuleForm(request.POST, game=game)
    if not form.is_valid():
        return render(request, "game/partials/rule_preview.html", {"errors": form.errors})
    rule = form.apply(AutomationRule(game=game))
    ledger = Ledger(game)
    stores = [rule.store] if rule.store else list(game.stores.all())
    previews = [p for p in (automation.evaluate(ledger, rule, s) for s in stores) if p]
    return render(request, "game/partials/rule_preview.html", {"previews": previews, "rule": rule})
