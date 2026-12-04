from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import text

from services import destino

LOGO_PATH = Path(__file__).resolve().parent.parent / "assets" / "email" / "sea-logo.png"
LOGO_CID = "sea-logo"
SIGNATURE = "SEA - Almoxarifado"
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

_BG, _PANEL, _HEAD, _ROW, _LINE = "#2B2B2B", "#2F3134", "#3B3D40", "#2F3134", "#4A4D52"
_BAND, _TEXT, _MUTED, _SOFT = "#A84300", "#F2F2F2", "#A9B0BA", "#C9CED6"
_STATUS_COLORS = {"ok": ("#1E4D2B", "#7EE2A0"), "wait": ("#4D3B12", "#F5C66B"),
                  "bad": ("#4D1E1E", "#F29B9B")}


@dataclass
class Report:
    title: str
    subject_ref: str
    subtitle: list[tuple[str, str]]
    band: str
    columns: list[str]
    rows: list[list[object]]
    status: tuple[str, str]
    footer: list[tuple[str, str]] = field(default_factory=list)
    intro: str = ""


def _tz() -> ZoneInfo:
    return ZoneInfo(os.environ.get("SEA_COMPANY_TIMEZONE") or "America/Sao_Paulo")


def _when(value) -> str:
    if value is None:
        return "-"
    if isinstance(value, datetime) and value.tzinfo is not None:
        value = value.astimezone(_tz())
    return value.strftime("%d/%m/%Y %H:%M:%S")


def _order(order_type, order_number) -> str:
    return " ".join(x for x in (order_type, order_number) if x) or "-"


def _person(db, username: str | None) -> str:
    if not username:
        return "-"
    name = db.execute(text("SELECT NULLIF(full_name, '') FROM users WHERE username = :u"),
                      {"u": username}).scalar()
    return f"{name} ({username})" if name and name != username else username


def _receipt(db, n) -> Report | None:
    ids = (n.details or {}).get("receipt_ids")
    rows = db.execute(
        text(
            f"""
            SELECT r.received_at, r.received_by, r.quantity_received, i.sku, i.item_name, i.destino,
                   UPPER(COALESCE(l.uom, i.uom)) AS uom, b.bin_code,
                   {destino.order_type_sql()} AS order_type,
                   {destino.order_number_sql(ot_fallback=False)} AS order_number,
                   p.po_number, p.reservation_number, p.requester_name
            FROM item_receipts r
            JOIN purchase_orders p ON p.po_id = r.po_id
            JOIN items i ON i.item_id = r.item_id
            LEFT JOIN purchase_order_lines l ON l.po_line_id = r.po_line_id
            LEFT JOIN bins b ON b.bin_id = r.bin_id
            WHERE (CAST(:ids AS INT[]) IS NOT NULL AND r.receipt_id = ANY(:ids))
               OR (CAST(:ids AS INT[]) IS NULL AND p.po_number = :ot)
            ORDER BY i.sku, r.receipt_id
            """
        ),
        {"ids": ids, "ot": n.ot},
    ).fetchall()
    if not rows:
        return None
    cat = destino.catalogo(db)
    first = rows[0]
    who = _person(db, first.received_by)
    return Report(
        title="Relatório de recebimento", subject_ref=f"OT {first.po_number}",
        subtitle=[("Local", f"{n.warehouse_code} - {n.warehouse_name}"),
                  ("Reserva", first.reservation_number or "-"),
                  ("Solicitante", first.requester_name or "-")],
        band=f"OT: {first.po_number}",
        columns=["OT", "Reserva", "Material", "Descrição Material", "Quantidade", "Unidade",
                 "Ordem", "Endereço", "Recebedor", "Data/Hora Recebimento", "Status"],
        rows=[[r.po_number, r.reservation_number or "-", r.sku, r.item_name,
               r.quantity_received, r.uom or "-",
               _order(r.order_type, r.order_number) if r.destino == destino.ORDEM
               else f"{cat.label(r.destino)} (sem ordem)",
               r.bin_code or "-", _person(db, r.received_by), _when(r.received_at)]
              for r in rows],
        status=("Recebido", "ok"),
        footer=[("Recebedor", who)],
        intro="Material recebido e aguardando armazenagem.",
    )


