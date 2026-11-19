# infra — provisionamento AWS

## O que é criado

| Recurso | Detalhe | Custo/mês |
|---|---|---|
| VPC `10.20.0.0/16` + 1 subnet pública + IGW | sem NAT Gateway (que custaria US$ 32) | 0 |
| S3 Gateway Endpoint | backup sem passar pela internet | 0 |
| Security group | 80/tcp, 443/tcp, 443/udp abertos; 22 só de `admin_cidrs` (vazio por padrão) | 0 |
| EC2 t4g.small, Ubuntu 24.04 ARM | IMDSv2 com hop limit 1, `cpu_credits=standard` | 12,26 |
| EBS gp3 20 GiB criptografado | 3000 IOPS e 125 MB/s (baseline sem custo extra) | 1,60 |
| Elastic IP | IPv4 público é cobrado desde 2024 | 3,65 |
| S3 de backups | SSE-S3, versionado, bloqueio público, só TLS, expira em 14 dias | ~0,05 |
| IAM role + instance profile | S3 put/get em `postgres/*`, SSM params `/condofacil/*`, Session Manager | 0 |
| SSM Parameter Store | token DuckDNS e segredos das apps (standard tier) | 0 |
| Route 53 (opcional) | registros A `admin`, `crm`, `grafana` | (0,50 da zona) |

## Uso

```bash
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars
tofu init
tofu plan
tofu apply
tofu output
```

O repositório precisa ser acessível pela instância via HTTPS. Para repositório privado, use um *deploy token* na URL (`https://<token>@github.com/...`), lembrando que ele fica no user_data, ou faça `rsync` do diretório e rode `scripts/deploy.sh` manualmente.

## Bootstrap (`bootstrap/bootstrap.sh.tftpl`)

Passos, todos idempotentes:

1. Configura o fuso America/Sao_Paulo, cria 2 GiB de swap e define `swappiness=10`.
2. Instala o Docker CE com o plugin compose (repositório oficial), a rotação de logs e o AWS CLI v2.
3. Faz `git clone` em `/opt/condofacil`.
4. Gera os segredos (ou reaproveita os que já estão no SSM) e escreve `deploy/.env` com modo 600.
5. Configura o DuckDNS (cron a cada 10 min) quando não há Route 53.
6. Instala o cron de backup às 03:15.
7. Roda `scripts/deploy.sh`.

O log fica em `/var/log/condofacil-bootstrap.log`. Para repetir: `sudo bash /var/lib/cloud/instance/user-data.txt`.

## Backup e restore

O backup roda diariamente às 03:15: `pg_dump -Fc` de `condoadmin`, `crm` e `analytics`, mais `pg_dumpall --globals-only`, em `s3://<bucket>/postgres/AAAA/MM/DD/`. O dump vai direto para o S3, sem ocupar disco local. Um arquivo com menos de 1 KB conta como falha.

Restore de um banco:

```bash
aws s3 ls s3://<bucket>/postgres/2026/11/19/
aws s3 cp s3://<bucket>/postgres/2026/11/19/condoadmin-20261119T031500.dump /tmp/
docker compose -f deploy/docker-compose.yml --env-file deploy/.env stop condoadmin outbox-relay
docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec -T postgres \
  pg_restore -U postgres -d condoadmin --clean --if-exists --no-owner --role=postgres < /tmp/condoadmin-*.dump
```

Para uma instância nova, os papéis são recriados pelo `deploy/postgres/init` com as senhas do SSM. Os globals servem só de referência, porque são exportados `--no-role-passwords`.

## Por que OpenTofu

O Terraform passou a ser BSL na versão 1.6. O OpenTofu é o fork MPL-2.0 da Linux Foundation, e este código funciona nos dois.
