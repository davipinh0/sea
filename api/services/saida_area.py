from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import bindparam, text

from constants import BIN_PICKABLE_STAGING, BIN_STAGING
from services import destino, planilha
from services.audit_service import write_audit_log

STAGING = (BIN_STAGING, BIN_PICKABLE_STAGING)
FERRAMENTA = "FERRAMENTA"
ACTION_SAIDA = "AREA_SAIDA"
ACTION_SALDO = "AREA_SALDO_AJUSTADO"
ACTION_ENTREGAS_IMPORTADAS = "AREA_ENTREGAS_IMPORTADAS"
ACTION_FUNCIONARIO = "FUNCIONARIO_SALVO"
HISTORY_LIMIT = 3000
NOME_AUSENTE = "(sem nome na planilha)"
SEM_DESCRICAO = "(sem descrição na planilha)"
_TIPO_DO_HISTORICO = {destino.SALA_EPI: "EPI", destino.FERRAMENTARIA: "CONSUMIVEL"}


def _history_type(db, area_destino: str) -> str:
    return (_TIPO_DO_HISTORICO.get(area_destino)
            or destino.catalogo(db).tipos_da_area[area_destino][0])


class SaidaError(Exception):

    def __init__(self, message, status=409, **context):
        super().__init__(message)
        self.status = status
        self.context = context


def _tz() -> str:
    return os.environ.get("SEA_COMPANY_TIMEZONE") or "America/Sao_Paulo"


def _money(value) -> float | None:
    return float(value) if value is not None else None


def _funcionario_dict(row) -> dict[str, object]:
    return {"matricula": row.matricula, "nome": row.nome, "coordenacao": row.coordenacao,
            "centro_custo": row.centro_custo, "ativo": row.ativo}


def find_funcionario(db, matricula: str) -> dict[str, object] | None:
    row = db.execute(
        text("SELECT matricula, nome, coordenacao, centro_custo, ativo FROM sea_funcionarios "
             "WHERE matricula = :m"),
        {"m": matricula.strip()},
    ).fetchone()
    return _funcionario_dict(row) if row else None


def save_funcionario(db, *, matricula: str, nome: str, coordenacao: str | None,
                     centro_custo: str | None, ativo: bool = True) -> dict[str, object]:
    row = db.execute(
        text(
            """
            INSERT INTO sea_funcionarios (matricula, nome, coordenacao, centro_custo, ativo)
            VALUES (:m, :n, :c, :cc, :a)
            ON CONFLICT (matricula) DO UPDATE
            SET nome = EXCLUDED.nome, coordenacao = EXCLUDED.coordenacao,
                centro_custo = EXCLUDED.centro_custo, ativo = EXCLUDED.ativo,
                atualizado_em = NOW()
            RETURNING matricula, nome, coordenacao, centro_custo, ativo
            """
        ),
        {"m": matricula, "n": nome, "c": coordenacao, "cc": centro_custo, "a": ativo},
    ).fetchone()
    return _funcionario_dict(row)


def recent_for(db, area, matricula: str, limit: int = 8) -> list[dict[str, object]]:
    rows = db.execute(
        text(
            """
            SELECT s.data_saida, l.material_code, l.descricao, l.quantidade
            FROM sea_area_saidas s JOIN sea_area_saida_linhas l ON l.saida_id = s.saida_id
            WHERE s.warehouse_id = :w AND s.matricula = :m
            ORDER BY s.data_saida DESC, s.saida_id DESC, l.linha_id
            LIMIT :n
            """
        ),
        {"w": area.warehouse_id, "m": matricula, "n": limit},
    ).fetchall()
    return [{"data": r.data_saida.isoformat(), "material_code": r.material_code,
             "descricao": r.descricao, "quantidade": r.quantidade} for r in rows]


_FUNC_COLUMNS = {
    "matricula": ("matricula", "matricula do funcionario"),
    "nome": ("funcionario", "nome", "nome do funcionario", "colaborador"),
    "coordenacao": ("coordenacao", "area", "setor"),
    "centro_custo": ("cc", "centro de custo", "centro custo"),
    "ativo": ("ativo", "situacao"),
}


