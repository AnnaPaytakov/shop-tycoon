"""Все игровые числа в одном месте.

Деньги здесь и везде в коде — целые копейки. `RUB` помогает писать их читаемо:
`40 * RUB` — это 40 рублей.

Справочники (товары, поставщики) отсюда переносятся в базу функцией
`game.services.catalog.sync_catalog()` после миграций. Остальные числа
(этапы, районы, типы покупателей, адаптация) читаются прямо из этого модуля.
"""

from dataclasses import dataclass, field

RUB = 100  # копеек в рубле

# --- Этапы ---------------------------------------------------------------

KIOSK, SHOP, CHAIN = 1, 2, 3
STAGE_NAMES = {KIOSK: "Ларёк", SHOP: "Магазин", CHAIN: "Торговая сеть"}

START_CAPITAL = 5_000 * RUB

# Ларёк → магазин
SHOP_MIN_DAYS = 10  # сколько дней нужно отработать ларьком
SHOP_MIN_REVENUE = 40_000 * RUB  # выручка ларька за всё время
SHOP_MIN_SATISFACTION = 0.80  # доля желаний покупателей, которые удалось выполнить
SATISFACTION_WINDOW = 7  # за сколько последних дней считается доля
SHOP_UPGRADE_COST = 15_000 * RUB

# Магазин → сеть (открытие второй и следующих точек)
CHAIN_MIN_DAYS = 14  # сколько дней нужно отработать магазином
CHAIN_MIN_RESULT = 15_000 * RUB  # операционный результат за последние 7 дней
CHAIN_RESULT_WINDOW = 7
STORE_OPEN_COST = 60_000 * RUB  # стоимость открытия второй точки
STORE_OPEN_STEP = 30_000 * RUB  # каждая следующая дороже на эту сумму
MAX_STORES = 5


@dataclass(frozen=True)
class Expense:
    category: str
    label: str
    amount: int  # копейки в день


@dataclass(frozen=True)
class FormatSpec:
    code: str
    name: str
    emoji: str
    capacity: int  # сколько единиц товара помещается на складе
    traffic: int  # среднее число покупателей в день
    expenses: tuple[Expense, ...]

    @property
    def daily_expenses(self) -> int:
        return sum(e.amount for e in self.expenses)


FORMATS = {
    "kiosk": FormatSpec(
        "kiosk",
        "Ларёк",
        "🏪",
        capacity=200,
        traffic=40,
        expenses=(Expense("rent", "Аренда места", 300 * RUB),),
    ),
    "shop": FormatSpec(
        "shop",
        "Магазин",
        "🏬",
        capacity=1500,
        traffic=150,
        expenses=(
            Expense("rent", "Аренда помещения", 1_200 * RUB),
            Expense("salary", "Зарплата продавца", 800 * RUB),
        ),
    ),
}

EXPENSE_LABELS = {"rent": "Аренда", "salary": "Зарплата"}
CAPEX_LABELS = {"upgrade": "Апгрейд до магазина", "open": "Открытие точки"}

# --- Товары --------------------------------------------------------------

CATEGORIES = {
    "drinks": "Напитки",
    "snacks": "Снеки",
    "sweets": "Сладкое",
    "bakery": "Хлеб",
    "dairy": "Молочное",
    "fruit": "Фрукты",
    "grocery": "Бакалея",
    "frozen": "Заморозка",
    "household": "Хозтовары",
}


@dataclass(frozen=True)
class ProductSpec:
    code: str
    name: str
    emoji: str
    category: str
    base_cost: int  # базовая закупочная цена, копейки
    market_price: int  # рыночная розничная цена, копейки
    appeal: float  # относительная привлекательность (вес при выборе покупателем)
    elasticity: float  # насколько сильно спрос падает при цене выше привычной
    stage: int  # с какого этапа товар доступен


