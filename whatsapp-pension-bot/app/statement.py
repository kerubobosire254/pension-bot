"""Member statement PDF: layout, then AES encryption with the member's national ID.

Deliberately unbranded — colours and scheme name are neutral and configurable,
so nothing here presents itself as an official document of any administrator.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from .config import settings
from .providers import provider
from .util import mask_id, now_eat, plain_money

# Neutral palette (not any administrator's house colours).
INK = colors.HexColor("#1F2A37")
SLATE = colors.HexColor("#2E4255")
TEAL = colors.HexColor("#1F6F6B")
LINE = colors.HexColor("#C9D2DB")
BAND = colors.HexColor("#EEF2F6")
MUTED = colors.HexColor("#5B6B7C")

TYPE_LABELS = {
    "CONTRIBUTION": "Contribution",
    "TRANSFER_IN": "Transfer in",
    "INTEREST": "Interest",
    "WITHDRAWAL": "Withdrawal",
    "FEE": "Fee",
}


@dataclass
class StatementResult:
    path: str
    filename: str
    password_hint: str
    period_start: str
    period_end: str
    closing_balance: float
    transaction_count: int


def _styles() -> dict:
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "title", parent=base["Title"], fontName="Helvetica-Bold",
            fontSize=15, leading=18, textColor=SLATE, spaceAfter=2,
        ),
        "subtitle": ParagraphStyle(
            "subtitle", parent=base["Normal"], fontName="Helvetica",
            fontSize=9.5, leading=12, textColor=MUTED,
        ),
        "section": ParagraphStyle(
            "section", parent=base["Normal"], fontName="Helvetica-Bold",
            fontSize=10, leading=13, textColor=TEAL, spaceBefore=10, spaceAfter=5,
        ),
        "body": ParagraphStyle(
            "body", parent=base["Normal"], fontName="Helvetica",
            fontSize=9, leading=12, textColor=INK,
        ),
        "cell": ParagraphStyle(
            "cell", parent=base["Normal"], fontName="Helvetica",
            fontSize=8.2, leading=10.5, textColor=INK,
        ),
        "cell_right": ParagraphStyle(
            "cell_right", parent=base["Normal"], fontName="Helvetica",
            fontSize=8.2, leading=10.5, textColor=INK, alignment=TA_RIGHT,
        ),
        "footer": ParagraphStyle(
            "footer", parent=base["Normal"], fontName="Helvetica",
            fontSize=7.5, leading=10, textColor=MUTED, alignment=TA_CENTER,
        ),
    }


def _page_furniture(canvas, doc) -> None:
    canvas.saveState()
    width, height = A4
    # Header rule
    canvas.setStrokeColor(TEAL)
    canvas.setLineWidth(2)
    canvas.line(18 * mm, height - 16 * mm, width - 18 * mm, height - 16 * mm)
    # Footer
    canvas.setFont("Helvetica", 7.5)
    canvas.setFillColor(MUTED)
    canvas.drawString(18 * mm, 12 * mm, f"{settings.scheme_name} — member statement")
    canvas.drawRightString(width - 18 * mm, 12 * mm, f"Page {doc.page}")
    canvas.setStrokeColor(LINE)
    canvas.setLineWidth(0.5)
    canvas.line(18 * mm, 15 * mm, width - 18 * mm, 15 * mm)
    canvas.restoreState()


def _details_table(member, period_start: str, period_end: str, st: dict) -> Table:
    left = [
        ["Member name", member.full_name],
        ["Member number", member.member_number],
        ["National ID", mask_id(member.national_id)],
    ]
    right = [
        ["Plan", member.scheme],
        ["Member since", date.fromisoformat(member.join_date).strftime("%d %b %Y")],
        ["Statement period", f"{date.fromisoformat(period_start).strftime('%d %b %Y')} – "
                            f"{date.fromisoformat(period_end).strftime('%d %b %Y')}"],
    ]
    rows = []
    for (lk, lv), (rk, rv) in zip(left, right):
        rows.append([
            Paragraph(f"<font color='#5B6B7C'>{lk}</font>", st["cell"]),
            Paragraph(f"<b>{lv}</b>", st["cell"]),
            Paragraph(f"<font color='#5B6B7C'>{rk}</font>", st["cell"]),
            Paragraph(f"<b>{rv}</b>", st["cell"]),
        ])
    table = Table(rows, colWidths=[28 * mm, 50 * mm, 32 * mm, 64 * mm])
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("LINEBELOW", (0, 0), (-1, -2), 0.4, LINE),
    ]))
    return table


def _summary_table(figures: list[tuple[str, float]], closing: float, st: dict) -> Table:
    rows = [[Paragraph(label, st["cell"]),
             Paragraph(plain_money(value), st["cell_right"])]
            for label, value in figures]
    rows.append([
        Paragraph(f"<b>Closing balance ({settings.currency})</b>", st["cell"]),
        Paragraph(f"<b>{plain_money(closing)}</b>", st["cell_right"]),
    ])
    table = Table(rows, colWidths=[122 * mm, 52 * mm], hAlign="LEFT")
    style = [
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("LINEBELOW", (0, 0), (-1, -2), 0.4, LINE),
        ("BACKGROUND", (0, len(rows) - 1), (-1, len(rows) - 1), BAND),
        ("BOX", (0, 0), (-1, -1), 0.6, LINE),
    ]
    for i in range(len(rows) - 1):
        if i % 2 == 1:
            style.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#F8FAFC")))
    table.setStyle(TableStyle(style))
    return table


def _transactions_table(txns, opening: float, st: dict) -> Table:
    header = ["Date", "Description", "Reference", "Type",
              f"Amount ({settings.currency})", f"Balance ({settings.currency})"]
    rows = [[Paragraph(f"<b>{h}</b>", st["cell"]) if i < 4
             else Paragraph(f"<b>{h}</b>", st["cell_right"])
             for i, h in enumerate(header)]]

    running = opening
    rows.append([
        Paragraph("", st["cell"]),
        Paragraph("<b>Opening balance</b>", st["cell"]),
        Paragraph("", st["cell"]),
        Paragraph("", st["cell"]),
        Paragraph("", st["cell_right"]),
        Paragraph(f"<b>{plain_money(running)}</b>", st["cell_right"]),
    ])

    for txn in txns:
        running += txn.amount
        amount_text = plain_money(txn.amount)
        if txn.amount < 0:
            amount_text = f"<font color='#B4232A'>{amount_text}</font>"
        rows.append([
            Paragraph(date.fromisoformat(txn.txn_date).strftime("%d %b %Y"), st["cell"]),
            Paragraph(txn.description, st["cell"]),
            Paragraph(txn.reference or "—", st["cell"]),
            Paragraph(TYPE_LABELS.get(txn.txn_type, txn.txn_type.title()), st["cell"]),
            Paragraph(amount_text, st["cell_right"]),
            Paragraph(plain_money(running), st["cell_right"]),
        ])

    rows.append([
        Paragraph("", st["cell"]),
        Paragraph("<b>Closing balance</b>", st["cell"]),
        Paragraph("", st["cell"]),
        Paragraph("", st["cell"]),
        Paragraph("", st["cell_right"]),
        Paragraph(f"<b>{plain_money(running)}</b>", st["cell_right"]),
    ])

    table = Table(
        rows,
        colWidths=[22 * mm, 48 * mm, 26 * mm, 23 * mm, 27 * mm, 28 * mm],
        repeatRows=1,
        hAlign="LEFT",
    )
    style = [
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("BACKGROUND", (0, 0), (-1, 0), SLATE),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("GRID", (0, 0), (-1, -1), 0.3, LINE),
        ("BACKGROUND", (0, 1), (-1, 1), BAND),
        ("BACKGROUND", (0, len(rows) - 1), (-1, len(rows) - 1), BAND),
    ]
    for i in range(2, len(rows) - 1):
        if i % 2 == 0:
            style.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#F8FAFC")))
    # White header text must survive the Paragraph colour default.
    rows[0] = [Paragraph(f"<font color='white'><b>{h}</b></font>",
                         st["cell"] if i < 4 else st["cell_right"])
               for i, h in enumerate(header)]
    table.setStyle(TableStyle(style))
    return table


def build_statement(
    member_number: str,
    months: int = 12,
    out_dir: str | None = None,
    encrypt: bool = True,
) -> StatementResult:
    """Render the statement, then encrypt it with the member's national ID."""
    member = provider.get_member(member_number)
    if member is None:
        raise ValueError(f"Unknown member: {member_number}")

    today = date.today()
    # Exactly `months` calendar months, counting the current one.
    back = months - 1
    start_year = today.year + (today.month - 1 - back) // 12
    start_month = (today.month - 1 - back) % 12 + 1
    start = max(date.fromisoformat(member.join_date), date(start_year, start_month, 1))
    period_start, period_end = start.isoformat(), today.isoformat()

    txns = provider.get_transactions(member_number, start=period_start, end=period_end)
    opening = provider.opening_balance(member_number, period_start)
    summary = provider.get_balance(member_number)

    in_period = {
        "contributions": sum(t.amount for t in txns if t.txn_type in ("CONTRIBUTION", "TRANSFER_IN")),
        "interest": sum(t.amount for t in txns if t.txn_type == "INTEREST"),
        "withdrawals": abs(sum(t.amount for t in txns if t.txn_type == "WITHDRAWAL")),
        "fees": abs(sum(t.amount for t in txns if t.txn_type == "FEE")),
    }
    closing = opening + sum(t.amount for t in txns)

    out_dir = out_dir or settings.statement_dir
    os.makedirs(out_dir, exist_ok=True)
    stamp = now_eat().strftime("%Y%m%d-%H%M%S")
    filename = f"Statement_{member.member_number}_{stamp}.pdf"
    raw_path = Path(out_dir) / f"raw_{filename}"
    final_path = Path(out_dir) / filename

    st = _styles()
    doc = SimpleDocTemplate(
        str(raw_path),
        pagesize=A4,
        leftMargin=18 * mm, rightMargin=18 * mm,
        topMargin=22 * mm, bottomMargin=20 * mm,
        title=f"Member statement {member.member_number}",
        author=settings.scheme_name,
        subject="Member pension statement",
    )

    story = [
        Paragraph(settings.scheme_name.upper(), st["title"]),
        Paragraph("Member statement of account", st["subtitle"]),
        Spacer(1, 8),
        _details_table(member, period_start, period_end, st),
        Paragraph("Summary for the period", st["section"]),
        _summary_table(
            [
                (f"Opening balance ({settings.currency})", opening),
                ("Contributions received", in_period["contributions"]),
                ("Interest credited", in_period["interest"]),
                ("Withdrawals", -in_period["withdrawals"]),
                ("Administration fees", -in_period["fees"]),
            ],
            closing,
            st,
        ),
        Paragraph("Transactions", st["section"]),
    ]

    if txns:
        story.append(_transactions_table(txns, opening, st))
    else:
        story.append(Paragraph("No transactions were recorded in this period.", st["body"]))

    story.extend([
        Spacer(1, 10),
        KeepTogether([
            Paragraph(
                f"This statement was generated on "
                f"{now_eat().strftime('%d %b %Y at %H:%M')} EAT and is protected by your "
                f"national ID number. Figures are shown in {settings.currency}. "
                f"For any query about these records, contact {settings.support_line}.",
                st["footer"],
            )
        ]),
    ])

    doc.build(story, onFirstPage=_page_furniture, onLaterPages=_page_furniture)

    if encrypt:
        reader = PdfReader(str(raw_path))
        writer = PdfWriter()
        for page in reader.pages:
            writer.add_page(page)
        writer.add_metadata(reader.metadata or {})
        writer.encrypt(
            user_password=member.national_id,
            owner_password=secrets.token_urlsafe(24),
            algorithm="AES-128",
        )
        with final_path.open("wb") as handle:
            writer.write(handle)
        raw_path.unlink(missing_ok=True)
    else:
        raw_path.replace(final_path)

    return StatementResult(
        path=str(final_path),
        filename=filename,
        password_hint=mask_id(member.national_id),
        period_start=period_start,
        period_end=period_end,
        closing_balance=closing if summary is None else summary.closing_balance,
        transaction_count=len(txns),
    )
