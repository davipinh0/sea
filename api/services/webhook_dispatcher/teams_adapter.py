from dataclasses import dataclass
from typing import Any, Dict, Optional

import requests

from .ssrf_guard import SsrfRejected, assert_url_safe


_SEA_ADMIN_BASE_DEFAULT = "/sales-orders"
_THEME_OPENED      = "FF8C00"
_THEME_FULFILLABLE = "2E7D32"
_THEME_CANCELLED   = "9E9E9E"

_THEME_ALERT_CRITICAL = "C62828"
_THEME_ALERT_WARNING  = "F9A825"

_REQUEST_TIMEOUT_SECONDS = 10


@dataclass
class SendOutcome:
    delivered: bool
    status_code: Optional[int] = None
    error_kind: Optional[str] = None
    error_detail: Optional[str] = None


def _sea_link(base_url: str, so_number: str) -> str:
    suffix = f"?focus={so_number}"
    if not base_url:
        return f"{_SEA_ADMIN_BASE_DEFAULT}{suffix}"
    return f"{base_url.rstrip('/')}{_SEA_ADMIN_BASE_DEFAULT}{suffix}"


def _items_summary(items: list) -> str:
    if not items:
        return "(no items)"
    head = items[:5]
    rendered = []
    for it in head:
        name = it.get("item_name")
        if name:
            rendered.append(f"- {it['sku']} {name} × {it['qty']}")
        else:
            rendered.append(f"- {it['sku']} × {it['qty']}")
    if len(items) > 5:
        rendered.append(f"- (+{len(items) - 5} more)")
    return "\n".join(rendered)


def build_adaptive_card(event_type: str, payload: Dict[str, Any], *, sea_base_url: str = "") -> Dict[str, Any]:
    if event_type == "backorder.opened":
        return _build_opened_card(payload, sea_base_url)
    if event_type == "backorder.fulfillable":
        return _build_fulfillable_card(payload, sea_base_url)
    if event_type == "backorder.cancelled":
        return _build_cancelled_card(payload, sea_base_url)
    raise ValueError(f"teams_adapter: unsupported event_type {event_type!r}")


def _base_card(*, theme: str, summary: str, title: str, text_body: str) -> Dict[str, Any]:
    return {
        "@type":       "MessageCard",
        "@context":    "https://schema.org/extensions",
        "themeColor":  theme,
        "summary":     summary,
        "title":       title,
        "text":        text_body,
    }


def _open_action(label: str, uri: str) -> Dict[str, Any]:
    return {
        "@type":   "OpenUri",
        "name":    label,
        "targets": [{"os": "default", "uri": uri}],
    }


def _build_opened_card(payload: Dict[str, Any], base_url: str) -> Dict[str, Any]:
    bo_number     = payload.get("backorder_so_number", "")
    parent_number = payload.get("parent_so_number", "")
    customer      = payload.get("customer_name") or "(unknown customer)"
    items         = payload.get("items", [])
    link          = _sea_link(base_url, bo_number)

    title = f"Item shorted on {parent_number}"
    body = (
        f"**Customer:** {customer}\n\n"
        f"**Backorder:** {bo_number}\n\n"
        f"**Items shorted:**\n{_items_summary(items)}"
    )
    card = _base_card(
        theme=_THEME_OPENED,
        summary=f"Backorder opened: {bo_number}",
        title=title,
        text_body=body,
    )
    card["potentialAction"] = [_open_action("Open in SEA", link)]
    return card


def _build_fulfillable_card(payload: Dict[str, Any], base_url: str) -> Dict[str, Any]:
    bo_number     = payload.get("backorder_so_number", "")
    parent_number = payload.get("parent_so_number", "")
    customer      = payload.get("customer_name") or "(unknown customer)"
    items         = payload.get("items", [])
    days          = payload.get("days_waiting", 0)
    link          = _sea_link(base_url, bo_number)

    title = f"Backorder ready to ship: {bo_number}"
    body = (
        f"**Customer:** {customer}\n\n"
        f"**Original SO:** {parent_number}\n\n"
        f"**Days waiting:** {days}\n\n"
        f"**Items:**\n{_items_summary(items)}"
    )
    card = _base_card(
        theme=_THEME_FULFILLABLE,
        summary=f"Backorder fulfillable: {bo_number}",
        title=title,
        text_body=body,
    )
    card["potentialAction"] = [_open_action("Open in SEA", link)]
    return card


