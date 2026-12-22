output "state_bucket_name" {
  description = "S3 bucket storing Terraform state"
  value       = aws_s3_bucket.terraform_state.id
}

output "state_bucket_arn" {
  description = "ARN of Terraform state bucket"
  value       = aws_s3_bucket.terraform_state.arn
}