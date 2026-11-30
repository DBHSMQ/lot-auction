from datetime import datetime, timezone


def now() -> datetime:
    """Единые «сейчас» для правил аукциона. В тестах функцию подменяют."""
    return datetime.now(timezone.utc)
