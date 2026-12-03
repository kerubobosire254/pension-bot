"""Generate synthetic members and contribution history.

Every name, member number, national ID and phone number here is invented.
No real member data is used anywhere in this project.

Usage:
    python -m app.seed                          # 20 members
    python -m app.seed --demo-phone 2547XXXXXXXX  # member 1 uses your number
    python -m app.seed --reset                  # wipe and regenerate
"""

from __future__ import annotations

import argparse
import os
import random
from datetime import date, timedelta

from .db import cursor, init_db
from .util import normalise_phone

FIRST_NAMES = [
    "Achieng", "Brian", "Cynthia", "Dennis", "Esther", "Felix", "Grace",
    "Hilda", "Isaac", "Joyce", "Kevin", "Lydia", "Martin", "Nancy",
    "Oscar", "Purity", "Quentin", "Rose", "Samuel", "Teresia", "Victor",
    "Winnie", "Zachary", "Beatrice",
]
SURNAMES = [
    "Omondi", "Kiprono", "Wanjiku", "Mutiso", "Njoroge", "Atieno", "Barasa",
    "Chepkoech", "Wafula", "Mwangi", "Odhiambo", "Kemunto", "Githinji",
    "Nyambura", "Okelo", "Rotich", "Simiyu", "Wekesa", "Muthoni", "Kamau",
]
SCHEMES = ["Personal Pension Plan", "Individual Retirement Plan"]

MPESA_DESC = "M-PESA contribution"
BANK_DESC = "Bank transfer contribution"