def _funcionario_from(row: dict) -> dict[str, object] | None:
    matricula = planilha.code(planilha.get(row, *_FUNC_COLUMNS["matricula"]), "Matrícula", 20)
    if matricula is None:
        return None
    ativo_raw = planilha.get(row, *_FUNC_COLUMNS["ativo"])
    ativo = True
    if not planilha.blank(ativo_raw):
        ativo = planilha.key(ativo_raw) not in ("nao", "n", "inativo", "false", "0", "desligado")
    return {
        "matricula": matricula,
        "nome": planilha.text(planilha.get(row, *_FUNC_COLUMNS["nome"]), "Funcionário", 120),
        "coordenacao": planilha.text(planilha.get(row, *_FUNC_COLUMNS["coordenacao"]),
                                     "Coordenação", 120),
        "centro_custo": planilha.code(planilha.get(row, *_FUNC_COLUMNS["centro_custo"]), "CC", 40),
        "ativo": ativo,
    }


def _error(idx: int, rec, message: str) -> dict[str, object]:
    error = {"row": idx, "error": message}
    if isinstance(rec, dict) and isinstance(rec.get("_linha"), int):
        error["linha"] = rec["_linha"]
    return error


def import_funcionarios(db, records: list) -> dict[str, object]:
    imported, ignored, errors = 0, 0, []
    for idx, rec in enumerate(records, 1):
        row = planilha.normalize(rec if isinstance(rec, dict) else {})
        try:
            data = _funcionario_from(row)
            if data is None:
                if all(planilha.blank(v) for v in row.values()):
                    ignored += 1
                    continue
                raise planilha.CellError("Matrícula: obrigatória.")
            if not data["nome"]:
                raise planilha.CellError("Funcionário: informe o nome.")
        except planilha.CellError as exc:
            errors.append(_error(idx, rec, str(exc)))
            continue
        save_funcionario(db, **data)
        imported += 1
    return {"total": len(records), "imported": imported, "ignored": ignored,
            "skipped": len(errors), "errors": errors}


def _materials(db, codes: list[str]):
    rows = db.execute(
        text(
            """
            SELECT c.code, i.item_id,
                   COALESCE(m.description, i.item_name) AS description,
                   COALESCE(m.destino, i.destino) AS destino,
                   COALESCE(m.tipo_material, i.tipo_material) AS tipo_material,
                   m.valor_unitario, COALESCE(m.uom, i.uom) AS uom
            FROM unnest(CAST(:codes AS TEXT[])) AS c(code)
            LEFT JOIN sap_materials m ON m.material_code = c.code
            LEFT JOIN items i ON i.sku = c.code
            """
        ),
        {"codes": codes},
    ).fetchall()
    return {r.code: r for r in rows}


def _stock_rows(db, area, item_id: int, *, free_only: bool = True):
    return db.execute(
        text(
            f"""
            SELECT inv.inventory_id, inv.bin_id, inv.lot_number, inv.quantity_on_hand,
                   inv.quantity_allocated
            FROM inventory inv JOIN bins b ON b.bin_id = inv.bin_id
            WHERE inv.item_id = :item AND inv.warehouse_id = :w AND b.bin_type NOT IN :staging
              {'AND inv.quantity_on_hand > inv.quantity_allocated' if free_only else ''}
            ORDER BY inv.inventory_id
            FOR UPDATE OF inv
            """
        ).bindparams(bindparam("staging", expanding=True)),
        {"item": item_id, "w": area.warehouse_id, "staging": list(STAGING)},
    ).fetchall()


def _deduct(db, rows, quantity: int) -> list[tuple]:
    taken, left = [], quantity
    for r in rows:
        if left <= 0:
            break
        part = min(left, r.quantity_on_hand - r.quantity_allocated)
        if part <= 0:
            continue
        db.execute(
            text("UPDATE inventory SET quantity_on_hand = quantity_on_hand - :q, "
                 "updated_at = NOW() WHERE inventory_id = :id"),
            {"q": part, "id": r.inventory_id},
        )
        taken.append((r, part))
        left -= part
    return taken


