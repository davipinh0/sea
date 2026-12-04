import logging
import os
import sys
import uuid
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, g, request
from flask_cors import CORS
from werkzeug.middleware.proxy_fix import ProxyFix

load_dotenv()

logger = logging.getLogger(__name__)


def check_build_version(build_file_path="/app/BUILD_VERSION"):
    from version import __version__ as code_version

    build_file = Path(build_file_path)
    if not build_file.exists():
        logger.warning(
            "No %s found. Skipping version check. "
            "Expected in development, may indicate stale image in production.",
            build_file_path,
        )
        return

    build_version = build_file.read_text().strip()
    if build_version != code_version:
        logger.critical(
            "Docker image version (%s) does not match code version (%s). "
            "This means you upgraded the code without rebuilding the Docker image. "
            "Run: docker compose down && docker compose build && docker compose up -d",
            build_version,
            code_version,
        )
        sys.exit(2)


def create_app():
    check_build_version()

    app = Flask(__name__)

    proxy_fix_active = os.getenv("TRUST_PROXY", "").lower() in ("true", "1", "yes")

    api_bind_host = os.getenv("API_BIND_HOST", "").strip()
    allow_open_bind = os.getenv("SEA_ALLOW_OPEN_BIND", "").lower() in (
        "true", "1", "yes"
    )
    if proxy_fix_active and api_bind_host == "0.0.0.0":
        message = (
            "Unsafe deployment: TRUST_PROXY=true combined with "
            "API_BIND_HOST=0.0.0.0 exposes the api to X-Forwarded-For "
            "spoofing from any client that can reach port 5000. Set "
            "API_BIND_HOST=127.0.0.1 and put a reverse proxy in front, "
            "or set TRUST_PROXY=false if the api is directly reachable. "
            "If this combination is intentional (network-level "
            "protection applied elsewhere), set SEA_ALLOW_OPEN_BIND=1 "
            "to acknowledge the risk and continue. See V-206 in "
            "docs/deployment.md."
        )
        if not allow_open_bind:
            raise RuntimeError(message)
        logger.critical("ACK via SEA_ALLOW_OPEN_BIND=1: %s", message)

    if proxy_fix_active:
        app.wsgi_app = ProxyFix(
            app.wsgi_app,
            x_for=1,
            x_proto=1,
            x_host=1,
            x_prefix=0,
        )
    if proxy_fix_active:
        logger.warning(
            "ProxyFix active: trusting X-Forwarded-* headers (TRUST_PROXY=true)"
        )
    else:
        logger.warning(
            "ProxyFix inactive: not trusting proxy headers (TRUST_PROXY not set)"
        )
    app.config["PROXY_FIX_ACTIVE"] = proxy_fix_active

    app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL environment variable is required")
    app.config["SQLALCHEMY_DATABASE_URI"] = database_url

    jwt_secret = os.getenv("JWT_SECRET")
    if not jwt_secret:
        raise RuntimeError("JWT_SECRET environment variable is required")
    app.config["JWT_SECRET"] = jwt_secret

    from middleware.auth_middleware import validate_pepper_config
    validate_pepper_config(os.getenv("SEA_TOKEN_PEPPER"))

    from services.webhook_dispatcher import env_validator as _dispatcher_env
    _dispatcher_env.validate_or_die()

    _retention_raw = os.getenv("SEA_INBOUND_SOURCE_PAYLOAD_RETENTION_DAYS")
    if _retention_raw is not None and _retention_raw.strip() != "":
        try:
            _retention_days = int(_retention_raw)
        except ValueError:
            raise RuntimeError(
                f"SEA_INBOUND_SOURCE_PAYLOAD_RETENTION_DAYS={_retention_raw!r} "
                f"is not an integer. Unset for the default (90), or set to a "
                f"value >= 7."
            )
        if _retention_days < 7:
            raise RuntimeError(
                f"SEA_INBOUND_SOURCE_PAYLOAD_RETENTION_DAYS={_retention_days} "
                f"is below the 7-day hard floor. A typo'd or zero value would "
                f"wipe forensic context; refusing to boot. Set to >= 7 or "
                f"unset for the 90-day default."
            )

    _max_body_raw = os.getenv("SEA_INBOUND_MAX_BODY_KB")
    if _max_body_raw is not None and _max_body_raw.strip() != "":
        try:
            _max_body_kb = int(_max_body_raw)
        except ValueError:
            raise RuntimeError(
                f"SEA_INBOUND_MAX_BODY_KB={_max_body_raw!r} is not an "
                f"integer. Unset for the default (256), or set to a value "
                f"in [16, 4096]."
            )
        if _max_body_kb < 16 or _max_body_kb > 4096:
            raise RuntimeError(
                f"SEA_INBOUND_MAX_BODY_KB={_max_body_kb} is outside the "
                f"[16, 4096] range. A typo'd value would silently degrade "
                f"the body-size cap; refusing to boot. Set to a value in "
                f"[16, 4096] or unset for the 256 KB default."
            )

    _dockd_max_body_raw = os.getenv("SEA_DOCKD_MAX_BODY_KB")
    if _dockd_max_body_raw is not None and _dockd_max_body_raw.strip() != "":
        try:
            _dockd_max_body_kb = int(_dockd_max_body_raw)
        except ValueError:
            raise RuntimeError(
                f"SEA_DOCKD_MAX_BODY_KB={_dockd_max_body_raw!r} is not "
                f"an integer. Unset for the default (64), or set to a "
                f"value in [16, 1024]."
            )
        if _dockd_max_body_kb < 16 or _dockd_max_body_kb > 1024:
            raise RuntimeError(
                f"SEA_DOCKD_MAX_BODY_KB={_dockd_max_body_kb} is outside "
                f"the [16, 1024] range. A typo'd value would silently "
                f"degrade the body-size cap; refusing to boot. Set to a "
                f"value in [16, 1024] or unset for the 64 KB default."
            )

    _pos_max_body_raw = os.getenv("SEA_POS_MAX_BODY_KB")
    if _pos_max_body_raw is not None and _pos_max_body_raw.strip() != "":
        try:
            _pos_max_body_kb = int(_pos_max_body_raw)
        except ValueError:
            raise RuntimeError(
                f"SEA_POS_MAX_BODY_KB={_pos_max_body_raw!r} is not "
                f"an integer. Unset for the default (256), or set to a "
                f"value in [16, 4096]."
            )
        if _pos_max_body_kb < 16 or _pos_max_body_kb > 4096:
            raise RuntimeError(
                f"SEA_POS_MAX_BODY_KB={_pos_max_body_kb} is outside "
                f"the [16, 4096] range. A typo'd value would silently "
                f"degrade the body-size cap; refusing to boot. Set to a "
                f"value in [16, 4096] or unset for the 256 KB default."
            )

    for _name, _default in (
        ("SEA_POS_LOCK_TIMEOUT_MS", 2000),
        ("SEA_POS_STATEMENT_TIMEOUT_MS", 4000),
    ):
        _raw = os.getenv(_name)
        if _raw is None or _raw.strip() == "":
            continue
        try:
            _val = int(_raw)
        except ValueError:
            raise RuntimeError(
                f"{_name}={_raw!r} is not an integer. Unset for the "
                f"default ({_default}), or set to a value in [100, 30000]."
            )
        if _val < 100 or _val > 30000:
            raise RuntimeError(
                f"{_name}={_val} is outside the [100, 30000] range. A "
                f"typo'd value would either deadlock the handler or "
                f"silently wait forever; refusing to boot. Set to a "
                f"value in [100, 30000] or unset for the {_default} ms "
                f"default."
            )

    from services.mapping_loader import boot_load as _mapping_boot_load
    mappings_dir = os.getenv("SEA_INBOUND_MAPPINGS_DIR", "/db/mappings")
    if not os.path.isdir(mappings_dir):
        os.makedirs(mappings_dir, exist_ok=True)
    app.config["SEA_INBOUND_MAPPINGS_DIR"] = mappings_dir
    app.config["MAPPING_REGISTRY"] = _mapping_boot_load(database_url, mappings_dir)

    cors_origins = os.getenv(
        "CORS_ORIGINS",
        "http://localhost:3000,http://localhost:5000,http://localhost:8081",
    ).split(",")
    resolved_origins = [o.strip() for o in cors_origins]
    CORS(app, origins=resolved_origins, supports_credentials=True)

    from services.rate_limit import init_limiter, _resolve_storage_uri
    init_limiter(app)

    from services import token_cache
    _broker_url = os.getenv("CELERY_BROKER_URL", "")
    if _broker_url.startswith(("redis://", "rediss://")):
        token_cache.start_invalidation_subscriber(_broker_url)
    else:
        token_cache.start_invalidation_subscriber(None)

    token_cache.start_pg_listen_subscriber(database_url)

    csp_policy = (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "font-src 'self'; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self'; "
        "object-src 'none'; "
        "report-uri /api/csp-report"
    )

    @app.before_request
    def _mint_source_txn_id():
        inbound = request.headers.get("X-Request-ID", "").strip()
        if inbound:
            try:
                g.source_txn_id = uuid.UUID(inbound)
            except (ValueError, TypeError):
                g.source_txn_id = uuid.uuid4()
        else:
            g.source_txn_id = uuid.uuid4()

    @app.after_request
    def set_security_headers(response):
        from flask import request as _request
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "0"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Content-Security-Policy"] = csp_policy
        is_https = _request.is_secure or _request.headers.get("X-Forwarded-Proto") == "https"
        if is_https:
            response.headers["Strict-Transport-Security"] = (
                "max-age=31536000; includeSubDomains"
            )
        return response

    @app.errorhandler(500)
    def internal_error(e):
        return {"error": "Erro interno do servidor"}, 500

    from routes.auth import auth_bp
    from routes.lookup import lookup_bp
    from routes.receiving import receiving_bp
    from routes.putaway import putaway_bp
    from routes.picking import picking_bp
    from routes.packing import packing_bp
    from routes.shipping import shipping_bp
    from routes.inventory import inventory_bp
    from routes.transfers import transfers_bp
    from routes.admin import admin_bp
    from routes.warehouses import warehouses_bp
    from routes.polling import polling_bp
    from routes.snapshot import snapshot_bp
    from routes.inbound import inbound_bp
    from routes.dashboard import dashboard_bp
    from routes.dockd import dockd_bp
    from routes.pos import pos_bp
    from routes.sea import sea_bp

    app.register_blueprint(auth_bp, url_prefix="/api/auth")
    app.register_blueprint(lookup_bp, url_prefix="/api/lookup")
    app.register_blueprint(receiving_bp, url_prefix="/api/receiving")
    app.register_blueprint(putaway_bp, url_prefix="/api/putaway")
    app.register_blueprint(picking_bp, url_prefix="/api/picking")
    app.register_blueprint(packing_bp, url_prefix="/api/packing")
    app.register_blueprint(shipping_bp, url_prefix="/api/shipping")
    app.register_blueprint(inventory_bp, url_prefix="/api/inventory")
    app.register_blueprint(transfers_bp, url_prefix="/api/transfers")
    app.register_blueprint(admin_bp, url_prefix="/api/admin")
    app.register_blueprint(warehouses_bp, url_prefix="/api/warehouses")
    app.register_blueprint(sea_bp, url_prefix="/api/sea")
    app.register_blueprint(polling_bp, url_prefix="/api/v1/events")
    app.register_blueprint(snapshot_bp, url_prefix="/api/v1/snapshot")
    app.register_blueprint(inbound_bp, url_prefix="/api/v1/inbound")
    app.register_blueprint(dashboard_bp, url_prefix="/api/v1/dashboard")
    app.register_blueprint(dockd_bp, url_prefix="/api/v1/dockd")
    app.register_blueprint(pos_bp, url_prefix="/api/v1/pos")

    import connectors.example  # noqa: F401

    import services.events_schema_registry  # noqa: F401

    @app.route("/api/health")
    def health():
        return {"status": "ok", "service": "sea"}

    from middleware.auth_middleware import require_auth as _require_auth
    from middleware.auth_middleware import require_role as _require_role
    from flask import jsonify as _jsonify

    @app.route("/api/admin/system-info", methods=["GET"])
    @_require_auth
    @_require_role("ADMIN")
    def system_info():
        from version import __version__ as _code_version
        return _jsonify(
            {
                "proxy_fix_active": app.config.get(
                    "PROXY_FIX_ACTIVE", False
                ),
                "version": _code_version,
            }
        )

    from services.rate_limit import limiter as _limiter

    @app.route("/api/csp-report", methods=["POST"])
    @_limiter.limit("60 per minute")
    def csp_report():
        import json as _json
        raw = request.get_data(as_text=True) or ""
        try:
            parsed = _json.loads(raw) if raw else {}
        except ValueError:
            parsed = {"raw_body_truncated": raw[:500]}
        logger.warning(
            "csp_violation remote=%s ua=%s report=%s",
            request.remote_addr or "unknown",
            request.headers.get("User-Agent", "")[:200],
            _json.dumps(parsed)[:2000],
        )
        return ("", 204)

    return app


if __name__ == "__main__":
    app = create_app()
    port = int(os.getenv("FLASK_PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
