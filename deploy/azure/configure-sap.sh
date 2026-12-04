#!/bin/sh
set -eu
cd /opt/sea
COMPOSE="docker compose -f docker-compose.yml -f deploy/azure/docker-compose.azure.yml"

ask() { printf '%s [%s]: ' "$1" "$2" >&2; read -r v; echo "${v:-$2}"; }
secret() { printf '%s (não aparece ao digitar): ' "$1" >&2; stty -echo; read -r v; stty echo; echo >&2; echo "$v"; }

BASE=$(ask "Endereço do SAP ou do gateway (https://...)" "https://sandbox.api.sap.com/s4hanacloud")
case "$BASE" in https://*) ;; *) echo "O endereço precisa começar com https://" >&2; exit 1;; esac
AUTH=$(ask "Autenticação (apikey, basic ou oauth)" "apikey")
CLIENT=$(ask "Mandante sap-client (vazio se não houver)" "")
API_KEY= ; USER_NAME= ; PASSWORD= ; TOKEN_URL= ; CLIENT_ID= ; CLIENT_SECRET=
case "$AUTH" in
  apikey) API_KEY=$(secret "Chave da API (APIKey)") ;;
  basic) USER_NAME=$(ask "Usuário de comunicação" ""); PASSWORD=$(secret "Senha") ;;
  oauth) TOKEN_URL=$(ask "URL do token OAuth" ""); CLIENT_ID=$(ask "Client ID" "")
         CLIENT_SECRET=$(secret "Client secret") ;;
  *) echo "Autenticação inválida: $AUTH" >&2; exit 1 ;;
esac
for v in "$BASE" "$CLIENT" "$API_KEY" "$USER_NAME" "$PASSWORD" "$TOKEN_URL" "$CLIENT_ID" "$CLIENT_SECRET"; do
  case "$v" in *"'"*) echo "Os valores não podem conter aspas simples." >&2; exit 1;; esac
done

umask 077
grep -v '^SEA_SAP_' .env > .env.novo || true
cat >> .env.novo <<ENV
SEA_SAP_BASE_URL='$BASE'
SEA_SAP_AUTH='$AUTH'
SEA_SAP_CLIENT='$CLIENT'
SEA_SAP_API_KEY='$API_KEY'
SEA_SAP_USER='$USER_NAME'
SEA_SAP_PASSWORD='$PASSWORD'
SEA_SAP_OAUTH_TOKEN_URL='$TOKEN_URL'
SEA_SAP_CLIENT_ID='$CLIENT_ID'
SEA_SAP_CLIENT_SECRET='$CLIENT_SECRET'
ENV
mv .env.novo .env
$COMPOSE up -d api >/dev/null 2>&1
sleep 5

echo "Testando as 7 APIs do SAP..."
docker exec -i sea-api python - <<'PY'
from services import sap_api
s = sap_api.status()
if not s["configurado"]:
    raise SystemExit(f"Não configurado: {s['erro']}")
for x in s["servicos"]:
    print(f"{'OK ' if x['ok'] else 'ERRO'} {x['servico']:<28} {x['ms']:>5} ms  {x['erro'] or ''}")
PY