def _storage(db, n) -> Report | None:
    rows = db.execute(
        text(
            f"""
            SELECT t.transferred_at, t.transferred_by, t.quantity, i.sku, i.item_name, i.destino,
                   UPPER(COALESCE(pl.uom, i.uom)) AS uom, fb.bin_code AS origem,
                   tb.bin_code AS endereco, tw.warehouse_code AS local,
                   {destino.order_type_sql("pl", "p")} AS order_type,
                   {destino.order_number_sql("pl", "p", ot_fallback=False)} AS order_number,
                   p.reservation_number, p.requester_name
            FROM bin_transfers t
            JOIN items i ON i.item_id = t.item_id
            JOIN bins fb ON fb.bin_id = t.from_bin_id
            JOIN bins tb ON tb.bin_id = t.to_bin_id
            JOIN warehouses tw ON tw.warehouse_id = tb.warehouse_id
            LEFT JOIN purchase_orders p ON p.po_number = t.lot_number AND p.sea_document IS NOT NULL
            LEFT JOIN LATERAL (
                SELECT x.uom, x.service_order_type, x.service_order_number
                FROM purchase_order_lines x WHERE x.po_id = p.po_id AND x.item_id = t.item_id
                ORDER BY x.po_line_id LIMIT 1
            ) pl ON TRUE
            WHERE t.lot_number = :ot AND t.transfer_type = 'PUTAWAY'
            ORDER BY t.transferred_at, t.transfer_id
            """
        ),
        {"ot": n.ot},
    ).fetchall()
    if not rows:
        return None
    cat = destino.catalogo(db)
    last = rows[-1]
    return Report(
        title="Relatório de armazenamento", subject_ref=f"OT {n.ot}",
        subtitle=[("Local", f"{n.warehouse_code} - {n.warehouse_name}"),
                  ("Reserva", last.reservation_number or "-"),
                  ("Solicitante", last.requester_name or "-")],
        band=f"OT: {n.ot}",
        columns=["OT", "Material", "Descrição Material", "Quantidade", "Unidade", "Ordem",
                 "De", "Endereço", "Local", "Armazenado por", "Data/Hora Armazenagem", "Status"],
        rows=[[n.ot, r.sku, r.item_name, r.quantity, r.uom or "-",
               _order(r.order_type, r.order_number) if r.destino == destino.ORDEM
               else f"{cat.label(r.destino)} (sem ordem)",
               r.origem, r.endereco, r.local, _person(db, r.transferred_by),
               _when(r.transferred_at)] for r in rows],
        status=("Armazenado", "ok"),
        footer=[("Armazenado por", _person(db, last.transferred_by))],
        intro="Todo o material recebido desta OT está armazenado.",
    )


_WITHDRAWAL_STATUS = {
    "RETIRADA_SOLICITADA": ("Aguardando avaliação", "wait",
                            "Pedido de retirada feito; aguarda a avaliação."),
    "RETIRADA_APROVADA": ("Aprovada", "ok", "Retirada aprovada; aguarda quem faça a separação."),
    "RETIRADA_CANCELADA": ("Cancelada", "bad", "Retirada cancelada; não é preciso continuar."),
    "RETIRADA_ENTREGUE": ("Entregue", "ok", "Material entregue e baixado do estoque."),
}


