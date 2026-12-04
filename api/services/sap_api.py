from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime

import requests

SERVICES = {
    "ordem": ("API_MAINTENANCEORDER", "MaintenanceOrder"),
    "plano": ("API_MAINTENANCEPLAN", "MaintenancePlan"),
    "confirmacao": ("API_MAINTORDERCONFIRMATION", "MaintOrderConfirmation"),
    "nota": ("API_MAINTNOTIFICATION", "MaintenanceNotification"),
    "centro": ("API_WORK_CENTERS", "A_WorkCenters"),
    "equipamento": ("API_EQUIPMENT", "Equipment"),
    "local": ("API_FUNCTIONALLOCATION", "FunctionalLocation"),
}
SERVICE_ROOT = "/sap/opu/odata/sap/"
_SAFE = re.compile(r"^[A-Za-z0-9._/\-]{1,40}$")
_DATE = re.compile(r"/Date\((-?\d+)(?:[+-]\d+)?\)/")
MAX_ROWS = 500


class SapApiError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class SapConfig:
    base_url: str
    auth: str
    api_key: str | None
    user: str | None
    password: str | None
    token_url: str | None
    client_id: str | None
    client_secret: str | None
    sap_client: str | None
    timeout: float
    verify: bool | str

    @property
    def summary(self) -> dict[str, object]:
        return {"base_url": self.base_url, "auth": self.auth, "sap_client": self.sap_client,
                "timeout": self.timeout, "ca_bundle": isinstance(self.verify, str)}


def config() -> SapConfig | None:
    base = (os.environ.get("SEA_SAP_BASE_URL") or "").strip().rstrip("/")
    if not base:
        return None
    if not base.startswith("https://"):
        raise SapApiError("SEA_SAP_BASE_URL precisa começar com https://.", status=500)
    auth = (os.environ.get("SEA_SAP_AUTH") or "apikey").strip().lower()
    env = {k: (os.environ.get(k) or "").strip() or None for k in (
        "SEA_SAP_API_KEY", "SEA_SAP_USER", "SEA_SAP_PASSWORD", "SEA_SAP_OAUTH_TOKEN_URL",
        "SEA_SAP_CLIENT_ID", "SEA_SAP_CLIENT_SECRET", "SEA_SAP_CLIENT", "SEA_SAP_CA_BUNDLE")}
    needed = {"apikey": ("SEA_SAP_API_KEY",), "basic": ("SEA_SAP_USER", "SEA_SAP_PASSWORD"),
              "oauth": ("SEA_SAP_OAUTH_TOKEN_URL", "SEA_SAP_CLIENT_ID", "SEA_SAP_CLIENT_SECRET")}
    if auth not in needed:
        raise SapApiError("SEA_SAP_AUTH deve ser apikey, basic ou oauth.", status=500)
    missing = [k for k in needed[auth] if not env[k]]
    if missing:
        raise SapApiError(f"Falta configurar: {', '.join(missing)}.", status=500)
    try:
        timeout = float(os.environ.get("SEA_SAP_TIMEOUT") or 20)
    except ValueError:
        timeout = 20.0
    return SapConfig(base_url=base, auth=auth, api_key=env["SEA_SAP_API_KEY"],
                     user=env["SEA_SAP_USER"], password=env["SEA_SAP_PASSWORD"],
                     token_url=env["SEA_SAP_OAUTH_TOKEN_URL"], client_id=env["SEA_SAP_CLIENT_ID"],
                     client_secret=env["SEA_SAP_CLIENT_SECRET"], sap_client=env["SEA_SAP_CLIENT"],
                     timeout=min(max(timeout, 3.0), 120.0),
                     verify=env["SEA_SAP_CA_BUNDLE"] or True)


_token_lock = threading.Lock()
_token: dict[str, object] = {}


