from django.urls import path

from .views import actions, day, journal, play, purchases, rules

urlpatterns = [
    path("", play.home, name="home"),
    path("new/", play.new_game_view, name="new_game"),
    path("play/", play.play, name="play"),
    path("play/scene/", play.scene, name="scene"),
    path("play/panels/", play.panels, name="panels"),
    path("play/daybar/", play.daybar, name="daybar"),
    path("hud/", play.hud, name="hud"),
    path("day/next/", day.next_day, name="day_next"),
    path("day/fast/", day.fast_forward, name="day_fast"),
    path("feed/", play.feed, name="feed"),
    path("act/buy/", actions.buy, name="act_buy"),
    path("act/sell/", actions.sell, name="act_sell"),
    path("act/withdraw/", actions.withdraw, name="act_withdraw"),
    path("act/invest/", actions.invest, name="act_invest"),
    path("act/transfer/", actions.transfer, name="act_transfer"),
    path("act/price/", actions.set_price, name="act_price"),
    path("act/order/<int:order_id>/cancel/", actions.cancel_order, name="act_cancel_order"),
    path("purchases/", purchases.purchases, name="purchases"),
    path("rules/", rules.rules_page, name="rules"),
    path("rules/new/", rules.rule_save, name="rule_create"),
    path("rules/<int:rule_id>/", rules.rule_save, name="rule_edit"),
    path("rules/<int:rule_id>/toggle/", rules.rule_toggle, name="rule_toggle"),
    path("rules/<int:rule_id>/delete/", rules.rule_delete, name="rule_delete"),
    path("rules/quick/", rules.rules_quick, name="rules_quick"),
    path("rules/preview/", rules.rule_preview, name="rule_preview"),
    path("journal/", journal.journal, name="journal"),
    path("journal/export.csv", journal.journal_csv, name="journal_csv"),
    path("journal/<int:op_id>/", journal.operation_detail, name="operation_detail"),
]