def _withdrawal(db, n) -> Report | None:
    w = db.execute(
        text(
            """
            SELECT w.*, p.po_number, p.reservation_number, p.requester_name
            FROM withdrawals w LEFT JOIN purchase_orders p ON p.po_id = w.po_id
            WHERE w.withdrawal_id = :id
            """
        ),
        {"id": n.withdrawal_id},
    ).fetchone()
    if w is None:
        return None
    lines = db.execute(
        text(
            f"""
            SELECT i.sku, i.item_name, i.destino, wl.quantity, b.bin_code,
                   UPPER(COALESCE(pl.uom, i.uom)) AS uom,
                   {destino.order_type_sql("pl", "p")} AS order_type,
                   {destino.order_number_sql("pl", "p", ot_fallback=False)} AS order_number
            FROM withdrawal_lines wl
            JOIN withdrawals w ON w.withdrawal_id = wl.withdrawal_id
            JOIN items i ON i.item_id = wl.item_id
            JOIN bins b ON b.bin_id = wl.bin_id
            LEFT JOIN purchase_orders p ON p.po_id = w.po_id
            LEFT JOIN LATERAL (
                SELECT x.uom, x.service_order_type, x.service_order_number
                FROM purchase_order_lines x WHERE x.po_id = p.po_id AND x.item_id = wl.item_id
                ORDER BY x.po_line_id LIMIT 1
            ) pl ON TRUE
            WHERE wl.withdrawal_id = :id ORDER BY wl.withdrawal_line_id
            """
        ),
        {"id": n.withdrawal_id},
    ).fetchall()
    cat = destino.catalogo(db)
    label, tone, intro = _WITHDRAWAL_STATUS[n.kind]
    requester = (f"{w.requester_email} (terminal)" if w.requester_email
                 else _person(db, w.requested_by))
    subtitle = [("Local", f"{n.warehouse_code} - {n.warehouse_name}"),
                ("OT", w.po_number or "-"), ("Solicitado em", _when(w.requested_at))]
    if w.evaluated_by:
        subtitle.append(("Avaliado por", f"{_person(db, w.evaluated_by)} em {_when(w.evaluated_at)}"))
    if n.kind == "RETIRADA_CANCELADA":
        subtitle.append(("Motivo", w.cancel_reason or "-"))
    if w.delivered_at:
        subtitle.append(("Entregue a", f"{w.delivered_to_name or '-'} em {_when(w.delivered_at)}"))
    footer = [("Solicitante", requester)]
    if w.picked_by:
        footer.append(("Separador", _person(db, w.picked_by)))
    return Report(
        title="Relatório de retirada", subject_ref=f"Pedido nº {w.withdrawal_id}",
        subtitle=subtitle, band=f"Pedido nº {w.withdrawal_id} · OT {w.po_number or '-'}",
        columns=["Pedido", "OT", "Material", "Descrição Material", "Quantidade", "Unidade",
                 "Ordem", "Endereço", "Solicitante", "Data/Hora Solicitação", "Status"],
        rows=[[w.withdrawal_id, w.po_number or "-", ln.sku, ln.item_name, ln.quantity,
               ln.uom or "-",
               _order(ln.order_type, ln.order_number) if ln.destino == destino.ORDEM
               else f"{cat.label(ln.destino)} (sem ordem)",
               ln.bin_code, requester, _when(w.requested_at)] for ln in lines],
        status=(label, tone), footer=footer, intro=intro,
    )


_BUILDERS = {"RECEBIMENTO": _receipt, "ARMAZENAGEM_CONCLUIDA": _storage}


def _report(db, n) -> Report | None:
    if n.kind in _WITHDRAWAL_STATUS:
        return _withdrawal(db, n) if n.withdrawal_id else None
    builder = _BUILDERS.get(n.kind)
    return builder(db, n) if builder else None


def _cell(value, *, muted=False, bold=False) -> str:
    color = _MUTED if muted else _TEXT
    weight = "700" if bold else "400"
    return (f'<td align="center" style="padding:14px 10px;border-top:1px solid {_LINE};'
            f'color:{color};font-size:13px;font-weight:{weight};line-height:1.45">'
            f"{escape(str(value))}</td>")