def register_saida(db, area, *, matricula: str, itens: list[dict], obs: str | None,
                   username: str, responsavel: str) -> dict[str, object]:
    funcionario = find_funcionario(db, matricula)
    if funcionario is None:
        raise SaidaError(
            f"A matrícula {matricula} não está cadastrada. Cadastre o funcionário ou importe a "
            "planilha de funcionários.", status=404, field="matricula")
    if not funcionario["ativo"]:
        raise SaidaError(f"A matrícula {matricula} está inativa.", status=409, field="matricula")
    codes = [i["material_code"].strip() for i in itens]
    if len(set(codes)) != len(codes):
        raise SaidaError("O mesmo material aparece mais de uma vez na entrega.", status=400)
    materials = _materials(db, codes)
    label = destino.label(db, area.destino)
    for code in codes:
        m = materials[code]
        if m.description is None:
            raise SaidaError(f"O material {code} não está no cadastro.", status=404,
                             material_code=code)
        if m.destino != area.destino:
            raise SaidaError(f"O material {code} não é da {label}.", status=409,
                             material_code=code)
        if m.tipo_material == FERRAMENTA:
            raise SaidaError(
                f"{code} é ferramenta: sai por empréstimo, com devolução, não por esta tela.",
                status=409, material_code=code)
        if m.item_id is None:
            raise SaidaError(f"{code} não tem estoque na {label}.", status=409,
                             material_code=code, available=0)

    plan = {}
    for item in sorted(itens, key=lambda i: materials[i["material_code"].strip()].item_id):
        code = item["material_code"].strip()
        m = materials[code]
        rows = _stock_rows(db, area, m.item_id)
        available = sum(r.quantity_on_hand - r.quantity_allocated for r in rows)
        if item["quantity"] > available:
            raise SaidaError(
                f"Saldo insuficiente de {code} ({m.description}) na {label}: "
                f"pedido {item['quantity']}, disponível {available}.",
                status=409, material_code=code, available=int(available))
        plan[code] = rows

    saida_id = db.execute(
        text(
            """
            INSERT INTO sea_area_saidas (warehouse_id, matricula, funcionario, coordenacao,
                                         centro_custo, obs, responsavel, origem, data_saida)
            VALUES (:w, :m, :f, :c, :cc, :obs, :resp, 'SEA', (NOW() AT TIME ZONE :tz)::date)
            RETURNING saida_id
            """
        ),
        {"w": area.warehouse_id, "m": funcionario["matricula"], "f": funcionario["nome"],
         "c": funcionario["coordenacao"], "cc": funcionario["centro_custo"], "obs": obs,
         "resp": responsavel, "tz": _tz()},
    ).scalar()

    lines, total = [], Decimal(0)
    for item in itens:
        code = item["material_code"].strip()
        m = materials[code]
        unit = m.valor_unitario
        gross = (unit * item["quantity"]).quantize(Decimal("0.01")) if unit is not None else None
        linha_id = db.execute(
            text(
                """
                INSERT INTO sea_area_saida_linhas (saida_id, material_code, descricao, item_id,
                                                   quantidade, custo_unitario, custo_bruto)
                VALUES (:s, :code, :desc, :item, :q, :unit, :gross) RETURNING linha_id
                """
            ),
            {"s": saida_id, "code": code, "desc": m.description[:200], "item": m.item_id,
             "q": item["quantity"], "unit": unit, "gross": gross},
        ).scalar()
        for r, part in _deduct(db, plan[code], item["quantity"]):
            db.execute(
                text("INSERT INTO sea_area_saida_baixas (linha_id, inventory_id, bin_id, "
                     "lot_number, quantidade) VALUES (:l, :inv, :bin, :lot, :q)"),
                {"l": linha_id, "inv": r.inventory_id, "bin": r.bin_id, "lot": r.lot_number,
                 "q": part},
            )
        total += gross or 0
        lines.append({"material_code": code, "descricao": m.description, "uom": m.uom,
                      "quantidade": item["quantity"], "custo_unitario": _money(unit),
                      "custo_bruto": _money(gross)})

    summary = {"saida_id": saida_id, "matricula": funcionario["matricula"],
               "funcionario": funcionario["nome"], "coordenacao": funcionario["coordenacao"],
               "centro_custo": funcionario["centro_custo"], "itens": lines,
               "custo_total": float(total), "obs": obs}
    write_audit_log(db, ACTION_SAIDA, "AREA_SAIDA", saida_id, username, area.warehouse_id,
                    details={**summary, "area": label})
    return summary


def _period(de, ate):
    return {"de": de, "ate": ate}


