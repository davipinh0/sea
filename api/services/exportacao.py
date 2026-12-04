from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import text

from constants import AREA_ACCESS_PAGES
from services import destino, emprestimo, estoque_area, saida_area
from services import sea_service as sea

ROW_LIMIT = 100_000
AREA, ORDEM, GERAL = "area", "ordem", "geral"
GROUPS = {AREA: "Áreas", ORDEM: "Ordens", "cadastros": "Cadastros", "log": "Log de auditoria"}

_SITUACAO = {destino.STATUS_ZERADO: "Zerado", destino.STATUS_CRITICO: "Crítico",
             destino.STATUS_REPOR: "Repor", destino.STATUS_NORMAL: "Normal"}
_RETIRADA = {"REQUESTED": "Aguardando avaliação", "APPROVED": "Aprovada", "PICKING": "Em separação",
             "READY": "Pronta", "DELIVERED": "Entregue", "REJECTED": "Negada",
             "CANCELLED": "Cancelada"}


class ExportError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Report:
    key: str
    label: str
    group: str
    scope: str
    pages: tuple[str, ...]
    period: bool
    run: Callable


def _tz() -> ZoneInfo:
    return ZoneInfo(os.environ.get("SEA_COMPANY_TIMEZONE") or "America/Sao_Paulo")


def _local(value):
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if isinstance(value, datetime) and value.tzinfo is not None:
        value = value.astimezone(_tz()).replace(tzinfo=None)
    return value


def today_text() -> str:
    return datetime.now(_tz()).date().isoformat()


def _day(value):
    return date.fromisoformat(value) if isinstance(value, str) else value


def _limit_error() -> ExportError:
    return ExportError(f"Mais de {ROW_LIMIT:,} linhas: escolha um período menor."
                       .replace(",", "."), status=413)


def _too_many(rows) -> None:
    if len(rows) > ROW_LIMIT:
        raise _limit_error()


def _area_estoque(db, ctx):
    cat = destino.catalogo(db)
    rows = estoque_area.stock_index(db, ctx["area"])
    return (
        ["Material", "Descrição", "Tipo", "Criticidade", "Quantidade Real", "Estoque Mínimo",
         "Ponto de Reposição", "Situação", "UM", "MRP", "Status", "VLR Unit", "VLR BRT",
         "Valor em estoque", "Contrato", "Item"],
        [[r["code"], r["description"],
          cat.tipo_label(r["tipo_material"]) if r["tipo_material"] else None, r["criticidade"],
          r["quantity"], r["estoque_minimo"], r["ponto_reposicao"], _SITUACAO.get(r["status"]),
          r["uom"], r["mrp"], r["status_material"], r["valor_unitario"], r["valor_bruto"],
          r["valor_estoque"], r["contrato"], r["item_contrato"]] for r in rows],
    )


def _area_saidas(db, ctx):
    data = saida_area.list_saidas(db, ctx["area"], de=ctx["de"], ate=ctx["ate"],
                                  limit=ROW_LIMIT)
    if data["truncated"]:
        raise _limit_error()
    return (
        ["Data", "Código", "Descrição", "Qtd", "Matrícula", "Funcionário", "Coordenação", "CC",
         "Custo unitário", "Custo bruto", "Obs", "Responsável", "Origem", "Registrada em"],
        [[_day(r["data"]), r["material_code"], r["descricao"], r["quantidade"], r["matricula"],
          r["funcionario"], r["coordenacao"], r["centro_custo"], r["custo_unitario"],
          r["custo_bruto"], r["obs"], r["responsavel"],
          "SEA" if r["origem"] == "SEA" else "Planilha", _local(r["registrada_em"])]
         for r in data["linhas"]],
    )


def _area_entradas(db, ctx):
    data = saida_area.list_entradas(db, ctx["area"], de=ctx["de"], ate=ctx["ate"],
                                    limit=ROW_LIMIT)
    if data["truncated"]:
        raise _limit_error()
    return (
        ["Data", "Código", "Descrição", "Qtd", "OT", "Reserva", "Solicitante", "Recebido em",
         "Recebedor", "Armazenado em", "Armazenado por", "Origem", "Endereço", "Tipo"],
        [[_day(r["data"]), r["material_code"], r["descricao"], r["quantidade"], r["ot"],
          r["reserva"], r["solicitante"], _local(r["recebido_em"]), r["recebedor"],
          _local(r["armazenado_em"]), r["armazenado_por"], r["origem"], r["endereco"],
          "Armazenagem" if r["tipo"] == "ARMAZENAGEM" else "Transferência"]
         for r in data["linhas"]],
    )


