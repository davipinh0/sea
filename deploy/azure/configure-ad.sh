#!/bin/sh
set -eu
cd /opt/sea
COMPOSE="docker compose -f docker-compose.yml -f deploy/azure/docker-compose.azure.yml"

ask() { printf '%s [%s]: ' "$1" "$2" >&2; read -r v; echo "${v:-$2}"; }

URL=$(ask "Servidor(es) do AD (ldaps://dc1:636 ou ldap://dc1:389; vários separados por vírgula)" "")
[ -n "$URL" ] || { echo "Informe o servidor." >&2; exit 1; }
STARTTLS=$(ask "Usar StartTLS (true para ldap://)" "false")
DOMAIN=$(ask "Domínio NetBIOS (EMPRESA) ou sufixo UPN (@empresa.com)" "")
BASE_DN=$(ask "Base de busca (DC=empresa,DC=local)" "")
GROUP_DN=$(ask "Grupo exigido para entrar no SEA (DN; vazio = sem grupo)" "")
CA=$(ask "Certificado da AC no container (ex.: /app/certs/ac-empresa.pem; vazio = AC pública)" "")
for v in "$URL" "$STARTTLS" "$DOMAIN" "$BASE_DN" "$GROUP_DN" "$CA"; do
  case "$v" in *"'"*) echo "Os valores não podem conter aspas simples." >&2; exit 1;; esac
done

umask 077
grep -v '^SEA_AD_' .env > .env.novo || true
cat >> .env.novo <<ENV
SEA_AD_URL='$URL'
SEA_AD_STARTTLS='$STARTTLS'
SEA_AD_DOMAIN='$DOMAIN'
SEA_AD_BASE_DN='$BASE_DN'
SEA_AD_GROUP_DN='$GROUP_DN'
SEA_AD_CA_BUNDLE='$CA'
ENV
mv .env.novo .env
$COMPOSE up -d api >/dev/null 2>&1
sleep 5

echo "Testando a conexão cifrada com o AD (sem login)..."
docker exec -i sea-api python - <<'PY'
import ssl
from urllib.parse import urlparse
import ldap3
from services import ad_auth
cfg = ad_auth.config()
tls = ldap3.Tls(validate=ssl.CERT_REQUIRED, version=ssl.PROTOCOL_TLS_CLIENT, ca_certs_file=cfg.ca_bundle)
for url in cfg.servers:
    p = urlparse(url)
    conn = ldap3.Connection(ldap3.Server(p.hostname, port=p.port, use_ssl=p.scheme == "ldaps", tls=tls,
                                         connect_timeout=cfg.timeout, get_info=ldap3.NONE))
    conn.open()
    if cfg.starttls and not conn.start_tls():
        raise SystemExit(f"ERRO {url}: StartTLS recusado")
    print(f"OK {url}: conexão cifrada aberta, certificado aceito")
    conn.unbind()
print("Agora cadastre os usuários em Sistema > Usuários com 'Conta da empresa (AD)'.")
PY