def list_saidas(db, area, *, de: date | None = None, ate: date | None = None,
                q: str | None = None, limit: int = HISTORY_LIMIT) -> dict[str, object]:
    rows = db.execute(
        text(
            """
            SELECT s.saida_id, s.data_saida, s.registrada_em, s.matricula, s.funcionario,
                   s.coordenacao, s.centro_custo, s.obs, s.responsavel, s.origem,
                   l.linha_id, l.material_code, l.descricao, l.quantidade, l.custo_unitario,
                   l.custo_bruto
            FROM sea_area_saidas s JOIN sea_area_saida_linhas l ON l.saida_id = s.saida_id
            WHERE s.warehouse_id = :w
              AND (CAST(:de AS DATE) IS NULL OR s.data_saida >= :de)
              AND (CAST(:ate AS DATE) IS NULL OR s.data_saida <= :ate)
              AND (CAST(:q AS TEXT) IS NULL OR l.material_code ILIKE :q OR l.descricao ILIKE :q
                   OR s.matricula ILIKE :q OR s.funcionario ILIKE :q
                   OR s.centro_custo ILIKE :q OR s.coordenacao ILIKE :q)
            ORDER BY s.data_saida DESC, s.saida_id DESC, l.linha_id
            LIMIT :limit
            """
        ),
        {"w": area.warehouse_id, **_period(de, ate), "q": f"%{q}%" if q else None,
         "limit": limit + 1},
    ).fetchall()
    truncated = len(rows) > limit
    rows = rows[:limit]
    return {
        "linhas": [
            {"linha_id": r.linha_id, "saida_id": r.saida_id, "data": r.data_saida.isoformat(),
             "registrada_em": r.registrada_em.isoformat() if r.origem == "SEA" else None,
             "material_code": r.material_code, "descricao": r.descricao,
             "quantidade": r.quantidade, "matricula": r.matricula,
             "funcionario": r.funcionario, "coordenacao": r.coordenacao,
             "centro_custo": r.centro_custo, "custo_unitario": _money(r.custo_unitario),
             "custo_bruto": _money(r.custo_bruto), "obs": r.obs,
             "responsavel": r.responsavel, "origem": r.origem}
            for r in rows
        ],
        "total_quantidade": sum(r.quantidade for r in rows),
        "total_custo": round(sum(float(r.custo_bruto or 0) for r in rows), 2),
        "truncated": truncated,
    }


def list_entradas(db, area, *, de: date | None = None, ate: date | None = None,
                  q: str | None = None, limit: int = HISTORY_LIMIT) -> dict[str, object]:
    rows = db.execute(
        text(
            """
            SELECT t.transfer_id, t.transferred_at, (t.transferred_at AT TIME ZONE :tz)::date AS dia,
                   i.sku, i.item_name, t.quantity, t.lot_number, t.transfer_type,
                   t.transferred_by, fw.warehouse_code AS origem, tb.bin_code,
                   p.reservation_number, p.requester_name, r.recebido_em, r.recebedores
            FROM bin_transfers t
            JOIN bins tb ON tb.bin_id = t.to_bin_id
            JOIN bins fb ON fb.bin_id = t.from_bin_id
            JOIN warehouses fw ON fw.warehouse_id = fb.warehouse_id
            JOIN items i ON i.item_id = t.item_id
            LEFT JOIN purchase_orders p
              ON p.po_number = t.lot_number AND p.sea_document IS NOT NULL
            LEFT JOIN LATERAL (
                SELECT MIN(x.received_at) AS recebido_em,
                       string_agg(DISTINCT x.received_by, ', ') AS recebedores
                FROM item_receipts x WHERE x.po_id = p.po_id AND x.item_id = t.item_id
            ) r ON TRUE
            WHERE tb.warehouse_id = :w AND fb.warehouse_id <> :w
              AND (CAST(:de AS DATE) IS NULL OR (t.transferred_at AT TIME ZONE :tz)::date >= :de)
              AND (CAST(:ate AS DATE) IS NULL OR (t.transferred_at AT TIME ZONE :tz)::date <= :ate)
              AND (CAST(:q AS TEXT) IS NULL OR i.sku ILIKE :q OR i.item_name ILIKE :q
                   OR t.lot_number ILIKE :q OR p.reservation_number ILIKE :q
                   OR p.requester_name ILIKE :q)
            ORDER BY t.transferred_at DESC, t.transfer_id DESC
            LIMIT :limit
            """
        ),
        {"w": area.warehouse_id, "tz": _tz(), **_period(de, ate),
         "q": f"%{q}%" if q else None, "limit": limit + 1},
    ).fetchall()
    truncated = len(rows) > limit
    rows = rows[:limit]
    return {
        "linhas": [
            {"transfer_id": r.transfer_id, "data": r.dia.isoformat(),
             "armazenado_em": r.transferred_at.isoformat(), "material_code": r.sku,
             "descricao": r.item_name, "quantidade": r.quantity, "ot": r.lot_number,
             "reserva": r.reservation_number, "solicitante": r.requester_name,
             "recebido_em": r.recebido_em.isoformat() if r.recebido_em else None,
             "recebedor": r.recebedores, "armazenado_por": r.transferred_by,
             "origem": r.origem, "endereco": r.bin_code,
             "tipo": "ARMAZENAGEM" if r.transfer_type == "PUTAWAY" else "TRANSFERENCIA"}
            for r in rows
        ],
        "total_quantidade": sum(r.quantity for r in rows),
        "truncated": truncated,
    }


