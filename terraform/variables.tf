variable "project_name" {
  description = "Name of the project"
  type        = string
}

variable "vpc_cidr" {
  description = "VPC CIDR block"
  type        = string
}

variable "availability_zones" {
  description = "Availability zones"
  type        = list(string)
}

variable "public_subnet_cidrs" {
  description = "Public subnet CIDR blocks"
  type        = list(string)
}

variable "private_subnet_cidrs" {
  description = "Private application subnet CIDR blocks"
  type        = list(string)
}

variable "database_subnet_cidrs" {
  description = "Private database subnet CIDR blocks"
  type        = list(string)
}

variable "kubernetes_version" {
  description = "EKS Kubernetes version"
  type        = string
}

variable "cluster_public_access_cidrs" {
  description = "Allowed public IP ranges for EKS API access"
  type        = list(string)
}

variable "redis_auth_token" {
  description = "Redis authentication token"
  type        = string
  sensitive   = true
  ephemeral   = true
}

variable "redis_auth_token_version" {
  description = "Redis authentication token version"
  type        = number
  default     = 1
}

variable "admin_cidr" {
  description = "Administrator public IP in CIDR format"
  type        = string
}

variable "ssh_public_key_path" {
  description = "Path to SSH public key"
  type        = string
}

variable "jenkins_ami_id" {
  description = "Pinned Amazon Linux 2023 x86_64 AMI ID for Jenkins EC2 in ap-south-1"
  type        = string
}

variable "rds_final_snapshot_identifier" {
  description = "Final RDS snapshot identifier (must be unique for each subsequent teardown cycle)"
  type        = string
  default     = "shopsphere-postgres-final"
}