def _status_pill(status: tuple[str, str]) -> str:
    bg, fg = _STATUS_COLORS[status[1]]
    return (f'<td align="center" style="padding:14px 10px;border-top:1px solid {_LINE}">'
            f'<span style="background:{bg};color:{fg};font-size:12px;font-weight:700;'
            f'padding:3px 8px;border-radius:4px;white-space:nowrap">{escape(status[0])}</span></td>')


_MUTED_COLUMNS = {"Reserva", "Material", "Unidade", "Endereço", "De", "Local", "OT"}
_BOLD_COLUMNS = {"Quantidade"}


def html_body(report: Report, n, logo_src: str) -> str:
    head = "".join(
        f'<th align="center" style="padding:12px 10px;background:{_HEAD};color:{_SOFT};'
        f'font-size:12px;font-weight:700">{escape(c)}</th>' for c in report.columns)
    body_rows = []
    for row in report.rows:
        cells = [_cell(v, muted=c in _MUTED_COLUMNS, bold=c in _BOLD_COLUMNS)
                 for c, v in zip(report.columns, row)]
        body_rows.append(f'<tr style="background:{_ROW}">{"".join(cells)}'
                         f"{_status_pill(report.status)}</tr>")
    subtitle = " &bull; ".join(
        f'{escape(k)}: <strong style="color:{_TEXT}">{escape(str(v))}</strong>'
        for k, v in report.subtitle)
    footer = "&nbsp;&nbsp;&nbsp;".join(
        f'<span style="color:{_MUTED};font-size:11px;font-weight:700;text-transform:uppercase;'
        f'letter-spacing:.5px">{escape(k)}</span> <strong style="color:{_TEXT};font-size:12px">'
        f"{escape(v)}</strong>" for k, v in report.footer)
    updated = _when(n.created_at)[:-3]
    return f"""<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<meta name="color-scheme" content="dark"><title>{escape(report.title)}</title></head>
<body style="margin:0;padding:0;background:{_BG}">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" bgcolor="{_BG}" style="background:{_BG};font-family:Arial,Helvetica,sans-serif">
<tr><td align="center" style="padding:28px 16px">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:1160px">
<tr>
<td style="padding:8px 0 22px"><img src="{logo_src}" width="220" height="52" alt="SEA - Sistema de Entrada e Armazenamento" style="display:block;border:0"></td>
<td align="right" style="padding:8px 0 22px;color:{_MUTED};font-size:11px"><span style="font-weight:700;letter-spacing:.8px">ATUALIZADO EM</span> <span style="color:{_SOFT}">{escape(updated.replace(" ", " às ", 1))}</span></td>
</tr>
<tr><td colspan="2" style="border-top:1px solid {_LINE};font-size:0;line-height:0">&nbsp;</td></tr>
<tr><td colspan="2" style="padding:30px 0 6px;color:{_TEXT};font-size:20px"><strong>{escape(report.title)} |</strong> {escape(report.subject_ref)}</td></tr>
<tr><td colspan="2" style="padding:0 0 6px;color:{_MUTED};font-size:12px;line-height:1.6">{subtitle}</td></tr>
<tr><td colspan="2" style="padding:0 0 18px;color:{_SOFT};font-size:13px">{escape(report.intro)}</td></tr>
<tr><td colspan="2">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border:1px solid {_LINE};border-radius:6px;border-collapse:separate;background:{_PANEL};overflow:hidden">
<tr><td colspan="{len(report.columns)}" style="background:{_BAND};padding:22px 18px;color:#FFFFFF;font-size:14px;font-weight:700">&#9638;&nbsp; {escape(report.band)}</td></tr>
<tr>{head}</tr>
{"".join(body_rows)}
</table></td></tr>
<tr>
<td style="padding:10px 0;vertical-align:top">{footer}</td>
<td align="right" style="padding:10px 0;color:{_MUTED};font-size:12px;vertical-align:top">Atenciosamente, <strong style="color:{_TEXT}">{SIGNATURE}</strong></td>
</tr>
<tr><td colspan="2" style="padding:22px 0 0;color:#7D848E;font-size:11px">Mensagem automática do SEA - Sistema de Entrada e Armazenamento. Horários de Brasília.</td></tr>
</table></td></tr></table></body></html>"""


