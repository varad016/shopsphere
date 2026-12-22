output "secret_arns" {
  description = "ARNs of application secrets"

  value = {
    for name, secret in aws_secretsmanager_secret.application :
    name => secret.arn
  }
}

output "external_secrets_role_arn" {
  description = "IAM role ARN for External Secrets Operator"
  value       = aws_iam_role.external_secrets.arn
}