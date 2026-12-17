"""Модель данных игры.

Источник правды — журнал операций (`Operation` + `OperationLine`). Поля
`Store.cash`, `StockItem.qty`, `StockItem.cost_value` и `Game.owner_wallet` —
кэш текущих балансов: их меняет только `game.services.ledger`, а
`game.services.reconcile` проверяет, что они совпадают с журналом.

Все денежные поля — целые копейки.
"""

from django.db import models
from django.db.models import F, Q

from . import config


class Stage(models.IntegerChoices):
    KIOSK = config.KIOSK, "Ларёк"
    SHOP = config.SHOP, "Магазин"
    CHAIN = config.CHAIN, "Торговая сеть"


# --- Справочники ----------------------------------------------------------


class Product(models.Model):
    code = models.SlugField(unique=True)
    name = models.CharField(max_length=80)
    emoji = models.CharField(max_length=16)
    category = models.CharField(max_length=20)
    unit = models.CharField(max_length=10, default="шт")
    base_cost = models.BigIntegerField("базовая закупочная цена")
    market_price = models.BigIntegerField("рыночная цена")
    appeal = models.FloatField("привлекательность")
    elasticity = models.FloatField("эластичность по цене")
    stage = models.PositiveSmallIntegerField(choices=Stage.choices)
    sort = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort", "id"]
        verbose_name = "товар"
        verbose_name_plural = "товары"

    def __str__(self):
        return f"{self.emoji} {self.name}"

    @property
    def category_name(self):
        return config.CATEGORIES.get(self.category, self.category)


class Supplier(models.Model):
    code = models.SlugField(unique=True)
    name = models.CharField(max_length=80)
    emoji = models.CharField(max_length=16)
    lead_days = models.PositiveSmallIntegerField()
    price_pct = models.PositiveSmallIntegerField()
    min_batch = models.PositiveIntegerField()
    stage = models.PositiveSmallIntegerField(choices=Stage.choices)
    note = models.CharField(max_length=200, blank=True)
    sort = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort", "id"]
        verbose_name = "поставщик"
        verbose_name_plural = "поставщики"

    def __str__(self):
        return f"{self.emoji} {self.name}"

    def unit_cost(self, product: Product) -> int:
        """Цена за штуку у этого поставщика, копейки (округление вниз)."""
        return product.base_cost * self.price_pct // 100


# --- Состояние игры -------------------------------------------------------


class Game(models.Model):
    name = models.CharField("название бизнеса", max_length=80)
    seed = models.BigIntegerField()
    day = models.PositiveIntegerField(default=1)
    stage = models.PositiveSmallIntegerField(choices=Stage.choices, default=Stage.KIOSK)
    stage_since = models.PositiveIntegerField("день перехода на этап", default=1)
    owner_wallet = models.BigIntegerField("кошелёк владельца", default=0)
    op_seq = models.BigIntegerField("последний номер операции", default=0)
    adaptation_paused = models.BooleanField(default=False)
    flags = models.JSONField("отметки чек-листа проверки", default=dict, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen = models.DateTimeField("последний визит", null=True, blank=True)

    class Meta:
        verbose_name = "игра"
        verbose_name_plural = "игры"
        constraints = [
            models.CheckConstraint(condition=Q(owner_wallet__gte=0), name="wallet_not_negative"),
        ]

    def __str__(self):
        return f"{self.name} (день {self.day})"

    @property
    def stage_name(self):
        return config.STAGE_NAMES[self.stage]


class StoreFormat(models.TextChoices):
    KIOSK = "kiosk", "Ларёк"
    SHOP = "shop", "Магазин"


class Store(models.Model):
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="stores")
    number = models.PositiveSmallIntegerField()
    name = models.CharField(max_length=80)
    district = models.CharField(max_length=20)
    fmt = models.CharField(max_length=10, choices=StoreFormat.choices, default=StoreFormat.KIOSK)
    opened_day = models.PositiveIntegerField(default=1)
    cash = models.BigIntegerField("касса", default=0)

    class Meta:
        ordering = ["number"]
        verbose_name = "точка"
        verbose_name_plural = "точки"
        constraints = [
            models.UniqueConstraint(fields=["game", "number"], name="store_number_unique"),
        ]

    def __str__(self):
        return self.name

    @property
    def format_spec(self) -> config.FormatSpec:
        return config.FORMATS[self.fmt]

    @property
    def district_spec(self) -> config.DistrictSpec:
        return config.DISTRICTS[self.district]

    @property
    def capacity(self) -> int:
        return self.format_spec.capacity


