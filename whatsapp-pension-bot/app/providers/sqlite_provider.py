"""Prototype data provider, backed by the local SQLite database."""

from __future__ import annotations

from ..db import cursor
from ..util import canonical_member_number, clean_input
from .base import BalanceSummary, Member, Transaction


def _to_member(row) -> Member:
    return Member(
        member_number=row["member_number"],
        national_id=row["national_id"],
        full_name=row["full_name"],
        phone=row["phone"],
        scheme=row["scheme"],
        join_date=row["join_date"],
        status=row["status"],
        email=row["email"],
    )


class SqliteProvider:
    def find_member(self, identifier: str) -> Member | None:
        raw = clean_input(identifier)
        if not raw:
            return None
        candidates = {raw, raw.upper(), canonical_member_number(raw)}
        digits_only = "".join(ch for ch in raw if ch.isdigit())
        with cursor() as cur:
            for candidate in candidates:
                cur.execute(
                    "SELECT * FROM members WHERE UPPER(REPLACE(REPLACE(member_number,'-',''),' ','')) = ?",
                    (canonical_member_number(candidate),),
                )
                row = cur.fetchone()
                if row:
                    return _to_member(row)
            if digits_only:
                cur.execute("SELECT * FROM members WHERE national_id = ?", (digits_only,))
                row = cur.fetchone()
                if row:
                    return _to_member(row)
        return None

    def get_member(self, member_number: str) -> Member | None:
        with cursor() as cur:
            cur.execute("SELECT * FROM members WHERE member_number = ?", (member_number,))
            row = cur.fetchone()
        return _to_member(row) if row else None

    def get_balance(self, member_number: str) -> BalanceSummary | None:
        with cursor() as cur:
            cur.execute("SELECT 1 FROM members WHERE member_number = ?", (member_number,))
            if not cur.fetchone():
                return None

            cur.execute(
                """
                SELECT txn_type, COALESCE(SUM(amount), 0) AS total
                FROM transactions WHERE member_number = ? GROUP BY txn_type
                """,
                (member_number,),
            )
            totals = {r["txn_type"]: r["total"] for r in cur.fetchall()}

            cur.execute(
                """
                SELECT txn_date, amount FROM transactions
                WHERE member_number = ? AND txn_type IN ('CONTRIBUTION', 'TRANSFER_IN')
                ORDER BY txn_date DESC, id DESC LIMIT 1
                """,
                (member_number,),
            )
            last = cur.fetchone()

            cur.execute(
                "SELECT COALESCE(SUM(amount), 0) AS bal FROM transactions WHERE member_number = ?",
                (member_number,),
            )
            closing = cur.fetchone()["bal"]

        return BalanceSummary(
            member_number=member_number,
            total_contributions=totals.get("CONTRIBUTION", 0.0) + totals.get("TRANSFER_IN", 0.0),
            total_interest=totals.get("INTEREST", 0.0),
            total_withdrawals=abs(totals.get("WITHDRAWAL", 0.0)),
            total_fees=abs(totals.get("FEE", 0.0)),
            closing_balance=closing,
            last_contribution_date=last["txn_date"] if last else None,
            last_contribution_amount=last["amount"] if last else None,
        )

    def get_transactions(
        self, member_number: str, start: str | None = None, end: str | None = None
    ) -> list[Transaction]:
        query = "SELECT * FROM transactions WHERE member_number = ?"
        params: list[object] = [member_number]
        if start:
            query += " AND txn_date >= ?"
            params.append(start)
        if end:
            query += " AND txn_date <= ?"
            params.append(end)
        query += " ORDER BY txn_date ASC, id ASC"
        with cursor() as cur:
            cur.execute(query, params)
            rows = cur.fetchall()
        return [
            Transaction(
                txn_date=r["txn_date"],
                txn_type=r["txn_type"],
                description=r["description"],
                amount=r["amount"],
                reference=r["reference"],
            )
            for r in rows
        ]

    def opening_balance(self, member_number: str, before: str) -> float:
        with cursor() as cur:
            cur.execute(
                "SELECT COALESCE(SUM(amount), 0) AS bal FROM transactions "
                "WHERE member_number = ? AND txn_date < ?",
                (member_number, before),
            )
            return cur.fetchone()["bal"]