def _oauth_token(cfg: SapConfig, session) -> str:
    with _token_lock:
        if _token.get("value") and float(_token.get("expires", 0)) > time.time() + 60:
            return str(_token["value"])
        resp = session.post(cfg.token_url, data={"grant_type": "client_credentials"},
                            auth=(cfg.client_id, cfg.client_secret), timeout=cfg.timeout,
                            verify=cfg.verify)
        if resp.status_code != 200:
            raise SapApiError(f"O SAP recusou o token OAuth (HTTP {resp.status_code}).")
        body = resp.json()
        _token.update(value=body["access_token"],
                      expires=time.time() + int(body.get("expires_in", 300)))
        return str(_token["value"])


def _headers_and_auth(cfg: SapConfig, session):
    headers = {"Accept": "application/json"}
    auth = None
    if cfg.auth == "apikey":
        headers["APIKey"] = cfg.api_key
    elif cfg.auth == "basic":
        auth = (cfg.user, cfg.password)
    else:
        headers["Authorization"] = f"Bearer {_oauth_token(cfg, session)}"
    return headers, auth


def _literal(value: str) -> str:
    value = (value or "").strip()
    if not _SAFE.match(value):
        raise SapApiError("Código inválido: use letras, números, ponto, hífen, barra ou _.",
                          status=400)
    return value


def _get(service_key: str, resource: str, params: dict | None = None, *, cfg=None,
         session=None) -> dict:
    cfg = cfg or config()
    if cfg is None:
        raise SapApiError("A integração com o SAP não está configurada.", status=503)
    service, _ = SERVICES[service_key]
    session = session or requests
    headers, auth = _headers_and_auth(cfg, session)
    query = {"$format": "json", **(params or {})}
    if cfg.sap_client:
        query["sap-client"] = cfg.sap_client
    url = f"{cfg.base_url}{SERVICE_ROOT}{service}/{resource}"
    try:
        resp = session.get(url, params=query, headers=headers, auth=auth, timeout=cfg.timeout,
                           verify=cfg.verify)
    except requests.Timeout:
        raise SapApiError(f"O SAP não respondeu em {cfg.timeout:.0f} s ({service}).",
                          status=504) from None
    except requests.RequestException as exc:
        raise SapApiError(f"Sem conexão com o SAP ({service}): {type(exc).__name__}.") from None
    if resp.status_code == 404:
        raise SapApiError("Não encontrado no SAP.", status=404)
    if resp.status_code in (401, 403):
        raise SapApiError(f"O SAP recusou o acesso ao {service} (HTTP {resp.status_code}): "
                          "confira a chave ou o usuário e as permissões.", status=502)
    if resp.status_code >= 400:
        raise SapApiError(f"O SAP respondeu HTTP {resp.status_code} ({service}).")
    try:
        return resp.json()
    except ValueError:
        raise SapApiError(f"Resposta do SAP não é JSON ({service}).") from None


def _results(body: dict) -> list[dict]:
    d = body.get("d", body)
    if isinstance(d, dict) and "results" in d:
        return d["results"]
    return [d] if isinstance(d, dict) and d else []


def _date(value):
    if not value:
        return None
    if isinstance(value, str):
        m = _DATE.match(value)
        if m:
            return datetime.fromtimestamp(int(m.group(1)) / 1000, UTC).date().isoformat()
        return value[:10]
    return None