def text_body(report: Report | None, n) -> str:
    if report is None:
        return (f"{n.title}\n\n{n.message}\n\nLocal: {n.warehouse_code} - {n.warehouse_name}\n"
                f"Responsável: {n.created_by or '-'}\nData/hora: {_when(n.created_at)}\n\n"
                "Mensagem automática do SEA - Sistema de Entrada e Armazenamento.")
    lines = [f"{report.title} | {report.subject_ref}", report.intro, ""]
    lines += [f"{k}: {v}" for k, v in report.subtitle]
    lines.append("")
    for row in report.rows:
        lines.append(" | ".join(f"{c}: {v}" for c, v in zip(report.columns, row))
                     + f" | Status: {report.status[0]}")
    lines.append("")
    lines += [f"{k}: {v}" for k, v in report.footer]
    lines += ["", f"Atenciosamente, {SIGNATURE}",
              "Mensagem automática do SEA - Sistema de Entrada e Armazenamento."]
    return "\n".join(lines)


def compose(db, n, base_subject: str) -> tuple[str, str, str | None]:
    report = _report(db, n)
    if report is None:
        return base_subject, text_body(None, n), None
    subject = f"{base_subject} | {report.subject_ref}"
    return subject, text_body(report, n), html_body(report, n, f"cid:{LOGO_CID}")


def logo_bytes() -> bytes:
    return LOGO_PATH.read_bytes()


def _user_email(db, username: str | None) -> list[str]:
    if not username:
        return []
    email = db.execute(text("SELECT email FROM users WHERE username = :u AND is_active = TRUE"),
                       {"u": username}).scalar()
    return [email] if email else []


def _page_emails(db, warehouse_id: int, page: str) -> list[str]:
    rows = db.execute(
        text(
            """
            SELECT u.email FROM users u
            WHERE u.is_active = TRUE AND u.email IS NOT NULL AND u.role <> 'ADMIN'
              AND :wid = ANY(u.warehouse_ids)
              AND EXISTS (SELECT 1 FROM user_page_permissions pp
                          WHERE pp.user_id = u.user_id AND pp.page_key = :page)
            ORDER BY u.user_id
            """
        ),
        {"wid": warehouse_id, "page": page},
    ).fetchall()
    return [r.email for r in rows]


def recipients(db, n) -> list[str]:
    found: list[str] = []
    if n.kind in ("RECEBIMENTO", "ARMAZENAGEM_CONCLUIDA"):
        found += _user_email(db, n.created_by)
    elif n.kind in _WITHDRAWAL_STATUS and n.withdrawal_id:
        w = db.execute(
            text("SELECT requested_by, requester_email, picked_by, evaluated_by "
                 "FROM withdrawals WHERE withdrawal_id = :id"), {"id": n.withdrawal_id},
        ).fetchone()
        if w is not None:
            found += [w.requester_email] if w.requester_email else _user_email(db, w.requested_by)
            if n.kind == "RETIRADA_SOLICITADA":
                found += _page_emails(db, n.warehouse_id, "retirada-avaliar")
            elif n.kind == "RETIRADA_APROVADA":
                found += _page_emails(db, n.warehouse_id, "retirada-fazer")
            elif n.kind == "RETIRADA_CANCELADA":
                found += _user_email(db, w.picked_by)
            elif n.kind == "RETIRADA_ENTREGUE":
                found += _user_email(db, w.picked_by) + _user_email(db, w.evaluated_by)
    return [e for e in found if e and _EMAIL.match(e)]


def merge(*groups: list[str]) -> list[str]:
    seen, out = set(), []
    for group in groups:
        for email in group:
            key = email.strip().lower()
            if key and key not in seen:
                seen.add(key)
                out.append(email.strip())
    return out
