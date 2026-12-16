"""Админка только для просмотра: журнал и балансы меняются исключительно
через игру (сервис учёта), поэтому здесь всё доступно лишь на чтение."""

from django.contrib import admin

from . import models


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class OperationLineInline(admin.TabularInline):
    model = models.OperationLine
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(models.Operation)
class OperationAdmin(ReadOnlyAdmin):
    list_display = ("seq", "day", "store", "kind", "source", "amount", "cash_before", "cash_after", "description")
    list_filter = ("kind", "source", "store")
    search_fields = ("description",)
    inlines = [OperationLineInline]


for model in (
    models.Product,
    models.Supplier,
    models.Game,
    models.Store,
    models.StockItem,
    models.PurchaseOrder,
    models.CustomerVisit,
    models.GameEvent,
    models.AutomationRule,
    models.RuleExecution,
    models.AdaptiveParam,
    models.AdaptationLog,
):
    admin.site.register(model, ReadOnlyAdmin)
