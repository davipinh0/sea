from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy import text

from services import destino
from services.audit_service import write_audit_log
from services.saida_area import (
    SaidaError,
    _deduct,
    _materials,
    _stock_rows,
    _tz,
    find_funcionario,
)

FERRAMENTA = destino.FERRAMENTA
ACTION_EMPRESTIMO = "AREA_EMPRESTIMO"
ACTION_DEVOLUCAO = "AREA_DEVOLUCAO"
LIST_LIMIT = 1000


def _today(db) -> date:
    return db.execute(text("SELECT (NOW() AT TIME ZONE :tz)::date"), {"tz": _tz()}).scalar()


def lend(db, area, *, matricula: str, itens: list[dict], prazo: date, obs: str | None,
         username: str, responsavel: str) -> dict[str, object]:
    label = destino.label(db, area.destino)
    funcionario = find_funcionario(db, matricula)
    if funcionario is None:
        raise SaidaError(
            f"A matrícula {matricula} não está cadastrada. Cadastre o funcionário ou importe a "
            "planilha de funcionários.", status=404, field="matricula")
    if not funcionario["ativo"]:
        raise SaidaError(f"A matrícula {matricula} está inativa.", status=409, field="matricula")
    if prazo < _today(db):
        raise SaidaError("O prazo de devolução não pode ser antes de hoje.", status=400,
                         field="prazo")
    codes = [i["material_code"].strip() for i in itens]
    if len(set(codes)) != len(codes):
        raise SaidaError("A mesma ferramenta aparece mais de uma vez no empréstimo.", status=400)
    materials = _materials(db, codes)
    for code in codes:
        m = materials[code]
        if m.description is None:
            raise SaidaError(f"O material {code} não está no cadastro.", status=404,
                             material_code=code)
        if m.destino != area.destino:
            raise SaidaError(f"O material {code} não é da {label}.", status=409,
                             material_code=code)
        if m.tipo_material != FERRAMENTA:
            raise SaidaError(
                f"{code} não é ferramenta: insumo e consumível saem pelo Registrar Saída.",
                status=409, material_code=code)
        if m.item_id is None:
            raise SaidaError(f"{code} não tem estoque na {label}.", status=409,
                             material_code=code, available=0)

    plan = {}
    for item in sorted(itens, key=lambda i: materials[i["material_code"].strip()].item_id):
        code = item["material_code"].strip()
        rows = _stock_rows(db, area, materials[code].item_id)
        available = sum(r.quantity_on_hand - r.quantity_allocated for r in rows)
        if item["quantity"] > available:
            raise SaidaError(
                f"Saldo insuficiente de {code} ({materials[code].description}) na {label}: "
                f"pedido {item['quantity']}, disponível {available}.",
                status=409, material_code=code, available=int(available))
        plan[code] = rows

    created = []
    for item in itens:
        code = item["material_code"].strip()
        m = materials[code]
        emprestimo_id = db.execute(
            text(
                """
                INSERT INTO sea_emprestimos (warehouse_id, matricula, funcionario, coordenacao,
                    centro_custo, material_code, descricao, item_id, quantidade, prazo, obs,
                    emprestado_por)
                VALUES (:w, :m, :f, :c, :cc, :code, :desc, :item, :q, :prazo, :obs, :resp)
                RETURNING emprestimo_id
                """
            ),
            {"w": area.warehouse_id, "m": funcionario["matricula"], "f": funcionario["nome"],
             "c": funcionario["coordenacao"], "cc": funcionario["centro_custo"], "code": code,
             "desc": m.description[:200], "item": m.item_id, "q": item["quantity"],
             "prazo": prazo, "obs": obs, "resp": responsavel},
        ).scalar()
        for r, part in _deduct(db, plan[code], item["quantity"]):
            db.execute(
                text("INSERT INTO sea_emprestimo_baixas (emprestimo_id, bin_id, lot_number, "
                     "quantidade) VALUES (:e, :bin, :lot, :q)"),
                {"e": emprestimo_id, "bin": r.bin_id, "lot": r.lot_number, "q": part},
            )
        created.append({"emprestimo_id": emprestimo_id, "material_code": code,
                        "descricao": m.description, "uom": m.uom,
                        "quantidade": item["quantity"]})

    summary = {"matricula": funcionario["matricula"], "funcionario": funcionario["nome"],
               "coordenacao": funcionario["coordenacao"],
               "centro_custo": funcionario["centro_custo"], "prazo": prazo.isoformat(),
               "itens": created, "obs": obs}
    write_audit_log(db, ACTION_EMPRESTIMO, "AREA_EMPRESTIMO", created[0]["emprestimo_id"],
                    username, area.warehouse_id, details={**summary, "area": label})
    return summary