_INDEX_COLUMNS = {
    "code": ("material", "codigo", "material code", "codigo do material", "cod material"),
    "description": ("descricao", "description", "descricao do material", "descricao breve"),
    "tipo": ("tipo", "tipo material", "tipo do material"),
    "criticidade": ("criticidade",),
    "quantidade": ("quantidade real", "quantidade", "qtd", "quantidade em estoque", "saldo"),
    "estoque_minimo": ("estoque minimo", "minimo"),
    "ponto_reposicao": ("ponto de reposicao", "ponto reposicao", "reposicao"),
    "uom": ("um", "unidade", "uom", "unidade de medida"),
    "mrp": ("mrp",),
    "status_material": ("status", "status material", "status do material"),
    "valor_unitario": ("vlr unit", "valor unitario", "vlr unitario", "custo unitario"),
    "contrato": ("contrato",),
    "item_contrato": ("item", "item contrato", "item do contrato"),
}


def _index_row(db, row: dict, area) -> dict[str, object]:
    def get(field):
        return planilha.get(row, *_INDEX_COLUMNS[field])

    code = planilha.code(get("code"), "Material", 50)
    if code is None:
        raise planilha.CellError("Material: informe o código.")
    tipo = destino.parse_tipo(db, get("tipo"))
    problem = destino.problem(db, area.destino, tipo)
    if problem:
        raise planilha.CellError(problem)
    values = {
        "code": code, "tipo": tipo,
        "description": planilha.text(get("description"), "Descrição", 200),
        "criticidade": destino.parse_code(get("criticidade")),
        "quantidade": planilha.integer(get("quantidade"), "Quantidade Real"),
        "estoque_minimo": planilha.integer(get("estoque_minimo"), "Estoque Mínimo"),
        "ponto_reposicao": planilha.integer(get("ponto_reposicao"), "Ponto de Reposição"),
        "uom": (planilha.text(get("uom"), "UM", 10) or "").upper() or None,
        "mrp": planilha.text(get("mrp"), "MRP", 20),
        "status_material": destino.parse_code(get("status_material")),
        "valor_unitario": planilha.money(get("valor_unitario"), "VLR Unit"),
        "contrato": planilha.code(get("contrato"), "Contrato", 40),
        "item_contrato": planilha.code(get("item_contrato"), "Item", 20),
    }
    for field, limit, label in (("criticidade", 20, "Criticidade"),
                                ("status_material", 10, "Status")):
        if values[field] is not None and len(values[field]) > limit:
            raise planilha.CellError(f"{label}: no máximo {limit} caracteres.")
    return values


def _general_bin(db, area) -> int:
    bin_id = db.execute(
        text(
            """
            SELECT bin_id FROM bins
            WHERE warehouse_id = :w AND is_active = TRUE AND bin_type NOT IN :staging
            ORDER BY putaway_sequence, bin_code LIMIT 1
            """
        ).bindparams(bindparam("staging", expanding=True)),
        {"w": area.warehouse_id, "staging": list(STAGING)},
    ).scalar()
    if bin_id is None:
        raise SaidaError(f"A {destino.label(db, area.destino)} não tem endereço de armazenagem. "
                         "Cadastre um em Estoque > Endereços.", status=409)
    return bin_id


