import base64
import json
from functools import wraps

from constants import AREA_ACCESS_PAGES, OVERRIDE_OT_DELETE
from flask import Blueprint, Response, g, jsonify, request
from middleware.auth_middleware import (
    check_warehouse_access,
    require_admin_or_page_permission,
    require_auth,
    require_justified_change,
    require_role,
    require_step_up,
    sees_areas,
    step_up_denied,
    warehouse_scope_clause,
)
from middleware.db import with_db
from schemas.sea import (
    AreaImportRequest,
    CancelWithdrawalRequest,
    CreateBaseOtRequest,
    CreateCatalogMaterialRequest,
    CreateWithdrawalRequest,
    EndSessionsRequest,
    EvaluateWithdrawalRequest,
    FuncionarioRequest,
    InterpretLabelRequest,
    DevolucaoRequest,
    EmprestimoRequest,
    ExportacaoRequest,
    LoginDecisionRequest,
    MaterialPhotoRequest,
    NovaAreaRequest,
    NovoTipoMaterialRequest,
    NotificacoesVistasRequest,
    PreferenciasRequest,
    RegisterFromBaseRequest,
    RegisterOtRequest,
    RegisterPushTokenRequest,
    RegistrarSaidaRequest,
    TransferStockRequest,
    UpdateCatalogMaterialRequest,
    UpdateOtDataRequest,
    UpdateOtMaterialRequest,
)
from services import (
    areas,
    destino,
    emprestimo,
    estoque_area,
    exportacao,
    login_approval,
    planilha,
    saida_area,
    sap_api,
    sap_base,
    step_up,
    user_photo,
    web_sessions,
    xlsx,
)
from services import notification_service as notifications
from services import sea_service as sea
from services.audit_service import write_audit_log
from services.label_parser import parse_label
from services.ot_source import get_ot_source
from sqlalchemy import bindparam, text
from utils.validation import validate_body

sea_bp = Blueprint("sea", __name__)

STAGING = list(sea.STAGING_TYPES)


FUNCTION_PAGES = {"receive": "receiving", "putaway": "putaway"}


def require_any_page(*page_keys):

    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            allowed = g.current_user.get("allowed_pages")
            if allowed is None or any(k in allowed for k in page_keys):
                return f(*args, **kwargs)
            functions = g.current_user.get("allowed_functions") or []
            if any(FUNCTION_PAGES.get(fn) in page_keys for fn in functions):
                return f(*args, **kwargs)
            return jsonify({"error": "Permission denied", "page_key": page_keys[0]}), 403

        return decorated

    return decorator


def _user_error(message, status, **extra):
    return jsonify({"error": message, "user_facing": True, **extra}), status


def _sea_error(exc):
    return _user_error(str(exc), exc.status, **exc.context)


def _warehouse_arg():
    warehouse_id = request.args.get("warehouse_id", type=int)
    if not warehouse_id:
        return None, _user_error("warehouse_id é obrigatório", 400)
    ok, denied = check_warehouse_access(warehouse_id)
    if not ok:
        return None, denied
    if not sees_areas() and _is_area(warehouse_id):
        return None, _area_denied()
    return warehouse_id, None


def _is_area(warehouse_id) -> bool:
    return bool(g.db.execute(
        text("SELECT destino <> 'ORDEM' FROM warehouses WHERE warehouse_id = :w"),
        {"w": warehouse_id},
    ).scalar())


def _area_denied():
    return _user_error("Você não tem permissão para a Sala de EPI e a Ferramentaria.", 403,
                       page_key=AREA_ACCESS_PAGES[0])


def _iso(value):
    return value.isoformat() if value else None


def _user_warehouse_ids():
    if g.current_user.get("role") == "ADMIN":
        return None
    return list(g.current_user.get("warehouse_ids") or [])


@sea_bp.route("/locais")
@require_auth
@with_db
def locais():
    scope_clause, scope_params = warehouse_scope_clause("warehouse_id")
    rows = g.db.execute(
        text(
            f"""
            SELECT warehouse_id, warehouse_code, warehouse_name, destino FROM warehouses
            WHERE is_active = TRUE {scope_clause} AND (destino = 'ORDEM' OR :areas)
            ORDER BY warehouse_id
            """
        ),
        {**scope_params, "areas": sees_areas()},
    ).fetchall()
    return jsonify({
        "warehouses": [
            {"warehouse_id": r.warehouse_id, "warehouse_code": r.warehouse_code,
             "warehouse_name": r.warehouse_name, "destino": r.destino}
            for r in rows
        ],
    })


@sea_bp.route("/meus-acessos")
@require_auth
@with_db
def meus_acessos():
    uid = g.current_user["user_id"]
    user = g.db.execute(
        text(
            "SELECT role, warehouse_ids, web_login_approval, last_login, created_at "
            "FROM users WHERE user_id = :u"
        ),
        {"u": uid},
    ).fetchone()
    if not user:
        return jsonify({"error": "Usuário não encontrado"}), 404
    if user.role == "ADMIN":
        locations = g.db.execute(text(
            "SELECT warehouse_code, warehouse_name FROM warehouses WHERE is_active = TRUE "
            "ORDER BY warehouse_id"
        )).fetchall()
    else:
        locations = g.db.execute(
            text(
                "SELECT warehouse_code, warehouse_name FROM warehouses WHERE is_active = TRUE "
                "AND warehouse_id = ANY(:ids) AND (destino = 'ORDEM' OR :areas) "
                "ORDER BY warehouse_id"
            ),
            {"ids": list(user.warehouse_ids or []), "areas": sees_areas()},
        ).fetchall()
    devices = g.db.execute(
        text(
            "SELECT token, device_name, secure_lock, signed_in, updated_at FROM sea_push_tokens "
            "WHERE user_id = :u ORDER BY updated_at DESC"
        ),
        {"u": uid},
    ).fetchall()
    return jsonify({
        "all_locations": user.role == "ADMIN",
        "locations": [{"code": r.warehouse_code, "name": r.warehouse_name} for r in locations],
        "login_approval": bool(user.web_login_approval),
        "last_login": _iso(user.last_login),
        "since": _iso(user.created_at),
        "devices": [
            {"device": r.device_name or "Celular", "ending": r.token.rstrip("]")[-6:],
             "secure_lock": bool(r.secure_lock), "signed_in": bool(r.signed_in),
             "updated_at": _iso(r.updated_at)}
            for r in devices
        ],
        "sessions": web_sessions.active_for_user(g.db, uid, g.current_user.get("jti")),
    })


@sea_bp.route("/meus-acessos/sessoes/encerrar", methods=["POST"])
@require_auth
@validate_body(EndSessionsRequest)
@with_db
def encerrar_minhas_sessoes(validated):
    uid = g.current_user["user_id"]
    ended = web_sessions.end_for_user(g.db, uid, validated.ids, g.current_user.get("jti"))
    if not ended:
        return _user_error("Nenhuma das sessões escolhidas está conectada.", 404)
    write_audit_log(
        g.db, "USER_SESSIONS_ENDED", "USER", uid, g.current_user["username"], None,
        {"sessoes": len(ended), "aparelhos": sorted(set(ended))},
    )
    g.db.commit()
    return jsonify({"ended": len(ended)})


_PAINEL_DETAIL_KEYS = ("ot", "po_number", "sku", "quantity", "to_bin_code", "employee_name",
                       "lot_number", "reason", "autenticacao", "requester_email")


def _public_details(details):
    if not isinstance(details, dict):
        return {}
    return {k: details[k] for k in _PAINEL_DETAIL_KEYS if k in details}


@sea_bp.route("/mudancas")
@require_auth
@with_db
def mudancas():
    row = g.db.execute(text(
        "SELECT (SELECT COALESCE(MAX(log_id), 0) FROM audit_log) AS log, "
        "(SELECT COALESCE(MAX(notification_id), 0) FROM sea_notifications) AS notif"
    )).fetchone()
    return jsonify({"cursor": f"{row.log}-{row.notif}"})


@sea_bp.route("/painel/serie")
@require_auth
@with_db
def painel_serie():
    warehouse_id, err = _warehouse_arg()
    if err:
        return err
    days = request.args.get("dias", 7, type=int)
    if days not in (7, 30):
        return _user_error("dias deve ser 7 ou 30", 400)
    rows = g.db.execute(
        text(
            """
            WITH d AS (
                SELECT CAST(generate_series(CAST((NOW() AT TIME ZONE :tz) AS DATE) - (:n - 1),
                                            CAST((NOW() AT TIME ZONE :tz) AS DATE),
                                            INTERVAL '1 day') AS DATE) AS dia
            )
            SELECT d.dia,
              (SELECT COUNT(*) FROM audit_log a WHERE a.warehouse_id = :w
                 AND a.action_type = 'RECEIVE'
                 AND CAST((a.created_at AT TIME ZONE :tz) AS DATE) = d.dia) AS recebimentos,
              (SELECT COUNT(*) FROM audit_log a WHERE a.warehouse_id = :w
                 AND a.action_type = 'PUTAWAY'
                 AND CAST((a.created_at AT TIME ZONE :tz) AS DATE) = d.dia) AS armazenagens,
              (SELECT COUNT(*) FROM withdrawals x WHERE x.warehouse_id = :w
                 AND x.status = 'DELIVERED'
                 AND CAST((x.delivered_at AT TIME ZONE :tz) AS DATE) = d.dia) AS retiradas,
              (SELECT COUNT(*) FROM sea_area_saidas s WHERE s.warehouse_id = :w
                 AND s.origem = 'SEA' AND s.data_saida = d.dia) AS entregas,
              (SELECT COUNT(*) FROM sea_emprestimos e WHERE e.warehouse_id = :w
                 AND CAST((e.emprestado_em AT TIME ZONE :tz) AS DATE) = d.dia) AS emprestimos
            FROM d ORDER BY d.dia
            """
        ),
        {"w": warehouse_id, "n": days, "tz": saida_area._tz()},
    ).fetchall()
    keys = ("recebimentos", "armazenagens", "retiradas", "entregas", "emprestimos")
    series = {k: [int(getattr(r, k)) for r in rows] for k in keys}
    return jsonify({"dias": [r.dia.isoformat() for r in rows], "series": series,
                    "hoje": {k: v[-1] if v else 0 for k, v in series.items()}})