class StockItem(models.Model):
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="stock")
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    qty = models.IntegerField("остаток", default=0)
    cost_value = models.BigIntegerField("стоимость запаса", default=0)
    price = models.BigIntegerField("цена продажи")
    listed = models.BooleanField("в ассортименте", default=True)

    class Meta:
        ordering = ["product__sort", "product_id"]
        verbose_name = "позиция склада"
        verbose_name_plural = "склад"
        constraints = [
            models.UniqueConstraint(fields=["store", "product"], name="stock_item_unique"),
            models.CheckConstraint(condition=Q(qty__gte=0), name="stock_qty_not_negative"),
            models.CheckConstraint(condition=Q(cost_value__gte=0), name="stock_cost_not_negative"),
            models.CheckConstraint(condition=Q(price__gt=0), name="stock_price_positive"),
        ]

    def __str__(self):
        return f"{self.store}: {self.product} × {self.qty}"

    @property
    def avg_cost(self) -> int | None:
        """Средняя себестоимость штуки, копейки (для показа)."""
        if self.qty == 0:
            return None
        return self.cost_value // self.qty


# --- Заказы поставщикам ---------------------------------------------------


class Source(models.TextChoices):
    PLAYER = "player", "Игрок"
    CUSTOMERS = "customers", "Покупатели"
    RULE = "rule", "Правило"
    SYSTEM = "system", "Система"


class OrderStatus(models.TextChoices):
    PENDING = "pending", "В пути"
    RECEIVED = "received", "Получен"
    PARTIAL = "partial", "Получен частично"
    CANCELLED = "cancelled", "Отменён"


class PurchaseOrder(models.Model):
    """Заказ поставщику. Сам по себе не двигает деньги и товар: это делает
    операция «Поставка» в момент прихода."""

    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="orders")
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="orders")
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT)
    created_day = models.PositiveIntegerField()
    eta_day = models.PositiveIntegerField()
    received_day = models.PositiveIntegerField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=OrderStatus.choices, default=OrderStatus.PENDING)
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.PLAYER)
    rule = models.ForeignKey("AutomationRule", on_delete=models.PROTECT, null=True, blank=True, related_name="orders")
    total = models.BigIntegerField("сумма заказа")
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-id"]
        verbose_name = "заказ"
        verbose_name_plural = "заказы"
        indexes = [models.Index(fields=["store", "status"])]

    def __str__(self):
        return f"Заказ №{self.pk} ({self.supplier})"


class PurchaseOrderLine(models.Model):
    order = models.ForeignKey(PurchaseOrder, on_delete=models.CASCADE, related_name="lines")
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    qty = models.PositiveIntegerField()
    unit_cost = models.BigIntegerField()
    qty_received = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(qty__gt=0), name="order_line_qty_positive"),
            models.CheckConstraint(condition=Q(qty_received__lte=F("qty")), name="order_line_received_le_qty"),
        ]

    @property
    def amount(self) -> int:
        return self.qty * self.unit_cost


# --- Журнал ----------------------------------------------------------------


class OpKind(models.TextChoices):
    CAPITAL = "capital", "Стартовый капитал"
    DELIVERY = "delivery", "Поставка"
    SALE = "sale", "Продажа"
    EXPENSE = "expense", "Расход"
    WITHDRAWAL = "withdrawal", "Игрок забрал"
    INVESTMENT = "investment", "Игрок вложил"
    TRANSFER_OUT = "transfer_out", "Перевод в точку"
    TRANSFER_IN = "transfer_in", "Перевод из точки"
    CAPEX = "capex", "Инвестиции"


# Как каждый тип операции меняет кассу точки, остаток товара и кошелёк
# владельца. Эту таблицу используют и проводка, и сверка, и отчёты.
CASH_SIGN = {
    OpKind.CAPITAL: +1,
    OpKind.DELIVERY: -1,
    OpKind.SALE: +1,
    OpKind.EXPENSE: -1,
    OpKind.WITHDRAWAL: -1,
    OpKind.INVESTMENT: +1,
    OpKind.TRANSFER_OUT: -1,
    OpKind.TRANSFER_IN: +1,
    OpKind.CAPEX: -1,
}
STOCK_SIGN = {OpKind.DELIVERY: +1, OpKind.SALE: -1}
WALLET_SIGN = {OpKind.WITHDRAWAL: +1, OpKind.INVESTMENT: -1}


