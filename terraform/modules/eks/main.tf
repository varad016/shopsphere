resource "aws_eks_cluster" "name" {
     name     = "${var.project_name}-eks"
  role_arn = aws_iam_role.eks_cluster.arn
  version  = var.kubernetes_version

  vpc_config {
    subnet_ids              = var.private_subnet_ids
    endpoint_private_access = true
    endpoint_public_access  = true
    public_access_cidrs     = var.cluster_public_access_cidrs
  }

  access_config {
    authentication_mode                         = "API"
    bootstrap_cluster_creator_admin_permissions = true
  }

  enabled_cluster_log_types = [
    "api",
    "audit",
    "authenticator",
    "controllerManager",
    "scheduler"
  ]


  tags = {
    Name = "${var.project_name}-eks"
  }

  depends_on = [
    aws_iam_role_policy_attachment.eks_cluster_policy
  ]
}

module "eks" {
  source = "./modules/eks"

  project_name                = var.project_name
  kubernetes_version          = var.kubernetes_version
  private_subnet_ids          = module.vpc.private_subnet_ids
  cluster_public_access_cidrs  = var.cluster_public_access_cidrs

  depends_on = [module.vpc]
}