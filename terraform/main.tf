#VPC module
module "vpc" {
  source = "./modules/vpc"

  project_name          = var.project_name
  vpc_cidr              = var.vpc_cidr
  availability_zones    = var.availability_zones
  public_subnet_cidrs   = var.public_subnet_cidrs
  private_subnet_cidrs  = var.private_subnet_cidrs
  database_subnet_cidrs = var.database_subnet_cidrs
}

#EKS module
module "eks" {
  source = "./modules/eks"

  project_name                = var.project_name
  kubernetes_version          = var.kubernetes_version
  private_subnet_ids          = module.vpc.private_subnet_ids
  cluster_public_access_cidrs = var.cluster_public_access_cidrs

  depends_on = [module.vpc]
}

#ECR module
module "ecr" {
  source = "./modules/ecr"

  project_name = var.project_name

  service_names = [
    "frontend",
    "catalog",
    "order",
    "inventory",
    "notification-worker"
  ]
}

#RDS module
module "rds" {
  source = "./modules/rds"

  project_name              = var.project_name
  vpc_id                    = module.vpc.vpc_id
  database_subnet_ids       = module.vpc.database_subnet_ids
  eks_security_group_id     = module.eks.cluster_security_group_id
  final_snapshot_identifier = var.rds_final_snapshot_identifier
  deletion_protection       = false
}

#ElastiCache module
module "elasticache" {
  source = "./modules/elasticache"

  project_name          = var.project_name
  vpc_id                = module.vpc.vpc_id
  database_subnet_ids   = module.vpc.database_subnet_ids
  eks_security_group_id = module.eks.cluster_security_group_id

  auth_token         = var.redis_auth_token
  auth_token_version = var.redis_auth_token_version
}

#SQS Module
module "sqs" {
  source       = "./modules/sqs"
  project_name = var.project_name
}

#Jenkins Module
module "jenkins" {
  source = "./modules/jenkins"

  project_name        = var.project_name
  vpc_id              = module.vpc.vpc_id
  public_subnet_id    = module.vpc.public_subnet_ids[0]
  ami_id              = var.jenkins_ami_id
  admin_cidr          = var.admin_cidr
  ssh_public_key      = file(pathexpand(var.ssh_public_key_path))
  ecr_repository_arns = values(module.ecr.repository_arns)
}

#Pod Identity Module
module "pod_identity" {
  source = "./modules/pod-identity"

  project_name         = var.project_name
  cluster_name         = module.eks.cluster_name
  cluster_arn          = module.eks.cluster_arn
  sqs_queue_arn        = module.sqs.queue_arn
  vpc_id               = module.vpc.vpc_id
  private_subnet_ids   = module.vpc.private_subnet_ids
  private_subnet_cidrs = var.private_subnet_cidrs

  depends_on = [module.eks]
}

#Secrets Manager Module
module "secrets_manager" {
  source = "./modules/secrets-manager"

  project_name = var.project_name
  cluster_name = module.eks.cluster_name
  cluster_arn  = module.eks.cluster_arn

  depends_on = [module.pod_identity]
}