PRODUCTS = (
    ProductSpec("water", "Вода 0,5 л", "💧", "drinks", 20 * RUB, 40 * RUB, 1.2, 1.6, KIOSK),
    ProductSpec("soda", "Газировка", "🥤", "drinks", 45 * RUB, 85 * RUB, 1.0, 1.8, KIOSK),
    ProductSpec("chips", "Чипсы", "🍟", "snacks", 60 * RUB, 110 * RUB, 0.9, 2.0, KIOSK),
    ProductSpec("chocolate", "Шоколадка", "🍫", "sweets", 55 * RUB, 100 * RUB, 0.9, 1.8, KIOSK),
    ProductSpec("gum", "Жвачка", "🍬", "sweets", 25 * RUB, 50 * RUB, 0.7, 1.4, KIOSK),
    ProductSpec("icecream", "Мороженое", "🍦", "sweets", 50 * RUB, 95 * RUB, 0.8, 2.0, KIOSK),
    ProductSpec("bread", "Хлеб", "🍞", "bakery", 30 * RUB, 55 * RUB, 1.4, 1.2, SHOP),
    ProductSpec("milk", "Молоко", "🥛", "dairy", 60 * RUB, 95 * RUB, 1.3, 1.3, SHOP),
    ProductSpec("eggs", "Яйца, 10 шт", "🥚", "dairy", 80 * RUB, 130 * RUB, 0.9, 1.4, SHOP),
    ProductSpec("cheese", "Сыр", "🧀", "dairy", 180 * RUB, 290 * RUB, 0.6, 2.2, SHOP),
    ProductSpec("bananas", "Бананы, кг", "🍌", "fruit", 90 * RUB, 150 * RUB, 0.8, 1.8, SHOP),
    ProductSpec("apples", "Яблоки, кг", "🍎", "fruit", 85 * RUB, 140 * RUB, 0.8, 1.8, SHOP),
    ProductSpec("coffee", "Кофе, пачка", "☕", "grocery", 250 * RUB, 420 * RUB, 0.5, 2.0, SHOP),
    ProductSpec("juice", "Сок", "🧃", "drinks", 70 * RUB, 120 * RUB, 0.8, 1.8, SHOP),
    ProductSpec("dumplings", "Пельмени", "🥟", "frozen", 200 * RUB, 330 * RUB, 0.6, 1.8, CHAIN),
    ProductSpec("pasta", "Макароны", "🍝", "grocery", 55 * RUB, 95 * RUB, 0.7, 1.4, CHAIN),
    ProductSpec("soap", "Мыло", "🧼", "household", 40 * RUB, 75 * RUB, 0.4, 1.4, CHAIN),
)

# --- Поставщики ----------------------------------------------------------


@dataclass(frozen=True)
class SupplierSpec:
    code: str
    name: str
    emoji: str
    lead_days: int  # через сколько дней приходит заказ (0 — сразу)
    price_pct: int  # цена в процентах от базовой закупочной
    min_batch: int  # минимальная партия одного товара
    stage: int  # с какого этапа доступен
    note: str


SUPPLIERS = (
    SupplierSpec(
        "market", "Оптовый рынок", "🛒", 0, 100, 1, KIOSK,
        "Едете сами и сразу привозите. Дорого, зато без ожидания.",
    ),
    SupplierSpec(
        "distributor", "Дистрибьютор", "🚚", 1, 85, 20, SHOP,
        "Привозит на следующее утро. Цена на 15% ниже, партия от 20 шт.",
    ),
    SupplierSpec(
        "factory", "Завод", "🏭", 2, 70, 100, CHAIN,
        "Самая низкая цена (−30%), но везут 2 дня и партиями от 100 шт.",
    ),
)

# --- Покупатели и районы ------------------------------------------------


@dataclass(frozen=True)
class PersonaSpec:
    code: str
    name: str
    emoji: str
    basket: tuple[int, int]  # сколько разных товаров хочет (от, до)
    price_sensitivity: float  # множитель к эластичности товара
    affinity: dict = field(default_factory=dict)  # категория → множитель интереса


