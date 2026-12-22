#Current AWS Region
data "aws_region" "current" {}

#Security Group for EKS Auth Endpoint
resource "aws_security_group" "eks_auth_sg" {
  name        = "${var.project_name}-eks-auth-sg"
  description = "Allow HTTPS from private application subnets"
  vpc_id      = var.vpc_id

  ingress {
    description = "HTTPS from application subnets"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = var.private_subnet_cidrs
  }

  tags = {
    Name = "${var.project_name}-eks-auth-sg"
  }
}

#EKS Auth VPC Endpoint
resource "aws_vpc_endpoint" "eks_auth" {
  vpc_id              = var.vpc_id
  service_name        = "com.amazonaws.${data.aws_region.current.region}.eks-auth"
  vpc_endpoint_type   = "Interface"
  subnet_ids          = var.private_subnet_ids
  security_group_ids  = [aws_security_group.eks_auth_sg.id]
  private_dns_enabled = true

  tags = {
    Name = "${var.project_name}-eks-auth-endpoint"
  }
}