class Operation(models.Model):
    """Одна запись журнала. Не редактируется и не удаляется."""

    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="operations")
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="operations")
    seq = models.BigIntegerField("№")
    day = models.PositiveIntegerField()
    kind = models.CharField(max_length=14, choices=OpKind.choices)
    source = models.CharField(max_length=10, choices=Source.choices)
    category = models.CharField(max_length=20, blank=True)
    rule = models.ForeignKey("AutomationRule", on_delete=models.PROTECT, null=True, blank=True, related_name="operations")
    order = models.ForeignKey(PurchaseOrder, on_delete=models.PROTECT, null=True, blank=True, related_name="operations")
    group = models.CharField(max_length=32, blank=True)
    amount = models.BigIntegerField("сумма")
    cogs = models.BigIntegerField("себестоимость проданного", default=0)
    cash_delta = models.BigIntegerField()
    cash_before = models.BigIntegerField()
    cash_after = models.BigIntegerField()
    wallet_before = models.BigIntegerField(null=True, blank=True)
    wallet_after = models.BigIntegerField(null=True, blank=True)
    description = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-seq"]
        verbose_name = "операция"
        verbose_name_plural = "журнал операций"
        constraints = [
            models.UniqueConstraint(fields=["game", "seq"], name="operation_seq_unique"),
            models.CheckConstraint(condition=Q(amount__gt=0), name="operation_amount_positive"),
            models.CheckConstraint(
                condition=Q(cash_after=F("cash_before") + F("cash_delta")),
                name="operation_cash_arithmetic",
            ),
        ]
        indexes = [
            models.Index(fields=["store", "day"]),
            models.Index(fields=["store", "kind"]),
            models.Index(fields=["game", "day"]),
            models.Index(fields=["game", "kind", "day"]),
        ]

    def __str__(self):
        return f"#{self.seq} {self.get_kind_display()} {self.amount}"

    @property
    def stock_lines_sign(self) -> int:
        return STOCK_SIGN.get(self.kind, 0)

    @property
    def gross(self) -> int:
        """Валовая прибыль продажи: выручка − себестоимость."""
        return self.amount - self.cogs


class OperationLine(models.Model):
    operation = models.ForeignKey(Operation, on_delete=models.CASCADE, related_name="lines")
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    qty = models.PositiveIntegerField()
    unit_price = models.BigIntegerField()
    amount = models.BigIntegerField()
    cost_amount = models.BigIntegerField("себестоимость строки")
    stock_before = models.IntegerField()
    stock_after = models.IntegerField()

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(condition=Q(qty__gt=0), name="line_qty_positive"),
            models.CheckConstraint(condition=Q(stock_before__gte=0), name="line_stock_before_not_negative"),
            models.CheckConstraint(condition=Q(stock_after__gte=0), name="line_stock_after_not_negative"),
            models.CheckConstraint(condition=Q(amount=F("qty") * F("unit_price")), name="line_amount_arithmetic"),
        ]
        indexes = [models.Index(fields=["product", "operation"])]


# --- Мир ------------------------------------------------------------------


class CustomerVisit(models.Model):
    """Покупатель, пришедший в точку. `wishes` — список желаний:
    `{"p": id товара, "q": сколько хотел, "b": сколько купил, "o": исход}`,
    где исход: `bought` — купил, `nostock` — не было товара, `dear` — дорого,
    `partial` — купил меньше, чем хотел."""

    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="visits")
    day = models.PositiveIntegerField()
    n = models.PositiveIntegerField()
    persona = models.CharField(max_length=20)
    wishes = models.JSONField()
    spent = models.BigIntegerField(default=0)
    operation = models.OneToOneField(Operation, on_delete=models.PROTECT, null=True, blank=True, related_name="visit")

    class Meta:
        ordering = ["day", "n"]
        indexes = [models.Index(fields=["store", "day"])]


class GameEvent(models.Model):
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="events")
    store = models.ForeignKey(Store, on_delete=models.CASCADE, null=True, blank=True)
    day = models.PositiveIntegerField()
    kind = models.CharField(max_length=20)
    icon = models.CharField(max_length=16, default="•")
    text = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
        indexes = [models.Index(fields=["game", "day"])]


# --- Автоматизация ------------------------------------------------------


