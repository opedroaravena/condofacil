variable "project" {
  description = "Prefixo de nomes de recursos."
  type        = string
  default     = "condofacil"
}

variable "aws_region" {
  description = "us-east-1 é ~35% mais barata que sa-east-1 para este perfil (ver infra/README.md)."
  type        = string
  default     = "us-east-1"
}

variable "instance_type" {
  description = "t4g.small (ARM/Graviton, 2 vCPU, 2 GiB). t3.small se precisar de x86."
  type        = string
  default     = "t4g.small"
}

variable "root_volume_gb" {
  description = "EBS gp3 raiz (SO + Docker + volumes). 20 GiB cabe 12 meses de dados + 7 dias de telemetria."
  type        = number
  default     = 20
}

variable "admin_cidrs" {
  description = "CIDRs com acesso SSH (ex.: [\"200.100.50.25/32\"]). Vazio = SSH fechado, use SSM."
  type        = list(string)
  default     = []
}

variable "ssh_public_key" {
  description = "Chave pública SSH opcional. Vazio = sem key pair (acesso só via SSM Session Manager)."
  type        = string
  default     = ""
}

variable "repo_url" {
  description = "URL HTTPS do repositório Git clonado no bootstrap."
  type        = string
}

variable "repo_ref" {
  description = "Branch ou tag implantada."
  type        = string
  default     = "main"
}

variable "base_domain" {
  description = "Domínio base. Ex.: condofacil.duckdns.org → admin./crm./grafana. como subdomínios."
  type        = string
}

variable "duckdns_token" {
  description = "Token do DuckDNS. Vazio se usar Route 53."
  type        = string
  default     = ""
  sensitive   = true
}

variable "route53_zone_id" {
  description = "Hosted zone existente. Se preenchido, cria registros A em vez de usar DuckDNS."
  type        = string
  default     = ""
}

variable "acme_email" {
  description = "E-mail para avisos do Let's Encrypt."
  type        = string
}

variable "backup_retention_days" {
  description = "Dias de retenção dos dumps no S3."
  type        = number
  default     = 14
}

variable "cpu_credits" {
  description = "'standard' evita cobrança extra de CPU burst (t4g 'unlimited' cobra acima do baseline)."
  type        = string
  default     = "standard"
}
