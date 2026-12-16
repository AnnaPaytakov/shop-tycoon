"""Перенос справочников из config.py в базу (идемпотентно)."""

from .. import config
from ..models import Product, Supplier


def sync_catalog() -> None:
    for i, spec in enumerate(config.PRODUCTS):
        Product.objects.update_or_create(
            code=spec.code,
            defaults=dict(
                name=spec.name,
                emoji=spec.emoji,
                category=spec.category,
                base_cost=spec.base_cost,
                market_price=spec.market_price,
                appeal=spec.appeal,
                elasticity=spec.elasticity,
                stage=spec.stage,
                sort=i,
            ),
        )
    for i, spec in enumerate(config.SUPPLIERS):
        Supplier.objects.update_or_create(
            code=spec.code,
            defaults=dict(
                name=spec.name,
                emoji=spec.emoji,
                lead_days=spec.lead_days,
                price_pct=spec.price_pct,
                min_batch=spec.min_batch,
                stage=spec.stage,
                note=spec.note,
                sort=i,
            ),
        )
