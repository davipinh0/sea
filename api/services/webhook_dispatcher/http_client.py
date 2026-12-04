import logging
from dataclasses import dataclass
from typing import Optional

from . import error_catalog
from . import ssrf_guard


LOGGER = logging.getLogger("webhook_dispatcher.http_client")

_DEFAULT_HTTP_TIMEOUT_S = 10.0
_DEFAULT_HTTP_CONNECT_TIMEOUT_S = 5.0
_DEFAULT_HTTP_READ_TIMEOUT_S = 8.0

_MAX_RESPONSE_BODY_BYTES = 64 * 1024


class SingleSerializationViolation(RuntimeError):
    pass


@dataclass(frozen=True)
class HttpResponse:

    status_code: Optional[int]
    error_kind: Optional[str]
    error_detail: Optional[str]


def classify_exception(exc: Exception) -> tuple[str, str]:
    import requests  # noqa: WPS433  -- localised import

    if isinstance(exc, requests.exceptions.SSLError):
        kind = "tls"
    elif isinstance(exc, requests.exceptions.Timeout):
        kind = "timeout"
    elif isinstance(exc, requests.exceptions.TooManyRedirects):
        kind = "unknown"
    elif isinstance(exc, requests.exceptions.ConnectionError):
        kind = "connection"
    else:
        kind = "unknown"
    return kind, error_catalog.get_short_message(kind)


def classify_status_code(status_code: int) -> str:
    if 200 <= status_code < 300:
        return "unknown"
    if 500 <= status_code < 600:
        return "5xx"
    if 300 <= status_code < 400:
        return "redirected"
    return "4xx"


class HttpClient:

    def __init__(
        self,
        timeout_s: float = _DEFAULT_HTTP_TIMEOUT_S,
        connect_timeout_s: float = _DEFAULT_HTTP_CONNECT_TIMEOUT_S,
        read_timeout_s: float = _DEFAULT_HTTP_READ_TIMEOUT_S,
    ):
        self.timeout_s = timeout_s
        self.connect_timeout_s = connect_timeout_s
        self.read_timeout_s = read_timeout_s
        self._session = None

    def _get_session(self):
        if self._session is None:
            import requests  # noqa: WPS433
            self._session = requests.Session()
            self._session.verify = True
        return self._session

    def close(self) -> None:
        if self._session is not None:
            try:
                self._session.close()
            except Exception:  # noqa: BLE001
                pass
            self._session = None

    def send(
        self,
        url: str,
        body: bytes,
        signature: str,
        timestamp: int,
        secret_generation: int,
        event_type: str,
        event_id: int,
        signed_body_for_assertion: bytes,
    ) -> HttpResponse:
        if not (
            body is signed_body_for_assertion
            or body == signed_body_for_assertion
        ):
            raise SingleSerializationViolation(
                "single-serialization invariant violated: the bytes about "
                "to be POSTed do not match the bytes that were signed."
            )

        import requests  # noqa: WPS433

        headers = {
            "Content-Type": "application/json",
            "X-SEA-Signature": signature,
            "X-SEA-Signature-Generation": str(secret_generation),
            "X-SEA-Delivery-Id": f"{event_id}:{timestamp}",
            "X-SEA-Event-Type": event_type,
            "X-SEA-Timestamp": str(timestamp),
        }

        session = self._get_session()
        import threading
        from queue import Empty, Queue

        result_q: Queue = Queue(maxsize=1)

        def _do_request():
            try:
                ssrf_guard.assert_url_safe(url)
            except ssrf_guard.SsrfRejected as exc:
                result_q.put(("ssrf", exc))
                return
            except Exception as exc:  # noqa: BLE001
                result_q.put(("err", exc))
                return
            try:
                resp = session.post(
                    url,
                    data=body,
                    headers=headers,
                    timeout=(self.connect_timeout_s, self.read_timeout_s),
                    verify=True,
                    allow_redirects=False,
                    stream=True,
                )
                result_q.put(("ok", resp))
            except Exception as exc:  # noqa: BLE001
                result_q.put(("err", exc))

        threading.Thread(target=_do_request, daemon=True).start()
        try:
            kind, payload = result_q.get(timeout=self.timeout_s)
        except Empty:
            return HttpResponse(
                status_code=None,
                error_kind="timeout",
                error_detail=error_catalog.get_short_message("timeout"),
            )

        if kind == "ssrf":
            return HttpResponse(
                status_code=None,
                error_kind="ssrf_rejected",
                error_detail=error_catalog.get_short_message("ssrf_rejected"),
            )

        if kind == "err":
            err_kind, err_detail = classify_exception(payload)
            return HttpResponse(
                status_code=None,
                error_kind=err_kind,
                error_detail=err_detail,
            )
        response = payload

        try:
            try:
                advertised = int(response.headers.get("Content-Length", "0"))
            except (TypeError, ValueError):
                advertised = 0
            if advertised > _MAX_RESPONSE_BODY_BYTES:
                kind = classify_status_code(response.status_code)
                if kind not in ("4xx", "5xx", "redirected"):
                    kind = "5xx"
                return HttpResponse(
                    status_code=response.status_code,
                    error_kind=kind,
                    error_detail=error_catalog.get_short_message(kind),
                )

            if 200 <= response.status_code < 300:
                return HttpResponse(
                    status_code=response.status_code,
                    error_kind=None,
                    error_detail=None,
                )
            kind = classify_status_code(response.status_code)
            return HttpResponse(
                status_code=response.status_code,
                error_kind=kind,
                error_detail=error_catalog.get_short_message(kind),
            )
        finally:
            try:
                response.close()
            except Exception:  # noqa: BLE001
                pass
