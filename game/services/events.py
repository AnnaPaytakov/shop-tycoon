from ..models import Game, GameEvent, Store


def emit(game: Game, kind: str, icon: str, text: str, store: Store | None = None, day: int | None = None) -> GameEvent:
    """Запись в ленту событий игры."""
    return GameEvent.objects.create(
        game=game, store=store, day=game.day if day is None else day, kind=kind, icon=icon, text=text
    )
