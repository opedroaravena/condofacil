locals {
  arch = startswith(var.instance_type, "t4g") || can(regex("^[a-z]+[0-9]+g", var.instance_type)) ? "arm64" : "amd64"
}

# Ubuntu 24.04 LTS oficial da Canonical
data "aws_ami" "ubuntu" {
  most_recent = true
  owners      = ["099720109477"]
  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-${local.arch}-server-*"]
  }
  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}

resource "aws_key_pair" "admin" {
  count      = var.ssh_public_key != "" ? 1 : 0
  key_name   = "${var.project}-admin"
  public_key = var.ssh_public_key
}

resource "aws_instance" "app" {
  ami                    = data.aws_ami.ubuntu.id
  instance_type          = var.instance_type
  subnet_id              = aws_subnet.public.id
  vpc_security_group_ids = [aws_security_group.app.id]
  iam_instance_profile   = aws_iam_instance_profile.instance.name
  key_name               = var.ssh_public_key != "" ? aws_key_pair.admin[0].key_name : null

  credit_specification {
    cpu_credits = var.cpu_credits
  }

  # IMDSv2 obrigatório; hop limit 1 impede que containers (1 hop a mais) leiam
  # as credenciais da instância. Só o host (cron de backup) acessa a role.
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  root_block_device {
    volume_type           = "gp3"
    volume_size           = var.root_volume_gb
    iops                  = 3000 # baseline gratuito do gp3
    throughput            = 125  # baseline gratuito do gp3
    encrypted             = true
    delete_on_termination = true
    tags                  = { Name = "${var.project}-root" }
  }

  user_data = templatefile("${path.module}/../bootstrap/bootstrap.sh.tftpl", {
    project     = var.project
    region      = var.aws_region
    repo_url    = var.repo_url
    repo_ref    = var.repo_ref
    base_domain = var.base_domain
    acme_email  = var.acme_email
    bucket      = aws_s3_bucket.backups.bucket
    use_duckdns = var.duckdns_token != "" && var.route53_zone_id == ""
  })
  # Mudar o bootstrap não recria a instância (os dados estão no disco dela).
  user_data_replace_on_change = false

  lifecycle {
    ignore_changes = [ami, user_data]
  }

  tags = { Name = "${var.project}-app" }
}

resource "aws_eip" "app" {
  domain   = "vpc"
  instance = aws_instance.app.id
  tags     = { Name = "${var.project}-eip" }
}

# DNS opcional via Route 53 (US$ 0,50/mês por hosted zone, que você já paga se tem domínio)
resource "aws_route53_record" "app" {
  for_each = var.route53_zone_id != "" ? toset(["admin", "crm", "grafana"]) : toset([])
  zone_id  = var.route53_zone_id
  name     = "${each.key}.${var.base_domain}"
  type     = "A"
  ttl      = 300
  records  = [aws_eip.app.public_ip]
}
