#VPC outputs
output "vpc_id" {
  value = module.vpc.vpc_id
}

output "public_subnet_ids" {
  value = module.vpc.public_subnet_ids
}

output "private_subnet_ids" {
  value = module.vpc.private_subnet_ids
}

output "database_subnet_ids" {
  value = module.vpc.database_subnet_ids
}

#EKS outputs
output "cluster_name" {
  value = module.eks.cluster_name
}

output "cluster_endpoint" {
  value = module.eks.cluster_endpoint
}

output "cluster_security_group_id" {
  value = module.eks.cluster_security_group_id
}

#ECR outputs
output "ecr_repository_urls" {
  value = module.ecr.repository_urls
}

#RDS outputs
output "rds_address" {
  value = module.rds.db_address
}

output "rds_port" {
  value = module.rds.db_port
}

output "rds_database_name" {
  value = module.rds.db_name
}

output "rds_master_secret_arn" {
  value = module.rds.master_secret_arn
}

#ElastiCache outputs
output "redis_host" {
  value = module.elasticache.redis_host
}

output "redis_port" {
  value = module.elasticache.redis_port
}

#sqs outputs
output "sqs_queue_url" {
  value = module.sqs.queue_url
}

output "sqs_queue_arn" {
  value = module.sqs.queue_arn
}

output "sqs_dlq_url" {
  value = module.sqs.dlq_url
}

output "sqs_dlq_arn" {
  value = module.sqs.dlq_arn
}

#Jenkins outputs
output "jenkins_public_ip" {
  value = module.jenkins.public_ip
}

output "jenkins_instance_id" {
  value = module.jenkins.instance_id
}

#Secrets Manager outputs
output "secret_arns" {
  value = module.secrets_manager.secret_arns
}

output "external_secrets_role_arn" {
  value = module.secrets_manager.external_secrets_role_arn
}