def _ensure_item(db, values: dict, area) -> int:
    item_id = db.execute(text("SELECT item_id FROM items WHERE sku = :c"),
                         {"c": values["code"]}).scalar()
    if item_id is not None:
        return item_id
    return db.execute(
        text(
            """
            INSERT INTO items (sku, item_name, uom, external_id, destino, tipo_material)
            SELECT m.material_code, m.description, m.uom, :ext, m.destino, m.tipo_material
            FROM sap_materials m WHERE m.material_code = :c
            ON CONFLICT (sku) DO UPDATE SET sku = EXCLUDED.sku
            RETURNING item_id
            """
        ),
        {"c": values["code"], "ext": str(uuid.uuid4())},
    ).scalar()


def set_stock(db, area, item_id: int, target: int) -> tuple[int, int]:
    rows = _stock_rows(db, area, item_id, free_only=False)
    current = sum(r.quantity_on_hand for r in rows)
    if target > current:
        bin_id = _general_bin(db, area)
        existing = db.execute(
            text("SELECT inventory_id FROM inventory WHERE item_id = :i AND bin_id = :b "
                 "AND lot_number IS NULL ORDER BY inventory_id LIMIT 1 FOR UPDATE"),
            {"i": item_id, "b": bin_id},
        ).scalar()
        if existing:
            db.execute(text("UPDATE inventory SET quantity_on_hand = quantity_on_hand + :q, "
                            "updated_at = NOW() WHERE inventory_id = :id"),
                       {"q": target - current, "id": existing})
        else:
            db.execute(
                text("INSERT INTO inventory (item_id, bin_id, warehouse_id, quantity_on_hand) "
                     "VALUES (:i, :b, :w, :q)"),
                {"i": item_id, "b": bin_id, "w": area.warehouse_id, "q": target - current},
            )
    elif target < current:
        free = sum(r.quantity_on_hand - r.quantity_allocated for r in rows)
        if current - target > free:
            raise planilha.CellError(
                f"Quantidade Real {target}: há {current - free} reservado(s) para retirada; "
                "o saldo não pode ficar abaixo disso.")
        _deduct(db, rows, current - target)
    return current, target


def import_indice(db, area, records: list, *, ajustar_saldo: bool,
                  username: str) -> dict[str, object]:
    imported, ignored, errors, reclassified, adjustments = 0, 0, [], [], []
    for idx, rec in enumerate(records, 1):
        row = planilha.normalize(rec if isinstance(rec, dict) else {})
        if all(planilha.blank(v) for v in row.values()):
            ignored += 1
            continue
        db.execute(text("SAVEPOINT planilha_linha"))
        try:
            values = _index_row(db, row, area)
            current = db.execute(
                text("SELECT destino, description, estoque_minimo, ponto_reposicao "
                     "FROM sap_materials WHERE material_code = :c FOR UPDATE"),
                {"c": values["code"]},
            ).fetchone()
            if current is None and values["description"] is None:
                raise planilha.CellError("Descrição: obrigatória para material novo.")
            minimo = values["estoque_minimo"] if values["estoque_minimo"] is not None else (
                current.estoque_minimo if current else None)
            reposicao = values["ponto_reposicao"] if values["ponto_reposicao"] is not None else (
                current.ponto_reposicao if current else None)
            if minimo is not None and reposicao is not None and reposicao < minimo:
                raise planilha.CellError(
                    "O ponto de reposição não pode ser menor que o estoque mínimo.")
            if current is not None and current.destino != area.destino:
                reclassified.append(values["code"])
            keep = ", ".join(f"{f} = COALESCE(EXCLUDED.{f}, sap_materials.{f})"
                             for f in ("description", "uom", "criticidade", "estoque_minimo",
                                       "ponto_reposicao", "mrp", "status_material",
                                       "valor_unitario", "contrato", "item_contrato"))
            db.execute(
                text(
                    f"""
                    INSERT INTO sap_materials (material_code, description, uom, destino,
                        tipo_material, criticidade, estoque_minimo, ponto_reposicao, mrp,
                        status_material, valor_unitario, contrato, item_contrato)
                    VALUES (:code, :description, :uom, :destino, :tipo, :criticidade,
                        :estoque_minimo, :ponto_reposicao, :mrp, :status_material,
                        :valor_unitario, :contrato, :item_contrato)
                    ON CONFLICT (material_code) DO UPDATE
                    SET {keep}, destino = EXCLUDED.destino,
                        tipo_material = EXCLUDED.tipo_material, pack_weight_kg = NULL,
                        updated_at = NOW()
                    """
                ),
                {**values, "destino": area.destino},
            )
            db.execute(
                text("UPDATE items SET destino = :d, tipo_material = :t, "
                     "uom = COALESCE(:u, uom) WHERE sku = :c"),
                {"d": area.destino, "t": values["tipo"], "u": values["uom"], "c": values["code"]},
            )
            if ajustar_saldo and values["quantidade"] is not None:
                item_id = _ensure_item(db, values, area)
                before, after = set_stock(db, area, item_id, values["quantidade"])
                if before != after:
                    adjustments.append({"material": values["code"], "de": before, "para": after})
        except (planilha.CellError, SaidaError) as exc:
            db.execute(text("ROLLBACK TO SAVEPOINT planilha_linha"))
            errors.append(_error(idx, rec, str(exc)))
            code_cell = planilha.get(row, *_INDEX_COLUMNS["code"])
            if not planilha.blank(code_cell):
                errors[-1]["material"] = str(code_cell)
            continue
        db.execute(text("RELEASE SAVEPOINT planilha_linha"))
        imported += 1
    if adjustments:
        write_audit_log(db, ACTION_SALDO, "WAREHOUSE", area.warehouse_id, username,
                        area.warehouse_id,
                        details={"origem": "planilha do índice", "ajustes": adjustments[:500],
                                 "materiais_ajustados": len(adjustments)})
    return {"total": len(records), "imported": imported, "ignored": ignored,
            "skipped": len(errors), "errors": errors, "reclassificados": reclassified,
            "saldos_ajustados": len(adjustments)}