def _num(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(number) if number.is_integer() else number


def _clean(value):
    return value.strip() if isinstance(value, str) and value.strip() else None


def _variants(code: str) -> list[str]:
    code = _literal(code)
    out = [code]
    if code.isdigit() and len(code) < 12:
        out.append(code.zfill(12))
    return out


def _first(service_key: str, entity: str, field: str, code: str, expand: str | None = None,
           **kw) -> dict:
    for value in _variants(code):
        params = {"$filter": f"{field} eq '{value}'", "$top": "1"}
        if expand:
            params["$expand"] = expand
        rows = _results(_get(service_key, entity, params, **kw))
        if rows:
            return rows[0]
    raise SapApiError("Não encontrado no SAP.", status=404)


def ordem(numero: str, **kw) -> dict[str, object]:
    raw = _first("ordem", "MaintenanceOrder", "MaintenanceOrder", numero,
                 expand="to_MaintenanceOrderOperation/to_MaintOrderOpComponent", **kw)
    operations = _results(raw.get("to_MaintenanceOrderOperation") or {})
    components = []
    for op in operations:
        for c in _results(op.get("to_MaintOrderOpComponent") or {}):
            components.append({
                "operacao": _clean(c.get("MaintenanceOrderOperation")),
                "componente": _clean(c.get("MaintenanceOrderComponent")),
                "reserva": _clean(c.get("Reservation")),
                "item_reserva": _clean(c.get("ReservationItem")),
                "material": (_clean(c.get("Product")) or "").lstrip("0") or None,
                "descricao": _clean(c.get("MaintOrdOperationComponentText")),
                "quantidade": _num(c.get("MaintOrdOpCompRequiredQuantity")),
                "unidade": _clean(c.get("BaseUnit")),
                "centro": _clean(c.get("Plant")),
                "deposito": _clean(c.get("StorageLocation")),
                "data_necessidade": _date(c.get("RequirementDate")),
                "baixa_final": bool(c.get("ReservationIsFinallyIssued")),
            })
    return {
        "ordem": (_clean(raw.get("MaintenanceOrder")) or "").lstrip("0") or None,
        "tipo": _clean(raw.get("MaintenanceOrderType")),
        "descricao": _clean(raw.get("MaintenanceOrderDesc")),
        "centro_planejamento": _clean(raw.get("MaintenancePlanningPlant")),
        "centro_manutencao": _clean(raw.get("MaintenancePlant")),
        "centro_trabalho": _clean(raw.get("MainWorkCenter")),
        "equipamento": _clean(raw.get("Equipment")),
        "equipamento_nome": _clean(raw.get("EquipmentName")),
        "local_instalacao": _clean(raw.get("FunctionalLocation")),
        "prioridade": _clean(raw.get("MaintPriority")),
        "nota": (_clean(raw.get("MaintenanceNotification")) or "").lstrip("0") or None,
        "inicio": _date(raw.get("MaintOrdBasicStartDate")),
        "fim": _date(raw.get("MaintOrdBasicEndDate")),
        "fase": _clean(raw.get("MaintOrdProcessPhaseCode")),
        "operacoes": [{"operacao": _clean(op.get("MaintenanceOrderOperation")),
                       "descricao": _clean(op.get("OperationDescription")),
                       "centro_trabalho": _clean(op.get("WorkCenter"))} for op in operations],
        "componentes": components,
    }


def nota(numero: str, **kw) -> dict[str, object]:
    r = _first("nota", "MaintenanceNotification", "MaintenanceNotification", numero, **kw)
    return {"nota": (_clean(r.get("MaintenanceNotification")) or "").lstrip("0") or None,
            "tipo": _clean(r.get("NotificationType")), "texto": _clean(r.get("NotificationText")),
            "prioridade": _clean(r.get("MaintPriorityDesc")) or _clean(r.get("MaintPriority")),
            "fase": _clean(r.get("NotifProcessingPhaseDesc")),
            "objeto_tecnico": _clean(r.get("TechnicalObjectLabel")),
            "objeto_descricao": _clean(r.get("TechnicalObjectDescription")),
            "local_instalacao": _clean(r.get("FunctionalLocationLabelName")),
            "centro_trabalho": _clean(r.get("MainWorkCenter")),
            "reportado_por": _clean(r.get("ReporterFullName")) or _clean(r.get("ReportedByUser")),
            "criada_em": _date(r.get("CreationDate")),
            "parado": bool(r.get("MaintenanceObjectIsDown"))}


def plano(numero: str, **kw) -> dict[str, object]:
    r = _first("plano", "MaintenancePlan", "MaintenancePlan", numero, **kw)
    return {"plano": _clean(r.get("MaintenancePlan")), "descricao": _clean(r.get("MaintenancePlanDesc")),
            "estrategia": _clean(r.get("MaintenanceStrategy")),
            "categoria": _clean(r.get("MaintenancePlanCategory")),
            "itens": _num(r.get("NumberOfMaintenanceItems")),
            "inicio": _date(r.get("BasicStartDate")), "fim": _date(r.get("SchedulingEndDate")),
            "status": _clean(r.get("MaintenancePlanSystemStatus"))}


def confirmacoes(numero_ordem: str, **kw) -> list[dict[str, object]]:
    rows = []
    for value in _variants(numero_ordem):
        rows = _results(_get("confirmacao", "MaintOrderConfirmation",
                             {"$filter": f"MaintenanceOrder eq '{value}'", "$top": str(MAX_ROWS)},
                             **kw))
        if rows:
            break
    return [{"confirmacao": _clean(r.get("MaintOrderConf")),
             "operacao": _clean(r.get("MaintenanceOrderOperation")),
             "trabalho_real": _num(r.get("ActualWorkQuantity")),
             "unidade": _clean(r.get("ActualWorkQuantityUnit")),
             "inicio": _date(r.get("OperationConfirmedStartDate")),
             "fim": _date(r.get("OperationConfirmedEndDate")),
             "final": bool(r.get("IsFinalConfirmation")),
             "texto": _clean(r.get("ConfirmationText")),
             "documento_material": _clean(r.get("MaterialDocument"))} for r in rows]


def centro_trabalho(codigo: str, **kw) -> list[dict[str, object]]:
    rows = _results(_get("centro", "A_WorkCenters",
                         {"$filter": f"WorkCenter eq '{_literal(codigo)}'", "$top": "20"}, **kw))
    if not rows:
        raise SapApiError("Não encontrado no SAP.", status=404)
    return [{"centro_trabalho": _clean(r.get("WorkCenter")), "descricao": _clean(r.get("WorkCenterDesc")),
             "centro": _clean(r.get("Plant")), "categoria": _clean(r.get("WorkCenterCategoryCode")),
             "responsavel": _clean(r.get("WorkCenterResponsibleName")),
             "local": _clean(r.get("WorkCenterLocation"))} for r in rows]


def equipamento(numero: str, **kw) -> dict[str, object]:
    r = _first("equipamento", "Equipment", "Equipment", numero, **kw)
    return {"equipamento": (_clean(r.get("Equipment")) or "").lstrip("0") or None,
            "nome": _clean(r.get("EquipmentName")), "categoria": _clean(r.get("EquipmentCategory")),
            "tipo": _clean(r.get("TechnicalObjectType")),
            "local_instalacao": _clean(r.get("FunctionalLocationLabelName")),
            "centro_manutencao": _clean(r.get("MaintenancePlant")),
            "centro_trabalho": _clean(r.get("MainWorkCenter")),
            "fabricante": _clean(r.get("AssetManufacturerName")),
            "modelo": _clean(r.get("ManufacturerPartTypeName")),
            "serie": _clean(r.get("ManufacturerSerialNumber")),
            "material": _clean(r.get("Material"))}


def local_instalacao(codigo: str, **kw) -> dict[str, object]:
    r = _first("local", "FunctionalLocation", "FunctionalLocationLabelName", codigo, **kw)
    return {"local_instalacao": _clean(r.get("FunctionalLocationLabelName")),
            "nome": _clean(r.get("FunctionalLocationName")),
            "superior": _clean(r.get("SuperiorFuncnlLocLabelName")),
            "categoria": _clean(r.get("FunctionalLocationCategory")),
            "centro_manutencao": _clean(r.get("MaintenancePlant")),
            "centro_trabalho": _clean(r.get("MainWorkCenter")),
            "tem_equipamento": bool(r.get("FunctionalLocationHasEquipment"))}


def status(**kw) -> dict[str, object]:
    try:
        cfg = config()
    except SapApiError as exc:
        return {"configurado": False, "erro": str(exc), "servicos": []}
    if cfg is None:
        return {"configurado": False, "erro": None, "servicos": []}
    results = []
    for key, (service, entity) in SERVICES.items():
        start = time.monotonic()
        try:
            _get(key, entity, {"$top": "1"}, cfg=cfg, **kw)
            ok, error = True, None
        except SapApiError as exc:
            ok, error = False, str(exc)
        results.append({"chave": key, "servico": service, "ok": ok, "erro": error,
                        "ms": round((time.monotonic() - start) * 1000)})
    return {"configurado": True, "config": cfg.summary, "servicos": results}