PERSONAS = {
    "student": PersonaSpec(
        "student", "Студент", "🧑‍🎓", (1, 2), 1.4,
        {"snacks": 2.0, "drinks": 1.6, "sweets": 1.5, "frozen": 1.5, "dairy": 0.5,
         "fruit": 0.6, "household": 0.3, "bakery": 0.8, "grocery": 0.8},
    ),
    "pensioner": PersonaSpec(
        "pensioner", "Пенсионер", "👴", (1, 3), 1.3,
        {"bakery": 2.2, "dairy": 2.0, "fruit": 1.3, "household": 1.4, "grocery": 1.2,
         "snacks": 0.3, "sweets": 0.6, "drinks": 0.6, "frozen": 0.7},
    ),
    "office": PersonaSpec(
        "office", "Офисный работник", "🧑‍💼", (1, 2), 0.6,
        {"drinks": 1.5, "grocery": 1.6, "snacks": 1.2, "sweets": 1.3, "dairy": 0.8,
         "bakery": 0.8, "household": 0.5},
    ),
    "parent": PersonaSpec(
        "parent", "Родитель с ребёнком", "👩‍👧", (2, 3), 1.0,
        {"dairy": 1.8, "sweets": 1.6, "fruit": 1.6, "drinks": 1.3, "bakery": 1.4,
         "frozen": 1.2, "household": 1.2},
    ),
}


@dataclass(frozen=True)
class DistrictSpec:
    code: str
    name: str
    emoji: str
    traffic: float  # множитель к трафику формата
    personas: dict  # тип покупателя → доля
    note: str


DISTRICTS = {
    "metro": DistrictSpec(
        "metro", "У метро", "🚇", 1.0,
        {"office": 0.35, "student": 0.30, "parent": 0.20, "pensioner": 0.15},
        "Смешанный поток: офис, студенты, семьи.",
    ),
    "center": DistrictSpec(
        "center", "Центр", "🏙️", 1.15,
        {"office": 0.50, "student": 0.25, "parent": 0.15, "pensioner": 0.10},
        "Много офисных работников: кофе, напитки, снеки.",
    ),
    "sleeping": DistrictSpec(
        "sleeping", "Спальный район", "🏘️", 1.0,
        {"parent": 0.40, "pensioner": 0.35, "office": 0.15, "student": 0.10},
        "Семьи и пенсионеры: хлеб, молоко, фрукты.",
    ),
    "campus": DistrictSpec(
        "campus", "Студгородок", "🎓", 0.95,
        {"student": 0.60, "office": 0.15, "pensioner": 0.15, "parent": 0.10},
        "Студенты: снеки, газировка, пельмени. Чувствительны к цене.",
    ),
    "market": DistrictSpec(
        "market", "У рынка", "🧺", 1.10,
        {"pensioner": 0.40, "parent": 0.30, "student": 0.20, "office": 0.10},
        "Пенсионеры и семьи, много покупателей.",
    ),
}
START_DISTRICT = "metro"

# --- Покупка у полки -----------------------------------------------------

# Доля покупателей, которые берут товар по привычной цене. Ниже привычной
# цены доля растёт (до 100%), выше — падает по эластичности.
BASE_CONVERSION = 0.92
# Иногда покупатель берёт сразу 2 штуки.
DOUBLE_QTY_CHANCE = 0.15

# --- Адаптация спроса ----------------------------------------------------
# Подробное объяснение — в README и на экране «Адаптация».

POP_INITIAL = 1.0
POP_MIN, POP_MAX = 0.40, 1.60
POP_RATE = 0.10  # скорость изменения популярности
SAT_TARGET = 0.85  # удовлетворённость, при которой популярность не меняется

REF_RATE = 0.05  # скорость привыкания к цене (≈ 2 недели до заметного эффекта)
REF_MIN, REF_MAX = 0.80, 1.30  # границы привычной цены относительно рыночной

FC_ALPHA = 0.30  # вес нового дня в прогнозе спроса

# --- Правила автоматизации ----------------------------------------------

DEFAULT_SAFETY_DAYS = 1
DEFAULT_COVER_DAYS = 3

# --- Перемотка ----------------------------------------------------------

FAST_FORWARD_CHUNK = 5  # сколько дней считается за один запрос при перемотке
FAST_FORWARD_MAX = 120

# --- Демо-сеть (кнопка на стартовом экране) --------------------------------

DEMO_DAYS = 70  # столько дней автоигрок проходит до готовой сети из 5 точек
DEMO_SEED = 2026