def give_back(db, area, emprestimo_id: int, *, obs: str | None, username: str,
              responsavel: str) -> dict[str, object]:
    loan = db.execute(
        text("SELECT * FROM sea_emprestimos WHERE emprestimo_id = :e AND warehouse_id = :w "
             "FOR UPDATE"),
        {"e": emprestimo_id, "w": area.warehouse_id},
    ).fetchone()
    if loan is None:
        raise SaidaError("Empréstimo não encontrado neste local.", status=404)
    if loan.devolvido_em is not None:
        raise SaidaError("Esta ferramenta já foi devolvida.", status=409)
    parts = db.execute(
        text("SELECT bin_id, lot_number, quantidade FROM sea_emprestimo_baixas "
             "WHERE emprestimo_id = :e ORDER BY bin_id"),
        {"e": emprestimo_id},
    ).fetchall()
    for part in parts:
        row = db.execute(
            text("SELECT inventory_id FROM inventory WHERE item_id = :i AND bin_id = :b "
                 "AND lot_number IS NOT DISTINCT FROM :lot ORDER BY inventory_id LIMIT 1 "
                 "FOR UPDATE"),
            {"i": loan.item_id, "b": part.bin_id, "lot": part.lot_number},
        ).scalar()
        if row is not None:
            db.execute(text("UPDATE inventory SET quantity_on_hand = quantity_on_hand + :q, "
                            "updated_at = NOW() WHERE inventory_id = :id"),
                       {"q": part.quantidade, "id": row})
        else:
            db.execute(
                text("INSERT INTO inventory (item_id, bin_id, warehouse_id, quantity_on_hand, "
                     "lot_number) VALUES (:i, :b, :w, :q, :lot)"),
                {"i": loan.item_id, "b": part.bin_id, "w": area.warehouse_id,
                 "q": part.quantidade, "lot": part.lot_number},
            )
    returned = db.execute(
        text("UPDATE sea_emprestimos SET devolvido_em = NOW(), recebido_por = :r, "
             "obs_devolucao = :o WHERE emprestimo_id = :e RETURNING devolvido_em"),
        {"r": responsavel, "o": obs, "e": emprestimo_id},
    ).scalar()
    result = _loan_dict(loan, returned_at=returned, received_by=responsavel, obs_return=obs,
                        today=_today(db))
    write_audit_log(db, ACTION_DEVOLUCAO, "AREA_EMPRESTIMO", emprestimo_id, username,
                    area.warehouse_id, details={**result, "area": destino.label(db, area.destino)})
    return result


def _hours(start, end) -> float:
    return round((end - start).total_seconds() / 3600, 1)


def _loan_dict(r, *, today: date, returned_at=None, received_by=None, obs_return=None):
    returned_at = returned_at if returned_at is not None else r.devolvido_em
    end = returned_at or datetime.now(UTC)
    open_ = returned_at is None
    late_days = (today - r.prazo).days if open_ and today > r.prazo else 0
    return {
        "emprestimo_id": r.emprestimo_id, "matricula": r.matricula,
        "funcionario": r.funcionario, "coordenacao": r.coordenacao,
        "centro_custo": r.centro_custo, "material_code": r.material_code,
        "descricao": r.descricao, "quantidade": r.quantidade,
        "prazo": r.prazo.isoformat(), "obs": r.obs, "emprestado_por": r.emprestado_por,
        "emprestado_em": r.emprestado_em.isoformat(),
        "devolvido_em": returned_at.isoformat() if returned_at else None,
        "recebido_por": received_by if received_by is not None else r.recebido_por,
        "obs_devolucao": obs_return if obs_return is not None else r.obs_devolucao,
        "tempo_uso_horas": _hours(r.emprestado_em, end),
        "aberto": open_, "atrasado": late_days > 0, "dias_atraso": late_days,
    }


def list_loans(db, area, *, only_open: bool = True, q: str | None = None,
               de: date | None = None, ate: date | None = None,
               limit: int = LIST_LIMIT) -> dict[str, object]:
    rows = db.execute(
        text(
            """
            SELECT * FROM sea_emprestimos
            WHERE warehouse_id = :w
              AND (NOT :open OR devolvido_em IS NULL)
              AND (CAST(:q AS TEXT) IS NULL OR material_code ILIKE :q OR descricao ILIKE :q
                   OR matricula ILIKE :q OR funcionario ILIKE :q)
              AND (CAST(:de AS DATE) IS NULL OR (emprestado_em AT TIME ZONE :tz)::date >= :de)
              AND (CAST(:ate AS DATE) IS NULL OR (emprestado_em AT TIME ZONE :tz)::date <= :ate)
            ORDER BY (devolvido_em IS NULL) DESC, prazo, emprestimo_id DESC
            LIMIT :limit
            """
        ),
        {"w": area.warehouse_id, "open": only_open, "q": f"%{q}%" if q else None,
         "de": de, "ate": ate, "tz": _tz(), "limit": limit},
    ).fetchall()
    today = _today(db)
    loans = [_loan_dict(r, today=today) for r in rows]
    return {"emprestimos": loans,
            "abertos": sum(1 for x in loans if x["aberto"]),
            "atrasados": sum(1 for x in loans if x["atrasado"])}