@sea_bp.route("/painel")
@require_auth
@with_db
def painel():
    warehouse_id, err = _warehouse_arg()
    if err:
        return err
    params = {"wid": warehouse_id, "staging": STAGING}

    ots = g.db.execute(
        text(
            """
            SELECT order_type, status, COUNT(*) AS n FROM purchase_orders
            WHERE warehouse_id = :wid AND sea_document IS NOT NULL
            GROUP BY order_type, status
            """
        ),
        params,
    ).fetchall()
    ot_counts = {}
    for r in ots:
        ot_counts.setdefault(r.order_type or "SEM_ORDEM", {})[r.status] = r.n

    stock = g.db.execute(
        text(
            """
            SELECT
              COALESCE(SUM(inv.quantity_on_hand)
                       FILTER (WHERE b.bin_type NOT IN :staging), 0) AS stored_units,
              COALESCE(SUM(inv.quantity_on_hand)
                       FILTER (WHERE b.bin_type IN :staging), 0) AS staging_units,
              COUNT(DISTINCT inv.lot_number) FILTER (WHERE b.bin_type IN :staging
                                                   AND inv.quantity_on_hand > 0) AS staging_ots,
              COUNT(DISTINCT inv.bin_id) FILTER (WHERE b.bin_type NOT IN :staging
                                               AND inv.quantity_on_hand > 0) AS occupied_bins
            FROM inventory inv JOIN bins b ON b.bin_id = inv.bin_id
            WHERE inv.warehouse_id = :wid
            """
        ).bindparams(bindparam("staging", expanding=True)),
        params,
    ).fetchone()
    storage_bins = g.db.execute(
        text(
            "SELECT COUNT(*) FROM bins WHERE warehouse_id = :wid AND is_active = TRUE "
            "AND bin_type NOT IN :staging"
        ).bindparams(bindparam("staging", expanding=True)),
        params,
    ).scalar()

    withdrawals = g.db.execute(
        text(
            """
            SELECT status, COUNT(*) AS n FROM withdrawals
            WHERE warehouse_id = :wid
              AND (status IN ('REQUESTED', 'APPROVED', 'PICKING', 'READY')
                   OR COALESCE(delivered_at, cancelled_at, requested_at) >= CURRENT_DATE)
            GROUP BY status
            """
        ),
        params,
    ).fetchall()
    w_counts = {r.status: r.n for r in withdrawals}

    movements = _recent_movements(warehouse_id)

    open_ots = sum(n for t in ot_counts.values() for s, n in t.items() if s in ("OPEN", "PARTIAL"))
    pending_withdrawals = sum(w_counts.get(s, 0) for s in sea.W_OPEN_STATUSES)
    scope_clause, scope_params = warehouse_scope_clause("warehouse_id")
    pending_everywhere = g.db.execute(
        text(
            "SELECT COUNT(*) FROM withdrawals "
            f"WHERE status IN ('REQUESTED', 'APPROVED', 'PICKING', 'READY') {scope_clause}"
        ),
        scope_params,
    ).scalar()
    return jsonify({
        "pending_withdrawals_all": int(pending_everywhere),
        "ots": ot_counts,
        "open_ots": open_ots,
        "unreceived_ots": sum(t.get("OPEN", 0) for t in ot_counts.values()),
        "pending_withdrawals": pending_withdrawals,
        "withdrawals": w_counts,
        "stored_units": int(stock.stored_units),
        "staging_units": int(stock.staging_units),
        "staging_ots": int(stock.staging_ots),
        "occupied_bins": int(stock.occupied_bins),
        "storage_bins": int(storage_bins),
        **movements,
    })


def _recent_movements(warehouse_id):
    if not _can_see_history():
        return {"recent": None, "recent_cleared_at": None}
    cleared_at = g.db.execute(
        text("SELECT movements_cleared_at FROM users WHERE user_id = :u"),
        {"u": g.current_user["user_id"]},
    ).scalar()
    recent = g.db.execute(
        text(
            """
            SELECT log_id, action_type, entity_type, entity_id, user_id, details, created_at
            FROM audit_log WHERE warehouse_id = :wid
              AND (CAST(:cleared AS TIMESTAMPTZ) IS NULL OR created_at > :cleared)
            ORDER BY log_id DESC LIMIT 12
            """
        ),
        {"wid": warehouse_id, "cleared": cleared_at},
    ).fetchall()
    return {"recent": [_movement(r) for r in recent], "recent_cleared_at": _iso(cleared_at)}


AREA_STOCK_READ_PAGES = AREA_ACCESS_PAGES


def _area_arg():
    warehouse_id, err = _warehouse_arg()
    if err:
        return None, err
    area = estoque_area.area_of(g.db, warehouse_id)
    if area is None:
        return None, _user_error("Local não encontrado", 404)
    if area.destino == destino.ORDEM:
        return None, _user_error(
            "Este local é de materiais de ordem: o estoque dele fica em Estoque > Visão Geral.",
            400)
    return area, None


@sea_bp.route("/area/estoque")
@require_auth
@require_any_page(*AREA_STOCK_READ_PAGES)
@with_db
def estoque_da_area():
    area, err = _area_arg()
    if err:
        return err
    status = request.args.get("status") or None
    if status and status not in destino.STATUS_ORDER:
        return _user_error("status deve ser ZERADO, CRITICO, REPOR ou NORMAL", 400)
    tipo = request.args.get("tipo") or None
    if tipo and tipo not in destino.catalogo(g.db).tipos_da_area.get(area.destino, ()):
        return _user_error(f"Tipo {tipo} não existe na {destino.label(g.db, area.destino)}.", 400)
    q = (request.args.get("q") or "").strip()[:100] or None
    everything = estoque_area.stock_index(g.db, area)
    rows = (estoque_area.stock_index(g.db, area, q=q, tipo=tipo, status=status)
            if (q or tipo or status) else everything)
    return jsonify({"area": estoque_area.area_dict(g.db, area), "materials": rows,
                    "totals": estoque_area.summary(everything)})


@sea_bp.route("/area/painel")
@require_auth
@require_any_page(*AREA_ACCESS_PAGES)
@with_db
def painel_da_area():
    area, err = _area_arg()
    if err:
        return err
    rows = estoque_area.stock_index(g.db, area)
    return jsonify({
        "area": estoque_area.area_dict(g.db, area),
        "totals": estoque_area.summary(rows),
        "awaiting_storage": estoque_area.awaiting_storage(g.db, area),
        "to_replenish": estoque_area.to_replenish(rows),
        "saidas_hoje": _saidas_hoje(area),
        **_recent_movements(area.warehouse_id),
    })


def _saidas_hoje(area):
    row = g.db.execute(
        text(
            """
            SELECT COUNT(DISTINCT s.saida_id) AS entregas,
                   COALESCE(SUM(l.quantidade), 0) AS itens,
                   COALESCE(SUM(l.custo_bruto), 0) AS custo
            FROM sea_area_saidas s JOIN sea_area_saida_linhas l ON l.saida_id = s.saida_id
            WHERE s.warehouse_id = :w AND s.origem = 'SEA'
              AND s.data_saida = (NOW() AT TIME ZONE :tz)::date
            """
        ),
        {"w": area.warehouse_id, "tz": saida_area._tz()},
    ).fetchone()
    return {"entregas": int(row.entregas), "itens": int(row.itens), "custo": float(row.custo)}


SAIDA_PAGE = "area-saida"
SAIDA_STEP_UP = "saida-area"
AREA_HISTORY_PAGES = AREA_ACCESS_PAGES


def _saida_error(exc):
    return jsonify({"error": str(exc), "user_facing": True, **exc.context}), exc.status


def _area_by_id(warehouse_id):
    if not warehouse_id:
        return None, _user_error("Selecione a Sala de EPI ou a Ferramentaria.", 400)
    ok, denied = check_warehouse_access(warehouse_id)
    if not ok:
        return None, denied
    area = estoque_area.area_of(g.db, warehouse_id)
    if area is None or area.destino == destino.ORDEM:
        return None, _user_error("Selecione a Sala de EPI ou a Ferramentaria.", 400)
    if not sees_areas():
        return None, _area_denied()
    return area, None


def _date_arg(name):
    try:
        return planilha.day(request.args.get(name), name), None
    except planilha.CellError as exc:
        return None, _user_error(str(exc), 400)


@sea_bp.route("/funcionarios/<path:matricula>")
@require_auth
@require_any_page(SAIDA_PAGE, "imports")
@with_db
def consultar_funcionario(matricula):
    found = saida_area.find_funcionario(g.db, matricula.strip()[:20])
    if found is None:
        return _user_error(f"A matrícula {matricula} não está cadastrada.", 404)
    warehouse_id = request.args.get("warehouse_id", type=int)
    recentes = []
    if warehouse_id:
        area, err = _area_by_id(warehouse_id)
        if err:
            return err
        recentes = saida_area.recent_for(g.db, area, found["matricula"])
    return jsonify({**found, "ultimas_entregas": recentes})


@sea_bp.route("/funcionarios", methods=["POST"])
@require_auth
@require_any_page(SAIDA_PAGE, "imports")
@validate_body(FuncionarioRequest)
@with_db
def salvar_funcionario(validated):
    saved = saida_area.save_funcionario(g.db, **validated.model_dump(), ativo=True)
    matricula = saved["matricula"]
    entity_id = int(matricula) if matricula.isdigit() and int(matricula) < 2**31 else 0
    write_audit_log(g.db, saida_area.ACTION_FUNCIONARIO, "FUNCIONARIO", entity_id,
                    g.current_user["username"], None, details=saved)
    g.db.commit()
    return jsonify({"message": "Funcionário salvo", **saved}), 201


@sea_bp.route("/funcionarios/importar", methods=["POST"])
@require_auth
@require_any_page("imports")
@validate_body(AreaImportRequest)
@with_db
def importar_funcionarios(validated):
    result = saida_area.import_funcionarios(g.db, validated.records)
    g.db.commit()
    return jsonify(result)


@sea_bp.route("/area/saidas", methods=["POST"])
@require_auth
@require_any_page(SAIDA_PAGE)
@validate_body(RegistrarSaidaRequest)
@with_db
def registrar_saida(validated):
    area, err = _area_by_id(validated.warehouse_id)
    if err:
        return err
    user = g.db.execute(
        text("SELECT COALESCE(NULLIF(full_name, ''), username) FROM users WHERE user_id = :u"),
        {"u": g.current_user["user_id"]},
    ).scalar() or g.current_user["username"]
    try:
        result = saida_area.register_saida(
            g.db, area, matricula=validated.matricula,
            itens=[i.model_dump() for i in validated.itens], obs=validated.obs,
            username=g.current_user["username"], responsavel=user,
        )
    except saida_area.SaidaError as exc:
        g.db.rollback()
        return _saida_error(exc)
    denied = step_up_denied(SAIDA_STEP_UP)
    if denied is not None:
        g.db.rollback()
        return denied
    g.db.commit()
    step_up.revoke(g.db, g.current_user.get("jti"), SAIDA_STEP_UP)
    g.db.commit()
    return jsonify({"message": "Saída registrada", **result}), 201


def _responsible_name():
    return g.db.execute(
        text("SELECT COALESCE(NULLIF(full_name, ''), username) FROM users WHERE user_id = :u"),
        {"u": g.current_user["user_id"]},
    ).scalar() or g.current_user["username"]


@sea_bp.route("/area/emprestimos", methods=["POST"])
@require_auth
@require_any_page(SAIDA_PAGE)
@validate_body(EmprestimoRequest)
@with_db
def emprestar_ferramenta(validated):
    area, err = _area_by_id(validated.warehouse_id)
    if err:
        return err
    try:
        result = emprestimo.lend(
            g.db, area, matricula=validated.matricula,
            itens=[i.model_dump() for i in validated.itens], prazo=validated.prazo,
            obs=validated.obs, username=g.current_user["username"],
            responsavel=_responsible_name(),
        )
    except saida_area.SaidaError as exc:
        g.db.rollback()
        return _saida_error(exc)
    denied = step_up_denied(SAIDA_STEP_UP)
    if denied is not None:
        g.db.rollback()
        return denied
    g.db.commit()
    step_up.revoke(g.db, g.current_user.get("jti"), SAIDA_STEP_UP)
    g.db.commit()
    return jsonify({"message": "Empréstimo registrado", **result}), 201


@sea_bp.route("/area/emprestimos")
@require_auth
@require_any_page(*AREA_ACCESS_PAGES)
@with_db
def listar_emprestimos():
    area, err = _area_arg()
    if err:
        return err
    status = request.args.get("status") or "abertos"
    if status not in ("abertos", "todos"):
        return _user_error("status deve ser abertos ou todos", 400)
    q = (request.args.get("q") or "").strip()[:100] or None
    return jsonify(emprestimo.list_loans(g.db, area, only_open=status == "abertos", q=q))