_ENTREGA_COLUMNS = {
    "code": ("codigo", "material", "codigo do material"),
    "description": ("descricao do material", "descricao", "descricao breve"),
    "quantidade": ("qtd", "quantidade", "qtde"),
    "data": ("data", "data da entrega", "data de saida", "data de entrega"),
    "custo_unitario": ("custo unitario", "vlr unit", "valor unitario"),
    "custo_bruto": ("custo bruto", "vlr brt", "valor bruto"),
    "obs": ("obs", "observacao", "observacoes"),
    "responsavel": ("resp ferramentaria", "responsavel", "resp", "entregue por"),
}


def _register_material(db, area, code: str, description: str | None,
                       unit: Decimal | None) -> bool:
    current = db.execute(
        text("SELECT destino, description, valor_unitario FROM sap_materials "
             "WHERE material_code = :c"),
        {"c": code},
    ).fetchone()
    if current is None:
        item_destino = db.execute(text("SELECT destino FROM items WHERE sku = :c"),
                                  {"c": code}).scalar()
        if item_destino is not None and item_destino != area.destino:
            return False
        return db.execute(
            text(
                """
                INSERT INTO sap_materials (material_code, description, destino, tipo_material,
                    valor_unitario)
                VALUES (:c, :desc, :d, :t, :v)
                ON CONFLICT (material_code) DO NOTHING
                RETURNING material_code
                """
            ),
            {"c": code, "desc": description or SEM_DESCRICAO, "d": area.destino,
             "t": _history_type(db, area.destino), "v": unit},
        ).first() is not None
    fill_unit = current.valor_unitario is None and unit is not None
    fill_description = current.description == SEM_DESCRICAO and description is not None
    if current.destino == area.destino and (fill_unit or fill_description):
        db.execute(
            text(
                """
                UPDATE sap_materials
                SET valor_unitario = COALESCE(valor_unitario, :v),
                    description = CASE WHEN description = :sem THEN :desc ELSE description END,
                    updated_at = NOW()
                WHERE material_code = :c
                """
            ),
            {"c": code, "v": unit, "sem": SEM_DESCRICAO,
             "desc": description or SEM_DESCRICAO},
        )
    return False