class RuleMode(models.TextChoices):
    FIXED = "fixed", "Фиксированный порог"
    FORECAST = "forecast", "По прогнозу спроса"


class OnShort(models.TextChoices):
    SKIP = "skip", "Пропустить"
    PARTIAL = "partial", "Заказать, сколько хватит"


class AutomationRule(models.Model):
    """Правило «заказать товар при низком остатке».

    `store` пустой — правило сети: проверяется в каждой точке отдельно."""

    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="rules")
    store = models.ForeignKey(Store, on_delete=models.CASCADE, null=True, blank=True, related_name="rules")
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT)
    mode = models.CharField(max_length=10, choices=RuleMode.choices, default=RuleMode.FIXED)
    threshold = models.PositiveIntegerField("порог", default=10)
    target = models.PositiveIntegerField("заказать до", default=30)
    safety_days = models.PositiveSmallIntegerField(default=config.DEFAULT_SAFETY_DAYS)
    cover_days = models.PositiveSmallIntegerField(default=config.DEFAULT_COVER_DAYS)
    on_short = models.CharField(max_length=10, choices=OnShort.choices, default=OnShort.PARTIAL)
    priority = models.SmallIntegerField(default=100)
    enabled = models.BooleanField(default=True)
    archived = models.BooleanField(default=False)
    created_day = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["priority", "id"]
        verbose_name = "правило"
        verbose_name_plural = "правила"

    def __str__(self):
        where = self.store.name if self.store_id else "все точки"
        return f"{self.product.name} ({where})"


class Decision(models.TextChoices):
    ORDERED = "ordered", "Заказало"
    PARTIAL = "partial", "Заказало, сколько хватило денег"
    NO_MONEY = "no_money", "Не хватило денег"
    NO_SPACE = "no_space", "Нет места на складе"


class RuleExecution(models.Model):
    """Запись о срабатывании правила (условие выполнено)."""

    rule = models.ForeignKey(AutomationRule, on_delete=models.CASCADE, related_name="executions")
    game = models.ForeignKey(Game, on_delete=models.CASCADE)
    store = models.ForeignKey(Store, on_delete=models.CASCADE)
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    day = models.PositiveIntegerField()
    stock = models.IntegerField()
    on_order = models.IntegerField()
    threshold = models.IntegerField()
    target = models.IntegerField()
    decision = models.CharField(max_length=10, choices=Decision.choices)
    qty = models.PositiveIntegerField(default=0)
    cost = models.BigIntegerField(default=0)
    order = models.OneToOneField(PurchaseOrder, on_delete=models.PROTECT, null=True, blank=True, related_name="execution")
    message = models.CharField(max_length=255)

    class Meta:
        ordering = ["-id"]
        indexes = [models.Index(fields=["game", "day"])]


# --- Адаптация --------------------------------------------------------------


class AdaptiveParam(models.Model):
    """Параметры модели спроса для пары точка × товар (текущие и начальные)."""

    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="params")
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    popularity = models.FloatField()
    ref_price = models.BigIntegerField()
    forecast = models.FloatField()
    popularity0 = models.FloatField()
    ref_price0 = models.BigIntegerField()
    forecast0 = models.FloatField()
    updated_day = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["product__sort", "product_id"]
        constraints = [
            models.UniqueConstraint(fields=["store", "product"], name="adaptive_param_unique"),
        ]


class AdaptationLog(models.Model):
    class Kind(models.TextChoices):
        UPDATE = "update", "Пересчёт за день"
        RESET = "reset", "Сброс"

    game = models.ForeignKey(Game, on_delete=models.CASCADE)
    store = models.ForeignKey(Store, on_delete=models.CASCADE)
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    day = models.PositiveIntegerField()
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.UPDATE)
    wanted = models.PositiveIntegerField(default=0)
    bought = models.PositiveIntegerField(default=0)
    lost_stock = models.PositiveIntegerField(default=0)
    lost_price = models.PositiveIntegerField(default=0)
    satisfaction = models.FloatField(null=True, blank=True)
    shelf_price = models.BigIntegerField(null=True, blank=True)
    pop_before = models.FloatField()
    pop_after = models.FloatField()
    ref_before = models.BigIntegerField()
    ref_after = models.BigIntegerField()
    fc_before = models.FloatField()
    fc_after = models.FloatField()
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-day", "-id"]
        indexes = [
            models.Index(fields=["store", "product", "day"]),
            models.Index(fields=["game", "day"]),
        ]
