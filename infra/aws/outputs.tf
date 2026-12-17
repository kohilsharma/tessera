output "instance_id" {
  description = "Use this instance with SSM Session Manager."
  value       = aws_instance.preview.id
}

output "backup_bucket" {
  value = aws_s3_bucket.backups.id
}

output "region" {
  value = local.region
}
