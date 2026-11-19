output "public_ip" {
  value = aws_eip.app.public_ip
}

output "urls" {
  value = {
    condoadmin = "https://admin.${var.base_domain}"
    crm        = "https://crm.${var.base_domain}"
    crm_docs   = "https://crm.${var.base_domain}/docs"
    grafana    = "https://grafana.${var.base_domain}"
  }
}

output "ssm_session" {
  value = "aws ssm start-session --region ${var.aws_region} --target ${aws_instance.app.id}"
}

output "ssh" {
  value = var.ssh_public_key != "" ? "ssh ubuntu@${aws_eip.app.public_ip}" : "SSH desabilitado (use ssm_session)"
}

output "backup_bucket" {
  value = aws_s3_bucket.backups.bucket
}

output "bootstrap_log" {
  value = "sudo tail -f /var/log/condofacil-bootstrap.log"
}
