"""The seam between the bot and wherever member data actually lives.

Right now `SqliteProvider` reads the local prototype database. When Enwealth's
admin system or the new vendor's API becomes available, write a second class
with these same five methods and change one line in app/providers/__init__.py.
Nothing in the conversation, statement or webhook code needs to be touched.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Protocol


@dataclass
class Member:
    member_number: str
    national_id: str
    full_name: str
    phone: str
    scheme: str
    join_date: str
    status: str = "ACTIVE"
    email: str | None = None


@dataclass
class Transaction:
    txn_date: str
    txn_type: str
    description: str
    amount: float
    reference: str | None = None


@dataclass
class BalanceSummary:
    member_number: str
    total_contributions: float = 0.0
    total_interest: float = 0.0
    total_withdrawals: float = 0.0
    total_fees: float = 0.0
    closing_balance: float = 0.0
    last_contribution_date: str | None = None
    last_contribution_amount: float | None = None
    as_at: str = field(default_factory=lambda: date.today().isoformat())


class PensionDataProvider(Protocol):
    """Implement these five methods against any backing system."""

    def find_member(self, identifier: str) -> Member | None:
        """Look a member up by member number OR national ID."""

    def get_member(self, member_number: str) -> Member | None: ...

    def get_balance(self, member_number: str) -> BalanceSummary | None: ...

    def get_transactions(
        self, member_number: str, start: str | None = None, end: str | None = None
    ) -> list[Transaction]: ...

    def opening_balance(self, member_number: str, before: str) -> float:
        """Net position before the given date — the statement's opening figure."""