@sea_bp.route("/area/emprestimos/<int:emprestimo_id>/devolver", methods=["POST"])
@require_auth
@require_any_page(SAIDA_PAGE)
@validate_body(DevolucaoRequest)
@with_db
def devolver_ferramenta(emprestimo_id, validated):
    area, err = _area_by_id(validated.warehouse_id)
    if err:
        return err
    try:
        result = emprestimo.give_back(g.db, area, emprestimo_id, obs=validated.obs,
                                      username=g.current_user["username"],
                                      responsavel=_responsible_name())
    except saida_area.SaidaError as exc:
        g.db.rollback()
        return _saida_error(exc)
    g.db.commit()
    return jsonify({"message": "Devolução registrada", **result})


@sea_bp.route("/area/saidas")
@require_auth
@require_any_page(*AREA_HISTORY_PAGES)
@with_db
def historico_de_saidas():
    area, err = _area_arg()
    if err:
        return err
    de, err = _date_arg("de")
    if err:
        return err
    ate, err = _date_arg("ate")
    if err:
        return err
    q = (request.args.get("q") or "").strip()[:100] or None
    return jsonify({"area": estoque_area.area_dict(g.db, area),
                    **saida_area.list_saidas(g.db, area, de=de, ate=ate, q=q)})


@sea_bp.route("/area/entradas")
@require_auth
@require_any_page(*AREA_HISTORY_PAGES)
@with_db
def historico_de_entradas():
    area, err = _area_arg()
    if err:
        return err
    de, err = _date_arg("de")
    if err:
        return err
    ate, err = _date_arg("ate")
    if err:
        return err
    q = (request.args.get("q") or "").strip()[:100] or None
    return jsonify({"area": estoque_area.area_dict(g.db, area),
                    **saida_area.list_entradas(g.db, area, de=de, ate=ate, q=q)})


@sea_bp.route("/area/importar/indice", methods=["POST"])
@require_auth
@require_any_page("imports")
@validate_body(AreaImportRequest)
@with_db
def importar_indice_da_area(validated):
    area, err = _area_by_id(validated.warehouse_id)
    if err:
        return err
    if validated.ajustar_saldo and g.current_user.get("role") != "ADMIN":
        return _user_error("Só o administrador ajusta o saldo pela planilha.", 403)
    try:
        result = saida_area.import_indice(g.db, area, validated.records,
                                          ajustar_saldo=validated.ajustar_saldo,
                                          username=g.current_user["username"])
    except saida_area.SaidaError as exc:
        g.db.rollback()
        return _saida_error(exc)
    g.db.commit()
    return jsonify(result)


@sea_bp.route("/area/importar/entregas", methods=["POST"])
@require_auth
@require_any_page("imports")
@validate_body(AreaImportRequest)
@with_db
def importar_entregas_da_area(validated):
    area, err = _area_by_id(validated.warehouse_id)
    if err:
        return err
    result = saida_area.import_entregas(g.db, area, validated.records,
                                        username=g.current_user["username"])
    g.db.commit()
    return jsonify(result)


def _movement(r, orders=None):
    return {"log_id": r.log_id, "action_type": r.action_type, "entity_type": r.entity_type,
            "entity_id": r.entity_id, "user": r.user_id,
            "details": _public_details(r.details), "created_at": _iso(r.created_at),
            "orders": (orders or {}).get(r.log_id, [])}


def _can_see_history():
    pages = g.current_user.get("allowed_pages")
    return pages is None or "audit-log" in pages


@sea_bp.route("/painel/movimentacoes/limpar", methods=["POST"])
@require_auth
@require_admin_or_page_permission("audit-log")
@with_db
def limpar_movimentacoes():
    g.db.execute(text("UPDATE users SET movements_cleared_at = NOW() WHERE user_id = :u"),
                 {"u": g.current_user["user_id"]})
    g.db.commit()
    return jsonify({"message": "Lista limpa. O histórico continua completo."})


@sea_bp.route("/painel/movimentacoes/restaurar", methods=["POST"])
@require_auth
@require_admin_or_page_permission("audit-log")
@with_db
def restaurar_movimentacoes():
    g.db.execute(text("UPDATE users SET movements_cleared_at = NULL WHERE user_id = :u"),
                 {"u": g.current_user["user_id"]})
    g.db.commit()
    return jsonify({"message": "Lista completa de novo."})


@sea_bp.route("/historico")
@require_auth
@require_admin_or_page_permission("audit-log")
@with_db
def historico():
    warehouse_id, err = _warehouse_arg()
    if err:
        return err
    before = request.args.get("before", type=int)
    limit = min(max(request.args.get("limit", 30, type=int), 1), 100)
    rows = g.db.execute(
        text(
            """
            SELECT log_id, action_type, entity_type, entity_id, user_id, details, created_at
            FROM audit_log WHERE warehouse_id = :wid
              AND (CAST(:before AS BIGINT) IS NULL OR log_id < :before)
            ORDER BY log_id DESC LIMIT :limit
            """
        ),
        {"wid": warehouse_id, "before": before, "limit": limit},
    ).fetchall()
    orders = sea.log_orders(g.db, rows)
    return jsonify({"movements": [_movement(r, orders) for r in rows],
                    "next_before": rows[-1].log_id if len(rows) == limit else None})


@sea_bp.route("/estoque")
@require_auth
@require_any_page("inventory", *AREA_ACCESS_PAGES)
@with_db
def estoque():
    warehouse_id, err = _warehouse_arg()
    if err:
        return err
    pages = g.current_user.get("allowed_pages")
    if pages is not None and "inventory" not in pages and not _is_area(warehouse_id):
        return jsonify({"error": "Permission denied", "page_key": "inventory"}), 403
    bins = g.db.execute(
        text(
            """
            SELECT bin_id, bin_code, bin_type, aisle, level_num, capacity_units, size_class,
                   is_active, description
            FROM bins WHERE warehouse_id = :wid
            ORDER BY (bin_type IN :staging) DESC, putaway_sequence, bin_code
            """
        ).bindparams(bindparam("staging", expanding=True)),
        {"wid": warehouse_id, "staging": STAGING},
    ).fetchall()
    contents = g.db.execute(
        text(
            f"""
            SELECT inv.bin_id, inv.inventory_id, inv.item_id, i.sku, i.item_name,
                   inv.lot_number, inv.quantity_on_hand, inv.quantity_allocated,
                   {sea.ORDER_OF_STOCK_COLUMNS}
            FROM inventory inv
            JOIN items i ON i.item_id = inv.item_id
            {sea.ORDER_OF_STOCK_JOIN}
            WHERE inv.warehouse_id = :wid AND inv.quantity_on_hand > 0
            ORDER BY i.sku
            """
        ),
        {"wid": warehouse_id},
    ).fetchall()
    by_bin = {}
    for c in contents:
        by_bin.setdefault(c.bin_id, []).append({
            "inventory_id": c.inventory_id, "item_id": c.item_id, "sku": c.sku,
            "item_name": c.item_name, "ot": c.lot_number, "order_type": c.order_type,
            "order_number": c.order_number, "destino": c.destino,
            "quantity_on_hand": c.quantity_on_hand, "quantity_allocated": c.quantity_allocated,
            "available": max(0, c.quantity_on_hand - c.quantity_allocated),
        })
    result = []
    for b in bins:
        items = by_bin.get(b.bin_id, [])
        units = sum(i["quantity_on_hand"] for i in items)
        result.append({
            "bin_id": b.bin_id, "bin_code": b.bin_code, "bin_type": b.bin_type,
            "staging": b.bin_type in sea.STAGING_TYPES,
            "aisle": b.aisle, "level": b.level_num, "description": b.description,
            "capacity_units": b.capacity_units, "size_class": b.size_class,
            "is_active": b.is_active, "units": units,
            "occupancy_pct": (round(100 * units / b.capacity_units) if b.capacity_units else None),
            "contents": items,
        })
    stored = [r for r in result if not r["staging"]]
    return jsonify({
        "bins": result,
        "totals": {
            "stored_units": sum(r["units"] for r in stored),
            "staging_units": sum(r["units"] for r in result if r["staging"]),
            "storage_bins": len(stored),
            "occupied_bins": sum(1 for r in stored if r["units"] > 0),
        },
    })


