output "order_role_arn" {
  description = "IAM role ARN for order service"
  value       = aws_iam_role.order.arn
}

output "notification_role_arn" {
  description = "IAM role ARN for notification worker"
  value       = aws_iam_role.notification.arn
}