def _area_emprestimos(db, ctx):
    data = emprestimo.list_loans(db, ctx["area"], only_open=False, de=ctx["de"], ate=ctx["ate"],
                                 limit=ROW_LIMIT + 1)
    loans = data["emprestimos"]
    _too_many(loans)

    def situacao(x):
        if not x["aberto"]:
            return "Devolvida"
        return f"Atrasada ({x['dias_atraso']} d)" if x["atrasado"] else "No prazo"

    return (
        ["Ferramenta", "Descrição", "Qtd", "Matrícula", "Funcionário", "Coordenação", "CC",
         "Emprestada em", "Emprestada por", "Prazo", "Devolvida em", "Recebida por",
         "Tempo de uso (h)", "Situação", "Obs", "Obs da devolução"],
        [[x["material_code"], x["descricao"], x["quantidade"], x["matricula"], x["funcionario"],
          x["coordenacao"], x["centro_custo"], _local(x["emprestado_em"]), x["emprestado_por"],
          _day(x["prazo"]), _local(x["devolvido_em"]), x["recebido_por"], x["tempo_uso_horas"],
          situacao(x), x["obs"], x["obs_devolucao"]] for x in loans],
    )


def _ordem_estoque(db, ctx):
    rows = db.execute(
        text(
            f"""
            SELECT b.bin_code, b.bin_type, i.sku, i.item_name, inv.lot_number,
                   inv.quantity_on_hand, inv.quantity_allocated,
                   {sea.ORDER_OF_STOCK_COLUMNS}
            FROM inventory inv
            JOIN items i ON i.item_id = inv.item_id
            JOIN bins b ON b.bin_id = inv.bin_id
            {sea.ORDER_OF_STOCK_JOIN}
            WHERE inv.warehouse_id = :w AND inv.quantity_on_hand > 0
            ORDER BY b.bin_code, i.sku, inv.lot_number
            LIMIT :limit
            """
        ),
        {"w": ctx["warehouse"].warehouse_id, "limit": ROW_LIMIT + 1},
    ).fetchall()
    _too_many(rows)
    cat = destino.catalogo(db)
    return (
        ["Endereço", "Recebimento", "Código", "Descrição", "OT", "Tipo da ordem", "Ordem",
         "Destino", "Quantidade", "Reservada", "Disponível"],
        [[r.bin_code, r.bin_type in sea.STAGING_TYPES, r.sku, r.item_name, r.lot_number,
          r.order_type, r.order_number, cat.label(r.destino), r.quantity_on_hand,
          r.quantity_allocated, max(0, r.quantity_on_hand - r.quantity_allocated)]
         for r in rows],
    )


def _period_sql(column: str) -> str:
    return (f"(CAST(:de AS DATE) IS NULL OR ({column} AT TIME ZONE :tz)::date >= :de) "
            f"AND (CAST(:ate AS DATE) IS NULL OR ({column} AT TIME ZONE :tz)::date <= :ate)")


def _ordem_recebimentos(db, ctx):
    rows = db.execute(
        text(
            f"""
            SELECT r.received_at, p.po_number, {destino.order_type_sql()} AS order_type,
                   {destino.order_number_sql()} AS order_number, i.sku, i.item_name,
                   i.destino, r.quantity_received, r.received_by, b.bin_code,
                   p.reservation_number, p.requester_name
            FROM item_receipts r
            JOIN purchase_orders p ON p.po_id = r.po_id
            JOIN items i ON i.item_id = r.item_id
            LEFT JOIN purchase_order_lines l ON l.po_line_id = r.po_line_id
            LEFT JOIN bins b ON b.bin_id = r.bin_id
            WHERE r.warehouse_id = :w AND {_period_sql("r.received_at")}
            ORDER BY r.received_at DESC, r.receipt_id DESC
            LIMIT :limit
            """
        ),
        {"w": ctx["warehouse"].warehouse_id, "de": ctx["de"], "ate": ctx["ate"],
         "tz": _tz().key, "limit": ROW_LIMIT + 1},
    ).fetchall()
    _too_many(rows)
    cat = destino.catalogo(db)
    return (
        ["Recebido em", "OT", "Tipo da ordem", "Ordem", "Código", "Descrição", "Destino",
         "Qtd recebida", "Recebido por", "Endereço", "Reserva", "Solicitante"],
        [[_local(r.received_at), r.po_number, r.order_type, r.order_number, r.sku,
          r.item_name, cat.label(r.destino), r.quantity_received, r.received_by, r.bin_code,
          r.reservation_number, r.requester_name] for r in rows],
    )