def _build_cancelled_card(payload: Dict[str, Any], base_url: str) -> Dict[str, Any]:
    bo_number     = payload.get("backorder_so_number", "")
    parent_number = payload.get("parent_so_number", "")
    reason        = payload.get("cancellation_reason", "other")
    link          = _sea_link(base_url, bo_number)

    title = f"Backorder cancelled: {bo_number}"
    body = (
        f"**Original SO:** {parent_number}\n\n"
        f"**Reason:** {reason}"
    )
    card = _base_card(
        theme=_THEME_CANCELLED,
        summary=f"Backorder cancelled: {bo_number}",
        title=title,
        text_body=body,
    )
    card["potentialAction"] = [_open_action("Open in SEA", link)]
    return card


_ALERT_SPECS = {
    "dispatcher.delivery_stalled": {
        "theme": _THEME_ALERT_CRITICAL,
        "title": "Webhook delivery stalled",
    },
    "dispatcher.subscription_paused": {
        "theme": _THEME_ALERT_CRITICAL,
        "title": "Webhook subscription auto-paused",
    },
    "dispatcher.dlq_growth": {
        "theme": _THEME_ALERT_WARNING,
        "title": "Webhook deliveries dead-lettering",
    },
    "dispatcher.subscription_lagging": {
        "theme": _THEME_ALERT_WARNING,
        "title": "Webhook delivery falling behind",
    },
}


def _alert_body_lines(alert_type: str, details: Dict[str, Any]) -> list:
    sub = details.get("subscription_id", "(unknown subscription)")
    if alert_type == "dispatcher.delivery_stalled":
        return [
            f"**Subscription:** {sub}",
            f"**Stuck deliveries:** {details.get('stuck_count', '?')}",
            f"**Oldest stuck for:** {details.get('oldest_age_s', '?')}s",
        ]
    if alert_type == "dispatcher.subscription_paused":
        return [
            f"**Subscription:** {sub}",
            f"**Pause reason:** {details.get('pause_reason', '(unset)')}",
        ]
    if alert_type == "dispatcher.dlq_growth":
        lines = [
            f"**Subscription:** {sub}",
            f"**Dead-lettered events:** {details.get('dlq_count', '?')}",
        ]
        kinds = details.get("recent_error_kinds")
        if kinds:
            lines.append(f"**Recent error kinds:** {kinds}")
        return lines
    if alert_type == "dispatcher.subscription_lagging":
        return [
            f"**Subscription:** {sub}",
            f"**Events behind:** {details.get('lag_count', '?')}",
        ]
    return [f"**Subscription:** {sub}"] + [
        f"**{k}:** {v}" for k, v in details.items() if k != "subscription_id"
    ]


def build_dispatcher_alert_card(
    alert_type: str, details: Dict[str, Any]
) -> Dict[str, Any]:
    spec = _ALERT_SPECS.get(alert_type)
    if spec is None:
        raise ValueError(
            f"teams_adapter: unsupported dispatcher alert_type {alert_type!r}"
        )
    body = "\n\n".join(_alert_body_lines(alert_type, details))
    return _base_card(
        theme=spec["theme"],
        summary=f"{spec['title']}: {details.get('subscription_id', '')}".strip(),
        title=spec["title"],
        text_body=body,
    )


def send_to_teams(url: str, card: Dict[str, Any]) -> SendOutcome:
    try:
        assert_url_safe(url)
    except SsrfRejected as exc:
        return SendOutcome(
            delivered=False,
            error_kind="ssrf_rejected",
            error_detail=str(exc),
        )

    try:
        resp = requests.post(
            url,
            json=card,
            timeout=_REQUEST_TIMEOUT_SECONDS,
            headers={"Content-Type": "application/json"},
        )
    except requests.exceptions.Timeout as exc:
        return SendOutcome(
            delivered=False,
            error_kind="timeout",
            error_detail=str(exc),
        )
    except requests.exceptions.RequestException as exc:
        return SendOutcome(
            delivered=False,
            error_kind="network_error",
            error_detail=str(exc),
        )

    if 200 <= resp.status_code < 300:
        return SendOutcome(delivered=True, status_code=resp.status_code)
    return SendOutcome(
        delivered=False,
        status_code=resp.status_code,
        error_kind="teams_rejected",
        error_detail=(resp.text or "")[:500],
    )