@sea_bp.route("/materiais")
@require_auth
@require_admin_or_page_permission("items")
@with_db
def list_materiais():
    warehouse_id, err = _warehouse_arg()
    if err:
        return err
    page = max(1, request.args.get("page", 1, type=int))
    per_page = min(max(1, request.args.get("per_page", 50, type=int)), 200)
    where = ["i.destino = (SELECT destino FROM warehouses WHERE warehouse_id = :wid)"]
    params = {"wid": warehouse_id}
    q = (request.args.get("q") or "").strip()
    if q:
        where.append(
            "(i.sku ILIKE :q OR i.item_name ILIKE :q OR p.po_number ILIKE :q "
            "OR p.service_order_number ILIKE :q OR l.service_order_number ILIKE :q)"
        )
        params["q"] = f"%{q}%"
    active = request.args.get("active")
    if active in ("true", "false"):
        where.append("i.is_active = :active")
        params["active"] = active == "true"
    base = f"""
        FROM items i
        LEFT JOIN (purchase_order_lines l
                   JOIN purchase_orders p
                     ON p.po_id = l.po_id AND p.sea_document IS NOT NULL
                    AND (p.warehouse_id = :wid
                         OR EXISTS (SELECT 1 FROM inventory x
                                    WHERE x.lot_number = p.po_number AND x.warehouse_id = :wid
                                      AND x.quantity_on_hand > 0)))
          ON l.item_id = i.item_id
        WHERE {' AND '.join(where)}
    """
    total = g.db.execute(text(f"SELECT COUNT(*) {base}"), params).scalar()
    rows = g.db.execute(
        text(
            f"""
            SELECT i.item_id, i.sku, i.item_name, i.category, i.size_class,
                   i.compat_group, i.weight_lbs, i.default_bin_id, i.is_active,
                   i.uom AS item_uom, i.pack_weight_kg, l.po_line_id, l.quantity_ordered, l.uom AS line_uom,
                   p.po_number, i.destino, i.tipo_material,
                   {destino.order_type_sql()} AS order_type,
                   {destino.order_number_sql(ot_fallback=False)} AS service_order_number
            {base}
            ORDER BY p.po_id DESC NULLS LAST, l.line_number, i.sku
            LIMIT :limit OFFSET :offset
            """
        ),
        {**params, "limit": per_page, "offset": (page - 1) * per_page},
    ).fetchall()
    return jsonify({
        "items": [
            {"row_id": f"{r.item_id}-{r.po_line_id or 0}", "item_id": r.item_id, "sku": r.sku,
             "item_name": r.item_name, "category": r.category,
             "size_class": r.size_class, "compat_group": r.compat_group,
             "weight_lbs": float(r.weight_lbs) if r.weight_lbs is not None else None,
             "default_bin_id": r.default_bin_id, "is_active": r.is_active,
             "uom": r.line_uom or r.item_uom, "item_uom": r.item_uom,
             "pack_weight_kg": r.pack_weight_kg,
             "quantity": r.quantity_ordered,
             "order": (r.service_order_number or r.po_number
                       if r.destino == destino.ORDEM else None),
             "ot": r.po_number, "order_type": r.order_type,
             "destino": r.destino, "tipo_material": r.tipo_material}
            for r in rows
        ],
        "total": total, "page": page, "per_page": per_page,
        "pages": max(1, -(-total // per_page)),
    })


def _visible_notifications():
    scope_clause, scope_params = warehouse_scope_clause("n.warehouse_id")
    pages = g.current_user.get("allowed_pages")
    hidden = [kind for kind, page in notifications.AUDIENCE.items()
              if pages is not None and page not in pages]
    where = f"""
        -- what this user cleared no longer shows for them
        n.notification_id > (SELECT notifications_cleared_id FROM users WHERE user_id = :uid)
        AND NOT (n.kind = ANY(:hidden))
        -- mig 098: an accepted withdrawal is followed only by who accepted it
        AND NOT EXISTS (SELECT 1 FROM withdrawals wd
                        WHERE wd.withdrawal_id = n.withdrawal_id
                          AND wd.picked_by IS NOT NULL AND wd.picked_by <> :me)
        {scope_clause}"""
    params = {"uid": g.current_user["user_id"], "hidden": hidden,
              "me": g.current_user["username"], **scope_params}
    return where, params


MAX_PREF_KEYS = 100


SAP_PAGE = "integracao-sap"
_SAP_READERS = {
    "ordem": sap_api.ordem, "nota": sap_api.nota, "plano": sap_api.plano,
    "confirmacoes": sap_api.confirmacoes, "centro": sap_api.centro_trabalho,
    "equipamento": sap_api.equipamento, "local": sap_api.local_instalacao,
}


def _sap_error(exc):
    return jsonify({"error": str(exc), "user_facing": True}), exc.status


@sea_bp.route("/sap/status")
@require_auth
@require_any_page(SAP_PAGE)
def sap_status():
    return jsonify(sap_api.status())


@sea_bp.route("/sap/<tipo>/<path:codigo>")
@require_auth
@require_any_page(SAP_PAGE)
def sap_consulta(tipo, codigo):
    reader = _SAP_READERS.get(tipo)
    if reader is None:
        return _user_error("Consulta desconhecida.", 404)
    try:
        return jsonify({"tipo": tipo, "dados": reader(codigo)})
    except sap_api.SapApiError as exc:
        return _sap_error(exc)


@sea_bp.route("/sap/ordem/<path:numero>/sincronizar", methods=["POST"])
@require_auth
@require_any_page(SAP_PAGE)
@with_db
def sap_sincronizar_ordem(numero):
    try:
        data = sap_api.ordem(numero)
    except sap_api.SapApiError as exc:
        return _sap_error(exc)
    result = sap_base.sync_order(g.db, data, g.current_user["username"])
    g.db.commit()
    return jsonify(result)


EXPORT_PAGE = "exportacao"
EXPORT_STEP_UP = "exportacao"
ACTION_EXPORT = "DADOS_EXPORTADOS"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@sea_bp.route("/exportacao")
@require_auth
@require_any_page(EXPORT_PAGE)
@with_db
def relatorios_exportacao():
    return jsonify({"relatorios": exportacao.catalog(g.current_user.get("allowed_pages"))})


def _export_location(report, warehouse_id):
    if report.scope == exportacao.GERAL:
        return None, None
    if not warehouse_id:
        return None, _user_error("Escolha o local.", 400, field="warehouse_id")
    if report.scope == exportacao.AREA:
        return _area_by_id(warehouse_id)
    ok, denied = check_warehouse_access(warehouse_id)
    if not ok:
        return None, denied
    location = estoque_area.area_of(g.db, warehouse_id)
    if location is None or location.destino != destino.ORDEM:
        return None, _user_error("Escolha um local de ordens (Recebimento, SP12 ou SP13).", 400,
                                 field="warehouse_id")
    return location, None


@sea_bp.route("/exportacao", methods=["POST"])
@require_auth
@require_any_page(EXPORT_PAGE)
@validate_body(ExportacaoRequest)
@with_db
def exportar(validated):
    report = exportacao.REPORTS.get(validated.relatorio)
    if report is None:
        return _user_error("Relatório desconhecido.", 404)
    if not exportacao.allowed(report, g.current_user.get("allowed_pages")):
        return jsonify({"error": f"Você não tem permissão para exportar {report.label}.",
                        "user_facing": True, "page_key": report.pages[0]}), 403
    location, err = _export_location(report, validated.warehouse_id)
    if err:
        return err
    de, ate = (validated.de, validated.ate) if report.period else (None, None)
    denied = step_up_denied(EXPORT_STEP_UP)
    if denied is not None:
        return denied
    ctx = {"area": location, "warehouse": location, "de": de, "ate": ate}
    try:
        headers, rows = report.run(g.db, ctx)
    except exportacao.ExportError as exc:
        g.db.rollback()
        return _user_error(str(exc), exc.status)
    content = xlsx.build(report.label, headers, rows, title=f"SEA - {report.label}")
    write_audit_log(
        g.db, ACTION_EXPORT, "EXPORTACAO", 0, g.current_user["username"],
        location.warehouse_id if location else None,
        details={"relatorio": report.key, "nome": report.label,
                 "local": location.warehouse_code if location else None,
                 "de": de.isoformat() if de else None, "ate": ate.isoformat() if ate else None,
                 "linhas": len(rows)},
    )
    g.db.commit()
    step_up.revoke(g.db, g.current_user.get("jti"), EXPORT_STEP_UP)
    g.db.commit()
    parts = ["SEA", report.key] + ([location.warehouse_code] if location else [])
    parts += [p.isoformat() for p in (de, ate) if p] or [exportacao.today_text()]
    filename = "-".join(parts).replace(" ", "_") + ".xlsx"
    response = Response(content, mimetype=XLSX_MIME)
    response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.headers["X-SEA-Linhas"] = str(len(rows))
    response.headers["Cache-Control"] = "no-store"
    return response


AREA_STEP_UP = "alteracao"


@sea_bp.route("/areas")
@require_auth
@with_db
def listar_areas():
    return jsonify(areas.listing(g.db))


def _area_error(exc):
    body = {"error": str(exc)}
    if exc.field:
        body["field"] = exc.field
    return jsonify(body), exc.status


@sea_bp.route("/areas", methods=["POST"])
@require_auth
@require_role("ADMIN")
@require_step_up(AREA_STEP_UP)
@validate_body(NovaAreaRequest)
@with_db
def criar_area(validated):
    try:
        result = areas.create_area(g.db, codigo=validated.codigo, nome=validated.nome,
                                   tipos=validated.tipos, endereco=validated.endereco,
                                   username=g.current_user["username"])
    except areas.AreaError as exc:
        g.db.rollback()
        return _area_error(exc)
    g.db.commit()
    return jsonify(result), 201


@sea_bp.route("/areas/tipos", methods=["POST"])
@require_auth
@require_role("ADMIN")
@require_step_up(AREA_STEP_UP)
@validate_body(NovoTipoMaterialRequest)
@with_db
def criar_tipo_material(validated):
    try:
        result = areas.create_tipo(g.db, validated.nome, username=g.current_user["username"])
    except areas.AreaError as exc:
        g.db.rollback()
        return _area_error(exc)
    g.db.commit()
    return jsonify(result), 201


@sea_bp.route("/preferencias")
@require_auth
@with_db
def ler_preferencias():
    prefs = g.db.execute(text("SELECT ui_prefs FROM users WHERE user_id = :u"),
                         {"u": g.current_user["user_id"]}).scalar()
    return jsonify({"prefs": prefs or {}})


@sea_bp.route("/preferencias", methods=["PUT"])
@require_auth
@validate_body(PreferenciasRequest)
@with_db
def salvar_preferencias(validated):
    current = g.db.execute(text("SELECT ui_prefs FROM users WHERE user_id = :u FOR UPDATE"),
                           {"u": g.current_user["user_id"]}).scalar() or {}
    merged = {**current, **validated.prefs}
    merged = {k: v for k, v in merged.items() if v is not None}
    if len(merged) > MAX_PREF_KEYS:
        return _user_error("Preferências demais para um usuário.", 400)
    if len(json.dumps(merged, ensure_ascii=False)) > 64000:
        return _user_error("Preferências grandes demais.", 400)
    g.db.execute(text("UPDATE users SET ui_prefs = CAST(:p AS JSONB) WHERE user_id = :u"),
                 {"p": json.dumps(merged, ensure_ascii=False), "u": g.current_user["user_id"]})
    g.db.commit()
    return jsonify({"prefs": merged})


@sea_bp.route("/notificacoes/limpar", methods=["POST"])
@require_auth
@with_db
def limpar_notificacoes():
    cleared = g.db.execute(
        text(
            """
            UPDATE users
            SET notifications_cleared_id =
                    (SELECT COALESCE(MAX(notification_id), 0) FROM sea_notifications),
                notifications_seen_id = GREATEST(
                    notifications_seen_id,
                    (SELECT COALESCE(MAX(notification_id), 0) FROM sea_notifications))
            WHERE user_id = :uid
            RETURNING notifications_cleared_id
            """
        ),
        {"uid": g.current_user["user_id"]},
    ).scalar()
    g.db.commit()
    return jsonify({"message": "Notificações limpas", "cleared_id": cleared})


@sea_bp.route("/notificacoes/vistas", methods=["POST"])
@require_auth
@validate_body(NotificacoesVistasRequest)
@with_db
def notificacoes_vistas(validated):
    seen = g.db.execute(
        text(
            """
            UPDATE users
            SET notifications_seen_id = GREATEST(
                notifications_seen_id,
                LEAST(COALESCE(CAST(:last AS INT), 2147483647),
                      (SELECT COALESCE(MAX(notification_id), 0) FROM sea_notifications)))
            WHERE user_id = :uid
            RETURNING notifications_seen_id
            """
        ),
        {"last": validated.last_id, "uid": g.current_user["user_id"]},
    ).scalar()
    g.db.commit()
    return jsonify({"seen_id": seen})


@sea_bp.route("/notificacoes")
@require_auth
@with_db
def list_notificacoes():
    where, params = _visible_notifications()
    after = request.args.get("after", type=int)
    limit = min(max(1, request.args.get("limit", 20, type=int)), 50)
    rows = g.db.execute(
        text(
            f"""
            SELECT n.notification_id, n.kind, n.title, n.message, n.ot, n.created_by,
                   n.created_at, n.email_status, n.warehouse_id, w.warehouse_code
            FROM sea_notifications n JOIN warehouses w ON w.warehouse_id = n.warehouse_id
            WHERE (CAST(:after AS INT) IS NULL OR n.notification_id > :after)
              AND {where}
            ORDER BY n.notification_id DESC
            LIMIT :limit
            """
        ),
        {"after": after, "limit": limit, **params},
    ).fetchall()
    seen = g.db.execute(text("SELECT notifications_seen_id FROM users WHERE user_id = :uid"),
                        {"uid": params["uid"]}).scalar() or 0
    unread = g.db.execute(
        text(f"SELECT COUNT(*) FROM sea_notifications n WHERE n.notification_id > :seen AND {where}"),
        {"seen": seen, **params},
    ).scalar()
    return jsonify({
        "notifications": [
            {"notification_id": r.notification_id, "kind": r.kind, "title": r.title,
             "message": r.message, "ot": r.ot, "created_by": r.created_by,
             "created_at": _iso(r.created_at), "email_status": r.email_status,
             "warehouse_id": r.warehouse_id, "warehouse_code": r.warehouse_code}
            for r in rows
        ],
        "seen_id": seen,
        "unread": unread,
        "email_configured": notifications.smtp_config() is not None,
    })


OT_PAGE_KEYS = ("inventory", "purchase-orders", "receiving", "putaway", "retirada")


@sea_bp.route("/ots")
@require_auth
@require_any_page(*OT_PAGE_KEYS)
@with_db
def list_ots():
    warehouse_id, err = _warehouse_arg()
    if err:
        return err
    where = [
        "(p.warehouse_id = :wid OR EXISTS (SELECT 1 FROM inventory x WHERE x.lot_number = "
        "p.po_number AND x.warehouse_id = :wid AND x.quantity_on_hand > 0))",
        "p.sea_document IS NOT NULL",
    ]
    params = {"wid": warehouse_id, "staging": STAGING}
    order_type = request.args.get("order_type")
    if order_type:
        if order_type not in sea.OT_TYPES:
            return _user_error("order_type deve ser PM11 ou PM12", 400)
        where.append("p.order_type = :ot_type")
        params["ot_type"] = order_type
    status = request.args.get("status")
    if status:
        where.append("p.status = :status")
        params["status"] = status
    q = (request.args.get("q") or "").strip()
    if q:
        where.append("p.po_number ILIKE :q")
        params["q"] = f"%{q}%"

    rows = g.db.execute(
        text(
            f"""
            SELECT p.po_id, p.po_number, p.order_type, p.status, p.expected_date,
                   p.created_at, p.received_at,
                   -- Destinos dos materiais (ORDEM, SALA_EPI, FERRAMENTARIA): o indicador da OT.
                   (SELECT array_agg(DISTINCT i.destino ORDER BY i.destino)
                      FROM purchase_order_lines dl JOIN items i ON i.item_id = dl.item_id
                     WHERE dl.po_id = p.po_id) AS destinos,
                   (SELECT COUNT(*) FROM purchase_order_lines l WHERE l.po_id = p.po_id) AS lines,
                   (SELECT COALESCE(SUM(quantity_ordered), 0) FROM purchase_order_lines l
                     WHERE l.po_id = p.po_id) AS qty_ordered,
                   (SELECT COALESCE(SUM(quantity_received), 0) FROM purchase_order_lines l
                     WHERE l.po_id = p.po_id) AS qty_received,
                   (SELECT COALESCE(SUM(inv.quantity_on_hand), 0)
                      FROM inventory inv JOIN bins b ON b.bin_id = inv.bin_id
                     WHERE inv.lot_number = p.po_number
                       AND b.bin_type NOT IN :staging) AS qty_stored,
                   (SELECT COALESCE(SUM(inv.quantity_on_hand), 0)
                      FROM inventory inv JOIN bins b ON b.bin_id = inv.bin_id
                     WHERE inv.lot_number = p.po_number
                       AND b.bin_type IN :staging) AS qty_staging,
                   (SELECT string_agg(DISTINCT sw.warehouse_code || ' · ' || b.bin_code, ', ')
                      FROM inventory inv JOIN bins b ON b.bin_id = inv.bin_id
                      JOIN warehouses sw ON sw.warehouse_id = inv.warehouse_id
                     WHERE inv.lot_number = p.po_number
                       AND inv.quantity_on_hand > 0 AND b.bin_type NOT IN :staging) AS bins,
                   (SELECT COALESCE(SUM(wl.quantity), 0)
                      FROM withdrawals w JOIN withdrawal_lines wl
                        ON wl.withdrawal_id = w.withdrawal_id
                     WHERE w.po_id = p.po_id AND w.status = 'DELIVERED') AS qty_withdrawn
            FROM purchase_orders p
            WHERE {' AND '.join(where)}
            ORDER BY p.po_id DESC
            LIMIT 500
            """
        ).bindparams(bindparam("staging", expanding=True)),
        params,
    ).fetchall()
    return jsonify({
        "ots": [
            {"po_id": r.po_id, "ot": r.po_number, "order_type": r.order_type,
             "destinos": list(r.destinos or []),
             "status": r.status, "expected_date": _iso(r.expected_date),
             "created_at": _iso(r.created_at), "received_at": _iso(r.received_at),
             "lines": r.lines, "qty_ordered": int(r.qty_ordered),
             "qty_received": int(r.qty_received), "qty_stored": int(r.qty_stored),
             "qty_staging": int(r.qty_staging), "qty_withdrawn": int(r.qty_withdrawn),
             "bins": r.bins}
            for r in rows
        ],
    })


@sea_bp.route("/ots/<path:code>")
@require_auth
@require_any_page(*OT_PAGE_KEYS)
@with_db
def get_ot(code):
    scope_clause, scope_params = warehouse_scope_clause("warehouse_id")
    ot = sea.find_ot(g.db, code.strip(), scope_clause, scope_params)
    if ot is None:
        return _user_error(f"OT {code} não encontrada", 404)
    lines = g.db.execute(
        text(
            """
            SELECT l.line_number, l.item_id, i.sku, i.item_name, l.quantity_ordered,
                   l.quantity_received, l.status
            FROM purchase_order_lines l JOIN items i ON i.item_id = l.item_id
            WHERE l.po_id = :po ORDER BY l.line_number
            """
        ),
        {"po": ot.po_id},
    ).fetchall()
    receipts = g.db.execute(
        text(
            """
            SELECT r.receipt_id, i.sku, r.quantity_received, b.bin_code, r.received_by,
                   r.received_at
            FROM item_receipts r
            JOIN items i ON i.item_id = r.item_id
            JOIN bins b ON b.bin_id = r.bin_id
            WHERE r.po_id = :po ORDER BY r.receipt_id
            """
        ),
        {"po": ot.po_id},
    ).fetchall()
    return jsonify({
        "ot": {
            "po_id": ot.po_id, "ot": ot.po_number, "order_type": ot.order_type,
            "status": ot.status, "warehouse_id": ot.warehouse_id,
            "origin": ot.vendor_name, "expected_date": _iso(ot.expected_date),
            "created_at": _iso(ot.created_at), "received_at": _iso(ot.received_at),
            "created_by": ot.created_by,
            "barcode": ot.po_barcode,
            "origin_company": ot.vendor_name,
            "label_date": _iso(ot.label_date),
            "reservation_number": ot.reservation_number,
            "needed_date": _iso(ot.expected_date),
            "department": ot.department,
            "pickup_location": ot.pickup_location,
            "unload_location": ot.unload_location,
            "requester_name": ot.requester_name,
            "receiver_name": ot.receiver_name,
            "service_order_type": ot.order_type,
            "service_order_number": ot.service_order_number,
            "data_source": ot.data_source,
            "review_notes": ot.review_notes.split("\n") if ot.review_notes else [],
        },
        "lines": [
            {"line_number": r.line_number, "item_id": r.item_id, "sku": r.sku,
             "item_name": r.item_name, "quantity_ordered": r.quantity_ordered,
             "quantity_received": r.quantity_received, "status": r.status}
            for r in lines
        ],
        "materials": sea.ot_materials(g.db, ot),
        "movements": sea.ot_movements(g.db, ot),
        "receipts": [
            {"receipt_id": r.receipt_id, "sku": r.sku, "quantity": r.quantity_received,
             "bin_code": r.bin_code, "received_by": r.received_by,
             "received_at": _iso(r.received_at)}
            for r in receipts
        ],
        "stock": sea.ot_stock(g.db, ot),
        "withdrawals": _withdrawals(po_id=ot.po_id),
    })


@sea_bp.route("/ordens")
@require_auth
@require_any_page(*OT_PAGE_KEYS)
@with_db
def list_ordens():
    warehouse_id, err = _warehouse_arg()
    if err:
        return err
    order_type = request.args.get("order_type") or None
    if order_type and order_type not in sea.OT_TYPES:
        return _user_error("order_type deve ser PM11 ou PM12", 400)
    return jsonify({"orders": sea.order_rows(
        g.db, warehouse_id, order_type=order_type,
        status=request.args.get("status") or None, q=request.args.get("q"),
    )})


@sea_bp.route("/ordens/<path:number>")
@require_auth
@require_any_page(*OT_PAGE_KEYS, "terminal-retirada")
@with_db
def get_ordem(number):
    number = number.strip()
    found = sea.order_stock(g.db, number) if number else None
    if found is None:
        return _user_error(f"Ordem {number} não encontrada.", 404)
    return jsonify(found)


RECEIVING_PAGE_KEYS = ("receiving", "purchase-orders")
WITHDRAWAL_PAGES = ("retirada", "retirada-avaliar", "retirada-fazer")
TERMINAL_PAGE = "terminal-retirada"


def _is_terminal_account():
    pages = g.current_user.get("allowed_pages")
    return (g.current_user.get("role") != "ADMIN" and pages is not None
            and TERMINAL_PAGE in pages)


@sea_bp.route("/recebimentos/areas")
@require_auth
@require_any_page(*RECEIVING_PAGE_KEYS)
@with_db
def areas_de_recebimento():
    warehouse_id, err = _warehouse_arg()
    if err:
        return err
    rows = g.db.execute(
        text(
            """
            SELECT bin_id, bin_code, description FROM bins
            WHERE warehouse_id = :wid AND is_active = TRUE AND bin_type IN :staging
            ORDER BY bin_code
            """
        ).bindparams(bindparam("staging", expanding=True)),
        {"wid": warehouse_id, "staging": STAGING},
    ).fetchall()
    return jsonify({
        "bins": [{"bin_id": r.bin_id, "bin_code": r.bin_code, "description": r.description}
                 for r in rows],
    })


@sea_bp.route("/recebimentos/consulta")
@require_auth
@require_any_page(*RECEIVING_PAGE_KEYS)
@with_db
def consultar_recebimento():
    code = (request.args.get("codigo") or "").strip()
    if not code or len(code) > 100:
        return _user_error("Informe o código da OT.", 400)
    scope_clause, scope_params = warehouse_scope_clause("warehouse_id")
    ot = sea.find_ot(g.db, code, scope_clause, scope_params)
    if ot is not None:
        return jsonify({"found": True, "ot": ot.po_number, "po_id": ot.po_id,
                        "status": ot.status, "integration": None})
    source = get_ot_source()
    data = source.lookup(g.db, code)
    return jsonify({
        "found": False, "ot": code,
        "integration": {"source": source.name, "data": data.to_dict() if data else None},
    })


@sea_bp.route("/etiquetas/interpretar", methods=["POST"])
@require_auth
@require_any_page(*RECEIVING_PAGE_KEYS)
@validate_body(InterpretLabelRequest)
@with_db
def interpretar_etiqueta(validated):
    parsed = parse_label(validated.text).to_dict()
    existing = None
    code = parsed["header"]["ot_code"]
    if code:
        scope_clause, scope_params = warehouse_scope_clause("warehouse_id")
        ot = sea.find_ot(g.db, code, scope_clause, scope_params)
        if ot is not None:
            material = parsed["materials"][0]
            existing = {
                "ot": ot.po_number, "po_id": ot.po_id, "status": ot.status,
                "material": (
                    sea.material_conflict(g.db, ot.po_id, material["material_code"],
                                          material["lot_number"])
                    if material["material_code"] else None
                ),
            }
    return jsonify({**parsed, "existing": existing})


@sea_bp.route("/recebimentos", methods=["POST"])
@require_auth
@require_step_up("recebimento")
@require_any_page(*RECEIVING_PAGE_KEYS)
@validate_body(RegisterOtRequest)
@with_db
def registrar_recebimento(validated):
    ok, denied = check_warehouse_access(validated.warehouse_id)
    if not ok:
        return denied
    try:
        result = sea.register_ot_materials(
            g.db,
            warehouse_id=validated.warehouse_id,
            header=validated.header.model_dump(),
            materials=[m.model_dump() for m in validated.materials],
            username=g.current_user["username"],
            source=validated.source,
            unrecognized=validated.unrecognized,
            allow_new=g.current_user.get("role") == "ADMIN",
        )
    except sea.SeaError as exc:
        g.db.rollback()
        return _sea_error(exc)
    g.db.commit()
    message = "OT cadastrada" if result["created"] else "Material adicionado à OT"
    return jsonify({"message": message, **result}), 201


@sea_bp.route("/recebimentos/base", methods=["POST"])
@require_auth
@require_step_up("recebimento")
@require_any_page(*RECEIVING_PAGE_KEYS)
@validate_body(RegisterFromBaseRequest)
@with_db
def registrar_recebimento_da_base(validated):
    ok, denied = check_warehouse_access(validated.warehouse_id)
    if not ok:
        return denied
    data = get_ot_source().lookup(g.db, validated.ot_code)
    if data is None:
        return _user_error(f"A OT {validated.ot_code} não está na base do SAP.", 404)
    if sea.find_ot(g.db, data.ot_code) is not None:
        return _user_error(f"A entrega da OT {data.ot_code} já foi registrada.", 409)
    payload = data.to_dict()
    try:
        result = sea.register_ot_materials(
            g.db,
            warehouse_id=validated.warehouse_id,
            header=payload["header"],
            materials=payload["materials"],
            username=g.current_user["username"],
            source="INTEGRACAO",
        )
    except sea.SeaError as exc:
        g.db.rollback()
        return _sea_error(exc)
    g.db.commit()
    return jsonify({"message": "Entrega da OT registrada", **result}), 201


@sea_bp.route("/sap/base")
@require_auth
@require_any_page(*RECEIVING_PAGE_KEYS, "imports")
@with_db
def base_sap():
    q = (request.args.get("q") or "").strip()[:100]
    return jsonify({
        "summary": sap_base.summary(g.db),
        "reservations": sap_base.list_reservations(g.db, q),
    })


CATALOG_PAGE = "material-catalog"
CATALOG_READ_KEYS = (CATALOG_PAGE, *RECEIVING_PAGE_KEYS)


def _catalog_change(fn, *args, message, status=200):
    try:
        result = fn(g.db, *args)
    except sap_base.CatalogError as exc:
        g.db.rollback()
        return _user_error(str(exc), exc.status)
    g.db.commit()
    return jsonify({"message": message, **(result or {})}), status


@sea_bp.route("/catalogo")
@require_auth
@require_any_page(*CATALOG_READ_KEYS)
@with_db
def listar_catalogo():
    page = max(1, request.args.get("page", 1, type=int))
    per_page = min(max(1, request.args.get("per_page", 50, type=int)), 200)
    q = (request.args.get("q") or "").strip()[:100]
    wanted = request.args.get("destino") or None
    if wanted and wanted not in destino.catalogo(g.db).areas:
        return _user_error("destino deve ser ORDEM ou o código de uma área cadastrada", 400)
    return jsonify(sap_base.list_materials(g.db, q, page, per_page, wanted))


@sea_bp.route("/catalogo/<path:code>")
@require_auth
@require_any_page(*CATALOG_READ_KEYS)
@with_db
def consultar_catalogo(code):
    found = sap_base.find_material(g.db, code.strip())
    if found is None:
        return _user_error(f"Material {code} não encontrado no cadastro.", 404)
    return jsonify(found)


@sea_bp.route("/catalogo", methods=["POST"])
@require_auth
@require_role("ADMIN")
@validate_body(CreateCatalogMaterialRequest)
@with_db
def criar_material_catalogo(validated):
    resp = _catalog_change(sap_base.create_material, validated.model_dump(),
                           message="Material cadastrado", status=201)
    return resp


@sea_bp.route("/catalogo/<path:code>", methods=["PUT"])
@require_auth
@require_admin_or_page_permission(CATALOG_PAGE)
@require_justified_change
@validate_body(UpdateCatalogMaterialRequest)
@with_db
def alterar_material_catalogo(code, validated):
    return _catalog_change(sap_base.update_material, code.strip(),
                           validated.model_dump(exclude_unset=True),
                           message="Material atualizado")


@sea_bp.route("/catalogo/<path:code>", methods=["DELETE"])
@require_auth
@require_admin_or_page_permission(CATALOG_PAGE)
@require_justified_change
@with_db
def excluir_material_catalogo(code):
    return _catalog_change(sap_base.delete_material, code.strip(), message="Material excluído")


PHOTO_READ_KEYS = (*CATALOG_READ_KEYS, *AREA_ACCESS_PAGES, "inventory", "items")


def _photo_code(code):
    code = (code or "").strip()
    if not code or len(code) > 50:
        return None, _user_error("Código de material inválido.", 400)
    return code, None


def _photo_audit(code, details):
    entity = int(code) if code.isdigit() and int(code) <= 2_147_483_647 else 0
    write_audit_log(g.db, "MATERIAL_PHOTO", "MATERIAL", entity, g.current_user["username"], None,
                    {"material": code, **details})


@sea_bp.route("/catalogo/<path:code>/foto", methods=["PUT"])
@require_auth
@require_admin_or_page_permission(CATALOG_PAGE)
@validate_body(MaterialPhotoRequest)
@with_db
def colocar_foto_material(code, validated):
    code, err = _photo_code(code)
    if err:
        return err
    try:
        data, mime = user_photo.decode_photo(validated.image)
    except user_photo.PhotoError as exc:
        return _user_error(str(exc), 400)
    updated = g.db.execute(
        text(
            """
            INSERT INTO sea_material_photos (material_code, photo, photo_mime, updated_by)
            VALUES (:c, :photo, :mime, :who)
            ON CONFLICT (material_code) DO UPDATE
            SET photo = EXCLUDED.photo, photo_mime = EXCLUDED.photo_mime,
                updated_by = EXCLUDED.updated_by, updated_at = NOW()
            RETURNING updated_at
            """
        ),
        {"c": code, "photo": data, "mime": mime, "who": g.current_user["username"]},
    ).scalar()
    _photo_audit(code, {"acao": "foto colocada", "bytes": len(data)})
    g.db.commit()
    return jsonify({"message": "Foto salva", "photo_version": user_photo.photo_version(updated)})


@sea_bp.route("/catalogo/<path:code>/foto", methods=["DELETE"])
@require_auth
@require_admin_or_page_permission(CATALOG_PAGE)
@with_db
def remover_foto_material(code):
    code, err = _photo_code(code)
    if err:
        return err
    removed = g.db.execute(
        text("DELETE FROM sea_material_photos WHERE material_code = :c RETURNING material_code"),
        {"c": code},
    ).first()
    if removed is None:
        return _user_error("Este material não tem foto.", 404)
    _photo_audit(code, {"acao": "foto removida"})
    g.db.commit()
    return jsonify({"message": "Foto removida", "photo_version": None})


@sea_bp.route("/catalogo/<path:code>/foto", methods=["GET"])
@require_auth
@require_any_page(*PHOTO_READ_KEYS)
@with_db
def foto_material(code):
    code, err = _photo_code(code)
    if err:
        return err
    row = g.db.execute(
        text("SELECT photo, photo_mime FROM sea_material_photos WHERE material_code = :c"),
        {"c": code},
    ).fetchone()
    if row is None:
        return jsonify({"error": "Sem foto"}), 404
    response = Response(bytes(row.photo), mimetype=row.photo_mime)
    response.headers["Cache-Control"] = "private, max-age=86400"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@sea_bp.route("/sap/ots", methods=["POST"])
@require_auth
@require_role("ADMIN")
@validate_body(CreateBaseOtRequest)
@with_db
def criar_ot_na_base(validated):
    return _catalog_change(sap_base.create_reservation, validated.model_dump(mode="json"),
                           message="OT criada na base do SAP", status=201)


@sea_bp.route("/push/registrar", methods=["POST"])
@require_auth
@validate_body(RegisterPushTokenRequest)
@with_db
def registrar_push(validated):
    g.db.execute(
        text(
            """
            INSERT INTO sea_push_tokens (token, user_id, secure_lock, signed_in, device_name)
            VALUES (:t, :u, :lock, TRUE, :name)
            ON CONFLICT (token) DO UPDATE SET user_id = EXCLUDED.user_id,
                secure_lock = EXCLUDED.secure_lock, signed_in = TRUE,
                device_name = COALESCE(EXCLUDED.device_name, sea_push_tokens.device_name),
                updated_at = NOW()
            """
        ),
        {"t": validated.token, "u": g.current_user["user_id"], "lock": validated.secure_lock,
         "name": validated.device_name},
    )
    g.db.commit()
    return jsonify({"message": "Aparelho registrado"})


@sea_bp.route("/push/remover", methods=["POST"])
@require_auth
@validate_body(RegisterPushTokenRequest)
@with_db
def remover_push(validated):
    g.db.execute(
        text("UPDATE sea_push_tokens SET signed_in = FALSE, updated_at = NOW() "
             "WHERE token = :t AND user_id = :u"),
        {"t": validated.token, "u": g.current_user["user_id"]},
    )
    g.db.commit()
    return jsonify({"message": "Aparelho sem avisos até o próximo login"})


@sea_bp.route("/login/pendentes", methods=["GET"])
@require_auth
@with_db
def logins_pendentes():
    pending = login_approval.pending_for_user(g.db, g.current_user["user_id"])
    for item in pending:
        item["client"] = login_approval.describe_client(item.pop("user_agent"))
        if item.get("purpose"):
            item.pop("client_ip", None)
    return jsonify({"pending": pending})


@sea_bp.route("/login/<challenge_id>/decidir", methods=["POST"])
@require_auth
@validate_body(LoginDecisionRequest)
@with_db
def decidir_login(challenge_id, validated):
    user_id = g.current_user["user_id"]
    if validated.device_token not in login_approval.trusted_tokens(g.db, user_id):
        return jsonify({"error": "Este celular não está cadastrado para confirmar logins. "
                                 "Ative o bloqueio do app (digital ou PIN) e tente de novo.",
                        "user_facing": True}), 403
    status = login_approval.decide(g.db, challenge_id, user_id, validated.approve)
    if status is None:
        return jsonify({"error": "Tentativa de login não encontrada.", "user_facing": True}), 404
    if status == login_approval.EXPIRED:
        return jsonify({"error": "O tempo para confirmar acabou.", "user_facing": True}), 410
    purpose = step_up.on_decision(g.db, challenge_id)
    if purpose:
        action = "PROCESS_APPROVED" if validated.approve else "PROCESS_DENIED"
        details = {"tentativa": challenge_id, "processo": step_up.label(purpose)}
    else:
        action = "LOGIN_APPROVED" if validated.approve else "LOGIN_DENIED"
        details = {"tentativa": challenge_id}
    write_audit_log(g.db, action, "USER", user_id, user_id, None, details)
    g.db.commit()
    return jsonify({"status": status})


def _step_up_purpose(purpose):
    if purpose not in step_up.PURPOSES:
        return _user_error("Processo desconhecido", 404)
    return None


@sea_bp.route("/confirmacao/<purpose>", methods=["GET"])
@require_auth
@with_db
def confirmacao_estado(purpose):
    bad = _step_up_purpose(purpose)
    if bad:
        return bad
    if getattr(g, "auth_source", None) != "cookie":
        return jsonify({"required": False, "granted": True, "seconds_left": None})
    left = step_up.seconds_left(g.db, g.current_user.get("jti"), purpose)
    return jsonify({
        "required": True, "granted": left > 0, "seconds_left": left,
        "has_phone": bool(login_approval.trusted_tokens(g.db, g.current_user["user_id"])),
    })


@sea_bp.route("/confirmacao/<purpose>", methods=["POST"])
@require_auth
@with_db
def confirmacao_pedir(purpose):
    bad = _step_up_purpose(purpose)
    if bad:
        return bad
    if getattr(g, "auth_source", None) != "cookie":
        return _user_error("A confirmação pelo celular é só para o painel web.", 400)
    user_id = g.current_user["user_id"]
    user_agent = request.headers.get("User-Agent", "")
    challenge_id = step_up.start(g.db, user_id, g.current_user.get("jti"), purpose,
                                 request.remote_addr or "", user_agent)
    if challenge_id is None:
        return _user_error(
            f"Para usar {step_up.label(purpose)} no painel, cadastre o app SEA no seu celular "
            "(entre no app e ative o bloqueio com digital ou PIN).", 409)
    write_audit_log(g.db, "PROCESS_APPROVAL_REQUESTED", "USER", user_id, user_id, None,
                    {"processo": step_up.label(purpose), "ip": request.remote_addr})
    g.db.commit()
    client = login_approval.describe_client(user_agent)
    notifications.send_login_approval_push(
        g.db, user_id, challenge_id, client,
        title=f"Liberar {step_up.label(purpose)} no painel",
        body=f"{client} quer usar {step_up.label(purpose)} no painel web. Toque para confirmar.",
    )
    return jsonify({"challenge_id": challenge_id,
                    "expires_in": login_approval.APPROVAL_TTL_SECONDS}), 202


@sea_bp.route("/confirmacao/<purpose>/<challenge_id>", methods=["GET"])
@require_auth
@with_db
def confirmacao_acompanhar(purpose, challenge_id):
    bad = _step_up_purpose(purpose)
    if bad:
        return bad
    state = step_up.status(g.db, challenge_id, g.current_user["user_id"], g.current_user.get("jti"))
    if state is None:
        return _user_error("Pedido de confirmação não encontrado.", 404)
    status, left = state
    if status == login_approval.PENDING:
        return jsonify({"status": status, "expires_in": left}), 202
    if status == login_approval.DENIED:
        return _user_error("A liberação foi negada no celular.", 403)
    if status == login_approval.APPROVED:
        left = step_up.seconds_left(g.db, g.current_user.get("jti"), purpose)
        return jsonify({"status": status, "granted": True, "seconds_left": left})
    return _user_error("O tempo para confirmar acabou. Peça de novo.", 410)


@sea_bp.route("/sap/importar/<kind>", methods=["POST"])
@require_auth
@require_admin_or_page_permission("imports")
@with_db
def importar_base_sap(kind):
    if kind not in sap_base.IMPORT_KINDS:
        return _user_error("Tipo de importação desconhecido.", 400)
    data = request.get_json(silent=True)
    records = data.get("records") if isinstance(data, dict) else None
    if not isinstance(records, list) or not records:
        return _user_error("O arquivo não tem nenhuma linha para importar.", 400)
    if len(records) > sap_base.MAX_IMPORT_ROWS:
        return _user_error(
            f"Importação limitada a {sap_base.MAX_IMPORT_ROWS} linhas por arquivo.", 400
        )
    result = sap_base.import_rows(g.db, kind, records)
    write_audit_log(
        g.db, "SAP_BASE_IMPORTED", "SAP_BASE", 0, g.current_user["username"], None,
        details={"kind": kind, "imported": result["imported"], "skipped": result["skipped"]},
    )
    g.db.commit()
    return jsonify({"message": "Importação concluída", **result})


@sea_bp.route("/ots/<int:po_id>", methods=["DELETE"])
@require_auth
@require_admin_or_page_permission(OVERRIDE_OT_DELETE)
@require_justified_change
@with_db
def excluir_ot(po_id):
    try:
        result = sea.delete_ot(g.db, po_id, g.current_user["username"])
    except sea.SeaError as exc:
        g.db.rollback()
        return _sea_error(exc)
    g.db.commit()
    return jsonify({"message": "Ordem excluída", **result})


@sea_bp.route("/materiais/<int:item_id>", methods=["DELETE"])
@require_auth
@require_role("ADMIN")
@require_justified_change
@with_db
def excluir_material(item_id):
    try:
        result = sea.delete_material(g.db, item_id, g.current_user["username"])
    except sea.SeaError as exc:
        g.db.rollback()
        return _sea_error(exc)
    g.db.commit()
    return jsonify({"message": "Material excluído", **result})


def _ot_change(fn, *args, message):
    scope = warehouse_scope_clause("warehouse_id")
    try:
        result = fn(g.db, *args, g.current_user["username"], scope=scope)
    except sea.SeaError as exc:
        g.db.rollback()
        return _sea_error(exc)
    g.db.commit()
    return jsonify({"message": message, "changes": result})


@sea_bp.route("/ots/<int:po_id>/dados", methods=["PUT"])
@require_auth
@require_any_page(*RECEIVING_PAGE_KEYS)
@require_justified_change
@validate_body(UpdateOtDataRequest)
@with_db
def corrigir_ot(po_id, validated):
    return _ot_change(sea.update_ot_data, po_id, validated.model_dump(exclude_unset=True),
                      message="Dados da OT atualizados")


@sea_bp.route("/ots/<int:po_id>/materiais/<int:po_line_id>", methods=["PUT"])
@require_auth
@require_any_page(*RECEIVING_PAGE_KEYS)
@require_justified_change
@validate_body(UpdateOtMaterialRequest)
@with_db
def corrigir_material(po_id, po_line_id, validated):
    return _ot_change(sea.update_ot_material, po_id, po_line_id,
                      validated.model_dump(exclude_unset=True),
                      message="Material atualizado")


@sea_bp.route("/ots/<int:po_id>/materiais/<int:po_line_id>", methods=["DELETE"])
@require_auth
@require_any_page(*RECEIVING_PAGE_KEYS)
@require_justified_change
@with_db
def remover_material(po_id, po_line_id):
    return _ot_change(sea.remove_ot_material, po_id, po_line_id,
                      message="Material removido da OT")


@sea_bp.route("/armazenagem/sugestao/<int:inventory_id>")
@require_auth
@require_any_page("putaway", "receiving")
@with_db
def sugestao(inventory_id):
    wh = g.db.execute(
        text("SELECT warehouse_id FROM inventory WHERE inventory_id = :id"), {"id": inventory_id}
    ).scalar()
    if wh is None:
        return _user_error("Registro de estoque não encontrado", 404)
    ok, denied = check_warehouse_access(wh)
    if not ok:
        return denied
    try:
        return jsonify(sea.suggest_storage(g.db, inventory_id=inventory_id,
                                           warehouse_ids=_user_warehouse_ids()))
    except sea.SeaError as exc:
        return _sea_error(exc)


TRANSFER_PAGE_KEYS = ("items", "inventory", "putaway")


@sea_bp.route("/materiais/<int:item_id>/estoque")
@require_auth
@require_any_page(*TRANSFER_PAGE_KEYS)
@with_db
def estoque_do_material(item_id):
    return jsonify({"stock": sea.item_stock(g.db, item_id, _user_warehouse_ids())})


@sea_bp.route("/transferencias", methods=["POST"])
@require_auth
@require_any_page(*TRANSFER_PAGE_KEYS)
@validate_body(TransferStockRequest)
@with_db
def transferir_estoque(validated):
    try:
        result = sea.transfer_stock(
            g.db, inventory_id=validated.inventory_id, to_bin_id=validated.to_bin_id,
            quantity=validated.quantity, reason=validated.reason,
            username=g.current_user["username"], warehouse_ids=_user_warehouse_ids(),
        )
    except sea.SeaError as exc:
        g.db.rollback()
        return _sea_error(exc)
    g.db.commit()
    return jsonify({"message": "Transferência concluída", **result})


@sea_bp.route("/armazenagem/pendentes")
@require_auth
@require_any_page("putaway", "receiving")
@with_db
def pendentes_de_armazenagem():
    return jsonify({"pending_items": sea.pending_storage(g.db, _user_warehouse_ids())})


@sea_bp.route("/armazenagem/destinos")
@require_auth
@require_any_page("putaway", "receiving", *TRANSFER_PAGE_KEYS)
@with_db
def destinos():
    scope_clause, scope_params = warehouse_scope_clause("b.warehouse_id")
    wanted = request.args.get("destino") or None
    if wanted and wanted not in destino.catalogo(g.db).areas:
        return _user_error("destino deve ser ORDEM ou o código de uma área cadastrada", 400)
    rows = g.db.execute(
        text(
            f"""
            SELECT b.bin_id, b.bin_code, b.bin_barcode, b.description, b.size_class,
                   b.capacity_units, w.warehouse_id, w.warehouse_code, w.warehouse_name,
                   w.destino
            FROM bins b JOIN warehouses w ON w.warehouse_id = b.warehouse_id
            WHERE b.is_active = TRUE AND w.is_active = TRUE
              AND b.bin_type NOT IN :staging {scope_clause}
              AND (CAST(:destino AS VARCHAR) IS NULL OR w.destino = :destino)
            ORDER BY w.warehouse_id, b.putaway_sequence, b.bin_code
            """
        ).bindparams(bindparam("staging", expanding=True)),
        {"staging": STAGING, "destino": wanted, **scope_params},
    ).fetchall()
    return jsonify({
        "bins": [
            {"bin_id": r.bin_id, "bin_code": r.bin_code, "bin_barcode": r.bin_barcode,
             "description": r.description,
             "size_class": r.size_class, "capacity_units": r.capacity_units,
             "warehouse_id": r.warehouse_id, "warehouse_code": r.warehouse_code,
             "warehouse_name": r.warehouse_name, "destino": r.destino}
            for r in rows
        ],
    })


@sea_bp.route("/armazenagem/sugestao")
@require_auth
@require_any_page("putaway", "receiving")
@with_db
def sugestao_por_material():
    item_id = request.args.get("item_id", type=int)
    bin_id = request.args.get("bin_id", type=int)
    lot = request.args.get("lot") or None
    if not item_id or not bin_id:
        return _user_error("item_id e bin_id são obrigatórios", 400)
    inv = g.db.execute(
        text(
            """
            SELECT inventory_id, warehouse_id FROM inventory
            WHERE item_id = :i AND bin_id = :b AND lot_number IS NOT DISTINCT FROM :l
            """
        ),
        {"i": item_id, "b": bin_id, "l": lot},
    ).fetchone()
    if inv is None:
        return _user_error("Registro de estoque não encontrado", 404)
    ok, denied = check_warehouse_access(inv.warehouse_id)
    if not ok:
        return denied
    try:
        return jsonify(sea.suggest_storage(g.db, inventory_id=inv.inventory_id,
                                           warehouse_ids=_user_warehouse_ids()))
    except sea.SeaError as exc:
        return _sea_error(exc)


def _withdrawals(*, warehouse_id=None, status=None, po_id=None, withdrawal_id=None, limit=200,
                 scoped=False):
    where = ["TRUE"]
    params = {"limit": limit}
    if scoped:
        scope_clause, scope_params = warehouse_scope_clause("w.warehouse_id")
        where.append("TRUE " + scope_clause)
        params.update(scope_params)
    if warehouse_id:
        where.append("w.warehouse_id = :wid")
        params["wid"] = warehouse_id
    if withdrawal_id:
        where.append("w.withdrawal_id = :wdid")
        params["wdid"] = withdrawal_id
    if status:
        where.append("w.status = ANY(:statuses)")
        params["statuses"] = status
    if po_id:
        where.append("w.po_id = :po")
        params["po"] = po_id
    rows = g.db.execute(
        text(
            f"""
            SELECT w.*, p.po_number, p.order_type, p.service_order_number,
                   COALESCE(w.delivered_to_name, u.full_name) AS delivered_to_name,
                   r.full_name AS requested_by_name, r.email AS requested_by_email,
                   pk.user_id AS picked_by_user_id, pk.full_name AS picked_by_name,
                   pk.photo_updated_at AS picked_by_photo_at,
                   sw.warehouse_code
            FROM withdrawals w
            JOIN purchase_orders p ON p.po_id = w.po_id
            JOIN warehouses sw ON sw.warehouse_id = w.warehouse_id
            LEFT JOIN users u ON u.user_id = w.delivered_to_user_id
            LEFT JOIN users r ON r.username = w.requested_by
            LEFT JOIN users pk ON pk.username = w.picked_by
            WHERE {' AND '.join(where)}
            ORDER BY w.withdrawal_id DESC
            LIMIT :limit
            """
        ),
        params,
    ).fetchall()
    ids = [r.withdrawal_id for r in rows]
    lines = {}
    if ids:
        for ln in g.db.execute(
            text(
                f"""
                SELECT wl.withdrawal_id, wl.inventory_id, wl.quantity, i.sku, i.item_name,
                       i.uom, i.pack_weight_kg, b.bin_code,
                       {destino.order_number_sql("ol", "op")} AS order_number,
                       {destino.order_type_sql("ol", "op")} AS order_type
                FROM withdrawal_lines wl
                JOIN items i ON i.item_id = wl.item_id
                JOIN bins b ON b.bin_id = wl.bin_id
                JOIN withdrawals wd ON wd.withdrawal_id = wl.withdrawal_id
                JOIN purchase_orders op ON op.po_id = wd.po_id
                LEFT JOIN purchase_order_lines ol
                  ON ol.po_id = op.po_id AND ol.item_id = wl.item_id
                WHERE wl.withdrawal_id = ANY(:ids)
                ORDER BY b.bin_code, i.sku
                """
            ),
            {"ids": ids},
        ).fetchall():
            lines.setdefault(ln.withdrawal_id, []).append({
                "inventory_id": ln.inventory_id, "sku": ln.sku, "item_name": ln.item_name,
                "bin_code": ln.bin_code, "quantity": ln.quantity, "uom": ln.uom,
                "order_number": ln.order_number, "order_type": ln.order_type,
                "pack_weight_kg": sea.pack_weight(ln.uom, ln.pack_weight_kg),
            })
    return [
        {
            "withdrawal_id": r.withdrawal_id, "ot": r.po_number, "order_type": r.order_type,
            "service_order_number": r.service_order_number,
            "warehouse_id": r.warehouse_id, "warehouse_code": r.warehouse_code,
            "status": r.status, "requested_by": r.requested_by,
            "requested_by_name": r.requested_by_name, "requested_by_email": r.requested_by_email,
            "requested_at": _iso(r.requested_at), "requester_note": r.requester_note,
            "requester_email": r.requester_email,
            "picked_by": r.picked_by, "picking_started_at": _iso(r.picking_started_at),
            "picked_by_user_id": r.picked_by_user_id, "picked_by_name": r.picked_by_name,
            "picked_by_has_photo": r.picked_by_photo_at is not None,
            "evaluated_by": r.evaluated_by, "evaluated_at": _iso(r.evaluated_at),
            "evaluation_note": r.evaluation_note,
            "ready_at": _iso(r.ready_at), "delivered_to": r.delivered_to_name,
            "delivered_at": _iso(r.delivered_at),
            "confirmed_by": r.confirmed_by, "cancelled_by": r.cancelled_by,
            "cancelled_at": _iso(r.cancelled_at), "cancel_reason": r.cancel_reason,
            "lines": lines.get(r.withdrawal_id, []),
            "orders": sorted({
                " ".join(x for x in (ln["order_type"], ln["order_number"]) if x)
                for ln in lines.get(r.withdrawal_id, []) if ln["order_number"]
            }),
        }
        for r in rows
    ]


@sea_bp.route("/retiradas")
@require_auth
@require_any_page(*WITHDRAWAL_PAGES)
@with_db
def list_retiradas():
    warehouse_id = request.args.get("warehouse_id", type=int)
    if warehouse_id:
        ok, denied = check_warehouse_access(warehouse_id)
        if not ok:
            return denied
    raw = request.args.get("status")
    statuses = [s for s in raw.split(",") if s] if raw else None
    return jsonify({
        "withdrawals": _withdrawals(warehouse_id=warehouse_id, status=statuses, scoped=True),
    })


@sea_bp.route("/retiradas/<int:withdrawal_id>")
@require_auth
@require_any_page(*WITHDRAWAL_PAGES, TERMINAL_PAGE)
@with_db
def get_retirada(withdrawal_id):
    scope_clause, scope_params = _withdrawal_scope(withdrawal_id)
    wh = g.db.execute(
        text(f"SELECT w.warehouse_id FROM withdrawals w WHERE w.withdrawal_id = :id {scope_clause}"),
        {"id": withdrawal_id, **(scope_params or {})},
    ).scalar()
    if wh is None:
        return _user_error("Retirada não encontrada", 404)
    return jsonify({"withdrawal": _withdrawals(warehouse_id=wh, withdrawal_id=withdrawal_id)[0]})


@sea_bp.route("/retiradas/<int:withdrawal_id>/responsavel")
@require_auth
@require_any_page(*WITHDRAWAL_PAGES, TERMINAL_PAGE)
@with_db
def responsavel_retirada(withdrawal_id):
    scope_clause, scope_params = _withdrawal_scope(withdrawal_id)
    row = g.db.execute(
        text(
            f"""
            SELECT u.user_id, u.full_name, u.username
            FROM withdrawals w JOIN users u ON u.username = w.picked_by
            WHERE w.withdrawal_id = :id {scope_clause}
            """
        ),
        {"id": withdrawal_id, **(scope_params or {})},
    ).fetchone()
    if row is None:
        return _user_error("Ninguém aceitou esta retirada ainda.", 404)
    photo = user_photo.load_photo(g.db, row.user_id)
    data_url = (
        f"data:{photo.photo_mime};base64,{base64.b64encode(bytes(photo.photo)).decode()}"
        if photo else None
    )
    return jsonify({"name": row.full_name or row.username, "photo": data_url})


@sea_bp.route("/retiradas", methods=["POST"])
@require_auth
@require_any_page("retirada", TERMINAL_PAGE)
@validate_body(CreateWithdrawalRequest)
@with_db
def create_retirada(validated):
    email = validated.requester_email
    if _is_terminal_account():
        if not email:
            return _user_error("Informe o e-mail corporativo de quem vai retirar.", 400)
    elif email and g.current_user.get("role") != "ADMIN":
        return _user_error(
            "Somente o terminal de retirada pede material em nome de outra pessoa.", 403)
    ot = sea.find_ot(g.db, validated.ot.strip())
    if ot is None:
        return _user_error(f"OT {validated.ot} não encontrada", 404)
    try:
        withdrawal_id = sea.create_withdrawal(
            g.db, ot=ot, lines=[ln.model_dump() for ln in validated.lines],
            username=g.current_user["username"], note=validated.note,
            requester_email=email,
        )
    except sea.SeaError as exc:
        g.db.rollback()
        return _sea_error(exc)
    g.db.commit()
    notifications.dispatch(g.db)
    return jsonify({
        "message": "Retirada solicitada",
        "withdrawal": _withdrawals(withdrawal_id=withdrawal_id)[0],
    }), 201


def _withdrawal_scope(withdrawal_id):
    requested_by = g.db.execute(
        text("SELECT requested_by FROM withdrawals WHERE withdrawal_id = :id"),
        {"id": withdrawal_id},
    ).scalar()
    if requested_by is not None and requested_by == g.current_user["username"]:
        return "", None
    if _is_terminal_account():
        return "AND FALSE", {}
    return warehouse_scope_clause("w.warehouse_id")


def _transition(withdrawal_id, fn, *args, message, own=False, **kwargs):
    scope = _withdrawal_scope(withdrawal_id) if own else warehouse_scope_clause("w.warehouse_id")
    try:
        result = fn(g.db, withdrawal_id, *args, scope=scope, **kwargs)
    except sea.SeaError as exc:
        g.db.rollback()
        return _sea_error(exc), None
    g.db.commit()
    wh = g.db.execute(
        text("SELECT warehouse_id FROM withdrawals WHERE withdrawal_id = :id"),
        {"id": withdrawal_id},
    ).scalar()
    current = _withdrawals(warehouse_id=wh, withdrawal_id=withdrawal_id)
    return jsonify({"message": message, "withdrawal": current[0] if current else None}), result


APPROVAL_STEP_UP = "aprovacao-retirada"


@sea_bp.route("/retiradas/<int:withdrawal_id>/avaliar", methods=["POST"])
@require_auth
@require_step_up("retirada")
@require_admin_or_page_permission("retirada-avaliar")
@validate_body(EvaluateWithdrawalRequest)
@with_db
def avaliar(withdrawal_id, validated):
    if validated.approve:
        denied = step_up_denied(APPROVAL_STEP_UP)
        if denied is not None:
            return denied
    resp, _ = _transition(
        withdrawal_id, sea.evaluate, g.current_user["username"], validated.approve,
        validated.note,
        message="Retirada aprovada" if validated.approve else "Retirada negada")
    if validated.approve and not isinstance(resp, tuple):
        step_up.revoke(g.db, g.current_user.get("jti"), APPROVAL_STEP_UP)
        g.db.commit()
    notifications.dispatch(g.db)
    return resp


@sea_bp.route("/retiradas/<int:withdrawal_id>/separar", methods=["POST"])
@require_auth
@require_step_up("retirada")
@require_admin_or_page_permission("retirada-fazer")
@with_db
def separar(withdrawal_id):
    resp, _ = _transition(withdrawal_id, sea.start_picking, g.current_user["username"],
                          message="Retirada aceita: prepare o material")
    return resp


@sea_bp.route("/retiradas/<int:withdrawal_id>/pronta", methods=["POST"])
@require_auth
@require_step_up("retirada")
@require_admin_or_page_permission("retirada-fazer")
@with_db
def pronta(withdrawal_id):
    resp, _ = _transition(withdrawal_id, sea.mark_ready, g.current_user["username"],
                          message="Retirada pronta para entrega")
    return resp


@sea_bp.route("/retiradas/<int:withdrawal_id>/entregar", methods=["POST"])
@require_auth
@require_any_page("retirada", TERMINAL_PAGE)
@with_db
def entregar(withdrawal_id):
    resp, _ = _transition(withdrawal_id, sea.deliver, g.current_user["user_id"],
                          message="Entrega confirmada e baixa realizada", own=True)
    notifications.dispatch(g.db)
    return resp


@sea_bp.route("/retiradas/<int:withdrawal_id>/cancelar", methods=["POST"])
@require_auth
@require_any_page(*WITHDRAWAL_PAGES, TERMINAL_PAGE)
@validate_body(CancelWithdrawalRequest)
@with_db
def cancelar(withdrawal_id, validated):
    resp, _ = _transition(withdrawal_id, sea.cancel, g.current_user["username"],
                          validated.reason, message="Retirada cancelada", own=True,
                          any_user=g.current_user.get("role") == "ADMIN")
    notifications.dispatch(g.db)
    return resp