def _ordem_retiradas(db, ctx):
    rows = db.execute(
        text(
            f"""
            SELECT w.withdrawal_id, w.status, p.po_number, w.requested_at, w.requested_by,
                   w.requester_email, w.evaluated_by, w.evaluated_at, w.picked_by,
                   w.delivered_at, w.delivered_to_name, w.confirmed_by, w.cancelled_by,
                   w.cancelled_at, COALESCE(w.cancel_reason, w.evaluation_note) AS motivo,
                   i.sku, i.item_name, b.bin_code, wl.quantity
            FROM withdrawals w
            LEFT JOIN purchase_orders p ON p.po_id = w.po_id
            LEFT JOIN withdrawal_lines wl ON wl.withdrawal_id = w.withdrawal_id
            LEFT JOIN items i ON i.item_id = wl.item_id
            LEFT JOIN bins b ON b.bin_id = wl.bin_id
            WHERE w.warehouse_id = :w AND {_period_sql("w.requested_at")}
            ORDER BY w.requested_at DESC, w.withdrawal_id DESC, wl.withdrawal_line_id
            LIMIT :limit
            """
        ),
        {"w": ctx["warehouse"].warehouse_id, "de": ctx["de"], "ate": ctx["ate"],
         "tz": _tz().key, "limit": ROW_LIMIT + 1},
    ).fetchall()
    _too_many(rows)
    return (
        ["Pedido", "Situação", "OT", "Solicitado em", "Solicitante", "E-mail", "Avaliado por",
         "Avaliado em", "Separado por", "Entregue em", "Entregue a", "Confirmado por",
         "Cancelado por", "Cancelado em", "Motivo", "Código", "Descrição", "Endereço", "Qtd"],
        [[r.withdrawal_id, _RETIRADA.get(r.status, r.status), r.po_number,
          _local(r.requested_at), r.requested_by, r.requester_email, r.evaluated_by,
          _local(r.evaluated_at), r.picked_by, _local(r.delivered_at), r.delivered_to_name,
          r.confirmed_by, r.cancelled_by, _local(r.cancelled_at), r.motivo, r.sku, r.item_name,
          r.bin_code, r.quantity] for r in rows],
    )


def _materiais(db, ctx):
    rows = db.execute(
        text("SELECT * FROM sap_materials ORDER BY destino, material_code LIMIT :limit"),
        {"limit": ROW_LIMIT + 1},
    ).fetchall()
    _too_many(rows)
    cat = destino.catalogo(db)
    return (
        ["Código", "Descrição", "UM", "Destino", "Tipo", "Criticidade", "Estoque Mínimo",
         "Ponto de Reposição", "MRP", "Status", "VLR Unit", "Contrato", "Item",
         "Peso da caixa (kg)", "Atualizado em"],
        [[r.material_code, r.description, r.uom, cat.label(r.destino),
          cat.tipo_label(r.tipo_material) if r.tipo_material else None, r.criticidade,
          r.estoque_minimo, r.ponto_reposicao, r.mrp, r.status_material, r.valor_unitario,
          r.contrato, r.item_contrato, r.pack_weight_kg, _local(r.updated_at)] for r in rows],
    )


def _funcionarios(db, ctx):
    rows = db.execute(
        text("SELECT matricula, nome, coordenacao, centro_custo, ativo, atualizado_em "
             "FROM sea_funcionarios ORDER BY nome, matricula LIMIT :limit"),
        {"limit": ROW_LIMIT + 1},
    ).fetchall()
    _too_many(rows)
    return (
        ["Matrícula", "Funcionário", "Coordenação", "CC", "Ativo", "Atualizado em"],
        [[r.matricula, r.nome, r.coordenacao, r.centro_custo, r.ativo, _local(r.atualizado_em)]
         for r in rows],
    )