def import_entregas(db, area, records: list, *, username: str) -> dict[str, object]:
    imported, duplicated, ignored, errors, unnamed, new_people = 0, 0, 0, [], 0, 0
    new_materials = 0
    for idx, rec in enumerate(records, 1):
        rec = rec if isinstance(rec, dict) else {}
        row = planilha.normalize(rec)
        if all(planilha.blank(v) for v in row.values()):
            ignored += 1
            continue

        def get(field, row=row):
            return planilha.get(row, *_ENTREGA_COLUMNS[field])

        try:
            code = planilha.code(get("code"), "Código", 50)
            quantidade = planilha.integer(get("quantidade"), "Qtd")
            pessoa = _funcionario_from(row)
            data = planilha.day(get("data"), "Data")
            if code is None and pessoa is None and quantidade is None:
                ignored += 1
                continue
            if code is None:
                raise planilha.CellError("Código: obrigatório.")
            if not quantidade:
                raise planilha.CellError("Qtd: informe a quantidade (maior que zero).")
            if pessoa is None:
                raise planilha.CellError("Matrícula: obrigatória.")
            if data is None:
                raise planilha.CellError("Data: obrigatória.")
            unit = planilha.money(get("custo_unitario"), "Custo unitário")
            gross = planilha.money(get("custo_bruto"), "Custo bruto")
            obs = planilha.text(get("obs"), "Obs", 500)
            responsavel = planilha.text(get("responsavel"), "Resp.", 120)
            description = planilha.text(get("description"), "Descrição", 200)
        except planilha.CellError as exc:
            errors.append(_error(idx, rec, str(exc)))
            continue
        new_materials += _register_material(db, area, code, description, unit)
        registered = find_funcionario(db, pessoa["matricula"])
        nome = pessoa["nome"] or (registered or {}).get("nome")
        no_name = not nome
        if no_name:
            nome = NOME_AUSENTE
        try:
            occurrence = int(rec.get("_ocorrencia") or 1)
        except (TypeError, ValueError):
            occurrence = 1
        fingerprint = hashlib.sha256(json.dumps(
            [area.warehouse_id, code, quantidade, pessoa["matricula"], data.isoformat(),
             obs, responsavel, occurrence], ensure_ascii=False).encode()).hexdigest()
        if db.execute(text("SELECT 1 FROM sea_area_saida_linhas WHERE origem_hash = :h"),
                      {"h": fingerprint}).first():
            duplicated += 1
            continue
        material = db.execute(
            text("SELECT COALESCE(m.description, i.item_name) AS description, i.item_id "
                 "FROM (SELECT CAST(:c AS TEXT) AS code) c "
                 "LEFT JOIN sap_materials m ON m.material_code = c.code "
                 "LEFT JOIN items i ON i.sku = c.code"),
            {"c": code},
        ).fetchone()
        coordenacao = pessoa["coordenacao"] or (registered or {}).get("coordenacao")
        centro_custo = pessoa["centro_custo"] or (registered or {}).get("centro_custo")
        saida_id = db.execute(
            text(
                """
                INSERT INTO sea_area_saidas (warehouse_id, matricula, funcionario, coordenacao,
                    centro_custo, obs, responsavel, origem, data_saida)
                VALUES (:w, :m, :f, :c, :cc, :obs, :resp, 'PLANILHA', :d) RETURNING saida_id
                """
            ),
            {"w": area.warehouse_id, "m": pessoa["matricula"], "f": nome, "c": coordenacao,
             "cc": centro_custo, "obs": obs, "resp": responsavel or "Planilha", "d": data},
        ).scalar()
        db.execute(
            text(
                """
                INSERT INTO sea_area_saida_linhas (saida_id, material_code, descricao, item_id,
                    quantidade, custo_unitario, custo_bruto, origem_hash)
                VALUES (:s, :code, :desc, :item, :q, :unit, :gross, :h)
                """
            ),
            {"s": saida_id, "code": code,
             "desc": (description or material.description or code)[:200],
             "item": material.item_id, "q": quantidade, "unit": unit, "gross": gross,
             "h": fingerprint},
        )
        if pessoa["nome"]:
            save_funcionario(db, matricula=pessoa["matricula"], nome=pessoa["nome"],
                             coordenacao=coordenacao, centro_custo=centro_custo,
                             ativo=(registered or {}).get("ativo", True))
            if registered is None:
                new_people += 1
        unnamed += no_name
        imported += 1
    if imported or new_materials:
        write_audit_log(db, ACTION_ENTREGAS_IMPORTADAS, "WAREHOUSE", area.warehouse_id, username,
                        area.warehouse_id,
                        details={"linhas": imported, "repetidas": duplicated,
                                 "funcionarios_novos": new_people, "sem_nome": unnamed,
                                 "materiais_novos": new_materials})
    return {"total": len(records), "imported": imported, "duplicated": duplicated,
            "ignored": ignored, "skipped": len(errors), "errors": errors,
            "funcionarios": new_people, "sem_nome": unnamed, "materiais": new_materials}
