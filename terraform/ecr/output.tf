output "repository_urls" {
  description = "ECR repository URLs for all services"

  value = {
    for name, repo in aws_ecr_repository.main :
    name => repo.repository_url
  }
}

output "repository_arns" {
  description = "ECR repository ARNs for all services"

  value = {
    for name, repo in aws_ecr_repository.main :
    name => repo.arn
  }
}