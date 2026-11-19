# Compatível com OpenTofu >= 1.6 (MPL-2.0, recomendado: 100% open source) e
# Terraform >= 1.6 (BSL desde a 1.6). Comandos: `tofu init/plan/apply`.
terraform {
  required_version = ">= 1.6.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.70"
    }
  }

  # Estado local por padrão (projeto de uma pessoa). Para equipe, use backend S3
  # com lock nativo (use_lockfile), sem DynamoDB:
  # backend "s3" {
  #   bucket       = "meu-bucket-de-estado"
  #   key          = "condofacil/terraform.tfstate"
  #   region       = "us-east-1"
  #   use_lockfile = true
  # }
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project   = var.project
      ManagedBy = "opentofu"
    }
  }
}
