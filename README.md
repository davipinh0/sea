# SEA - Sistema de Entrada e Armazenamento

Sistema de recebimento, armazenamento e retirada de materiais, com áreas próprias (Sala de EPI, Ferramentaria).

## Partes

| Pasta | O que é |
|---|---|
| `api/` | API em Flask, com Celery para tarefas em segundo plano |
| `admin/` | Painel web em React (Vite) |
| `mobile/` | App Android em Expo React Native |
| `db/` | `schema.sql`, migrações e seeds do PostgreSQL |
| `deploy/azure/` | Scripts de servidor, deploy, backup e configuração |

Serviços: PostgreSQL, Redis, API, Celery, painel e Caddy (HTTPS).

## Rodar localmente

```sh
docker compose up -d --build
```

As variáveis ficam no `.env` (modelo em `.env.example`).

## Produção

```sh
sh deploy/azure/deploy.sh <servidor>
ssh <servidor> 'sh /opt/sea/deploy/azure/backup.sh'
```

O deploy envia o commit atual (`HEAD`), recompila os containers e reaplica as migrações a partir da 082. Faça o backup antes de cada deploy.

## Configurações no servidor

Rode no servidor, em `/opt/sea`. Os scripts pedem os dados e gravam no `.env`:

- `deploy/azure/configure-smtp.sh`: envio de e-mails
- `deploy/azure/configure-sap.sh`: APIs de manutenção do SAP (endereço e chave)
- `deploy/azure/configure-ad.sh`: login pelo Active Directory

## App Android

```sh
sh ../build-apk-linux.sh
```