def _mpesa_ref(rng: random.Random) -> str:
    letters = "".join(rng.choice("ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(3))
    digits = "".join(str(rng.randrange(10)) for _ in range(7))
    return f"{letters}{digits}"


def _month_starts(start: date, end: date) -> list[date]:
    out = []
    year, month = start.year, start.month
    while date(year, month, 1) <= end:
        out.append(date(year, month, 1))
        month += 1
        if month > 12:
            month = 1
            year += 1
    return out


def build_member(index: int, rng: random.Random) -> dict:
    first = FIRST_NAMES[index % len(FIRST_NAMES)]
    last = SURNAMES[(index * 7 + 3) % len(SURNAMES)]
    member_number = f"EPPS{1001 + index}"
    national_id = str(20000000 + rng.randrange(9_000_000))
    phone = f"2547{rng.randrange(10, 99)}{rng.randrange(100000, 999999)}"
    years_in = rng.choice([1, 2, 2, 3, 4, 5])
    join = date.today() - timedelta(days=365 * years_in + rng.randrange(0, 300))
    return {
        "member_number": member_number,
        "national_id": national_id,
        "full_name": f"{first} {last}",
        "phone": phone,
        "email": f"{first.lower()}.{last.lower()}@example.co.ke",
        "scheme": rng.choice(SCHEMES),
        "join_date": join.isoformat(),
        "status": "ACTIVE",
    }


def build_transactions(member: dict, rng: random.Random) -> list[tuple]:
    """Flexible contributions, mostly M-Pesa, with half-yearly interest."""
    join = date.fromisoformat(member["join_date"])
    today = date.today()
    rows: list[tuple] = []

    # Contribution behaviour varies by member: some monthly, some sporadic.
    regularity = rng.choice(["monthly", "monthly", "frequent", "sporadic"])
    typical = rng.choice([2_000, 3_000, 5_000, 5_000, 7_500, 10_000, 15_000, 20_000])

    for month_start in _month_starts(join, today):
        if regularity == "sporadic" and rng.random() < 0.55:
            continue
        if regularity == "frequent" and rng.random() < 0.15:
            continue
        if regularity == "monthly" and rng.random() < 0.08:
            continue  # the odd missed month

        day = min(rng.randrange(1, 28), 28)
        txn_date = month_start.replace(day=day)
        if txn_date > today:
            continue

        amount = float(typical * rng.choice([0.5, 1, 1, 1, 1.5, 2]))
        amount = round(amount / 100) * 100  # realistic round figures
        via_mpesa = rng.random() < 0.9
        rows.append(
            (
                member["member_number"],
                txn_date.isoformat(),
                "CONTRIBUTION",
                MPESA_DESC if via_mpesa else BANK_DESC,
                _mpesa_ref(rng) if via_mpesa else f"FT{rng.randrange(10**9, 10**10)}",
                amount,
            )
        )

        # Occasional extra top-up in the same month.
        if rng.random() < 0.12:
            extra_day = min(day + rng.randrange(2, 10), 28)
            rows.append(
                (
                    member["member_number"],
                    month_start.replace(day=extra_day).isoformat(),
                    "CONTRIBUTION",
                    MPESA_DESC,
                    _mpesa_ref(rng),
                    float(round(typical * 0.5 / 100) * 100),
                )
            )

    # Half-yearly interest credit on the running balance.
    running = 0.0
    rows.sort(key=lambda r: r[1])
    interest_rows: list[tuple] = []
    for year in range(join.year, today.year + 1):
        for period_end, label in ((date(year, 6, 30), "H1"), (date(year, 12, 31), "H2")):
            if period_end <= join or period_end >= today:
                continue
            running = sum(r[5] for r in rows if r[1] <= period_end.isoformat())
            credited = sum(r[5] for r in interest_rows)
            rate = rng.uniform(0.035, 0.055)
            interest = round((running + credited) * rate, 2)
            if interest > 0:
                interest_rows.append(
                    (
                        member["member_number"],
                        period_end.isoformat(),
                        "INTEREST",
                        f"Interest credited ({label} {year})",
                        None,
                        interest,
                    )
                )
    rows.extend(interest_rows)

    # Annual administration fee.
    for year in range(join.year + 1, today.year + 1):
        fee_date = date(year, 1, 31)
        if fee_date < today:
            rows.append(
                (
                    member["member_number"],
                    fee_date.isoformat(),
                    "FEE",
                    f"Annual administration fee {year}",
                    None,
                    -float(rng.choice([300, 500, 750])),
                )
            )

    rows.sort(key=lambda r: r[1])
    return rows


def seed(count: int = 20, demo_phone: str | None = None, reset: bool = False,
         seed_value: int = 20261203) -> dict:
    init_db()
    rng = random.Random(seed_value)

    with cursor() as cur:
        if reset:
            cur.execute("DELETE FROM transactions")
            cur.execute("DELETE FROM members")
        cur.execute("SELECT COUNT(*) AS n FROM members")
        if cur.fetchone()["n"] > 0 and not reset:
            cur.execute("SELECT member_number, full_name, national_id, phone FROM members LIMIT 3")
            return {"created": 0, "note": "members already present; use --reset to regenerate",
                    "sample": [dict(r) for r in cur.fetchall()]}

    members = [build_member(i, rng) for i in range(count)]
    if demo_phone:
        members[0]["phone"] = normalise_phone(demo_phone)

    with cursor() as cur:
        for m in members:
            cur.execute(
                """INSERT INTO members
                   (member_number, national_id, full_name, phone, email, scheme, join_date, status)
                   VALUES (:member_number, :national_id, :full_name, :phone, :email,
                           :scheme, :join_date, :status)""",
                m,
            )
            cur.executemany(
                """INSERT INTO transactions
                   (member_number, txn_date, txn_type, description, reference, amount)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                build_transactions(m, rng),
            )

    with cursor() as cur:
        cur.execute(
            """SELECT m.member_number, m.full_name, m.national_id, m.phone,
                      ROUND(COALESCE(SUM(t.amount), 0), 2) AS balance
               FROM members m LEFT JOIN transactions t USING (member_number)
               GROUP BY m.member_number ORDER BY m.member_number"""
        )
        rows = [dict(r) for r in cur.fetchall()]

    return {"created": len(members), "members": rows}


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed synthetic pension members")
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--demo-phone", default=None,
                        help="WhatsApp number (2547XXXXXXXX) to attach to the first member")
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()

    # On Render the number comes from the DEMO_PHONE environment variable.
    demo_phone = args.demo_phone or os.environ.get("DEMO_PHONE") or None
    result = seed(count=args.count, demo_phone=demo_phone, reset=args.reset)
    if result.get("created"):
        print(f"Seeded {result['created']} members\n")
        print(f"{'Member No.':<12}{'Name':<22}{'National ID':<14}{'Phone':<15}{'Balance':>14}")
        print("-" * 77)
        for r in result["members"]:
            print(f"{r['member_number']:<12}{r['full_name']:<22}{r['national_id']:<14}"
                  f"{r['phone']:<15}{r['balance']:>14,.2f}")
    else:
        print(result)


if __name__ == "__main__":
    main()
