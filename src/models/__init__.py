"""Model package. Importing here ensures every table is registered on
``Base.metadata`` for Alembic autogenerate and for ``create_all`` in tests.
"""

from src.core.db import Base
from src.models.ad import Ad
from src.models.product import Product, ProductListing
from src.models.signal import ProductSignal
from src.models.store import Store
from src.models.user import User
from src.models.watchlist import Notification, WatchlistItem

__all__ = [
    "Base",
    "Ad",
    "Notification",
    "Product",
    "ProductListing",
    "ProductSignal",
    "Store",
    "User",
    "WatchlistItem",
]
