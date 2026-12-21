output "queue_url" {
  description = "URL of the order queue"
  value       = aws_sqs_queue.orders.url
}

output "queue_arn" {
  description = "ARN of the order queue"
  value       = aws_sqs_queue.orders.arn
}

output "dlq_url" {
  description = "URL of the dead letter queue"
  value       = aws_sqs_queue.dlq.url
}

output "dlq_arn" {
  description = "ARN of the dead letter queue"
  value       = aws_sqs_queue.dlq.arn
}