def _usuarios(db, ctx):
    rows = db.execute(
        text(
            """
            SELECT u.username, u.full_name, u.email, u.role, u.is_active, u.created_at,
                   u.last_login, u.web_login_approval,
                   (SELECT string_agg(w.warehouse_code, ', ' ORDER BY w.warehouse_code)
                      FROM warehouses w WHERE w.warehouse_id = ANY(u.warehouse_ids)) AS locais,
                   (SELECT string_agg(pp.page_key, ', ' ORDER BY pp.page_key)
                      FROM user_page_permissions pp WHERE pp.user_id = u.user_id) AS permissoes
            FROM users u ORDER BY u.username
            """
        ),
    ).fetchall()
    return (
        ["Usuário", "Nome", "E-mail", "Perfil", "Ativo", "Criado em", "Último login",
         "Login confirmado no celular", "Locais", "Permissões"],
        [[r.username, r.full_name, r.email, "Administrador" if r.role == "ADMIN" else "Usuário",
          r.is_active, _local(r.created_at), _local(r.last_login), r.web_login_approval,
          "Todos" if r.role == "ADMIN" else r.locais,
          "Todas" if r.role == "ADMIN" else r.permissoes] for r in rows],
    )


def _auditoria(db, ctx):
    rows = db.execute(
        text(
            f"""
            SELECT al.log_id, al.created_at, al.action_type, al.entity_type, al.entity_id,
                   al.user_id, w.warehouse_code, al.details
            FROM audit_log al LEFT JOIN warehouses w ON w.warehouse_id = al.warehouse_id
            WHERE {_period_sql("al.created_at")}
            ORDER BY al.log_id DESC
            LIMIT :limit
            """
        ),
        {"de": ctx["de"], "ate": ctx["ate"], "tz": _tz().key, "limit": ROW_LIMIT + 1},
    ).fetchall()
    _too_many(rows)
    return (
        ["Registro", "Data e hora", "Ação", "Entidade", "ID", "Usuário", "Local", "Detalhes"],
        [[r.log_id, _local(r.created_at), r.action_type, r.entity_type, r.entity_id, r.user_id,
          r.warehouse_code,
          json.dumps(r.details, ensure_ascii=False, default=str) if r.details else None]
         for r in rows],
    )


REPORTS: dict[str, Report] = {r.key: r for r in (
    Report("area-estoque", "Estoque da área (índice)", AREA, AREA, AREA_ACCESS_PAGES, False,
           _area_estoque),
    Report("area-saidas", "Saídas de material", AREA, AREA, AREA_ACCESS_PAGES, True,
           _area_saidas),
    Report("area-entradas", "Entradas na área", AREA, AREA, AREA_ACCESS_PAGES, True,
           _area_entradas),
    Report("area-emprestimos", "Empréstimos de ferramenta", AREA, AREA, AREA_ACCESS_PAGES, True,
           _area_emprestimos),
    Report("ordem-estoque", "Estoque por endereço", ORDEM, ORDEM, ("inventory",), False,
           _ordem_estoque),
    Report("ordem-recebimentos", "Materiais recebidos", ORDEM, ORDEM,
           ("receiving", "purchase-orders", "putaway"), True, _ordem_recebimentos),
    Report("ordem-retiradas", "Retiradas do terminal", ORDEM, ORDEM,
           ("retirada", "retirada-avaliar", "retirada-fazer"), True, _ordem_retiradas),
    Report("materiais", "Cadastro de materiais", "cadastros", GERAL, ("material-catalog",),
           False, _materiais),
    Report("funcionarios", "Funcionários", "cadastros", GERAL,
           (*AREA_ACCESS_PAGES, "imports"), False, _funcionarios),
    Report("usuarios", "Usuários", "cadastros", GERAL, ("users",), False, _usuarios),
    Report("auditoria", "Log de auditoria", "log", GERAL, ("audit-log",), True, _auditoria),
)}


def allowed(report: Report, pages: list[str] | None) -> bool:
    return pages is None or any(p in pages for p in report.pages)


def catalog(pages: list[str] | None) -> list[dict[str, object]]:
    return [{"key": r.key, "label": r.label, "group": r.group, "group_label": GROUPS[r.group],
             "scope": r.scope, "period": r.period}
            for r in REPORTS.values() if allowed(r, pages)]
