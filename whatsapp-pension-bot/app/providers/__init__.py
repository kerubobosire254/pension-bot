"""Single switch point for where member data comes from.

To move off the prototype database later:

    from .enwealth_api_provider import EnwealthApiProvider
    provider: PensionDataProvider = EnwealthApiProvider()
"""

from .base import BalanceSummary, Member, PensionDataProvider, Transaction
from .sqlite_provider import SqliteProvider

provider: PensionDataProvider = SqliteProvider()

__all__ = [
    "BalanceSummary",
    "Member",
    "PensionDataProvider",
    "Transaction",
    "SqliteProvider",
    "provider",
]
