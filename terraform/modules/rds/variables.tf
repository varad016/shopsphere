variable "project_name" {
  description = "Name of the project"
  type        = string
}

variable "vpc_id" {
  description = "VPC ID for RDS"
  type        = string
}

variable "database_subnet_ids" {
  description = "Private database subnet IDs"
  type        = list(string)
}

variable "eks_security_group_id" {
  description = "EKS security group ID"
  type        = string
}

variable "engine_version" {
  description = "PostgreSQL engine version"
  type        = string
  default     = "16"
}

variable "instance_class" {
  description = "RDS instance class"
  type        = string
  default     = "db.t4g.micro"
}

variable "db_name" {
  description = "Initial PostgreSQL database name"
  type        = string
  default     = "shopsphere"
}

variable "master_username" {
  description = "RDS master username"
  type        = string
  default     = "shopsphere_admin"
}

variable "multi_az" {
  description = "Enable Multi-AZ deployment"
  type        = bool
  default     = false
}

variable "deletion_protection" {
  description = "Enable RDS deletion protection"
  type        = bool
  default     = true
}

variable "final_snapshot_identifier" {
  description = "Final RDS snapshot identifier (must be unique for each subsequent teardown cycle)"
  type        = string
}

variable "backup_retention_period" {
  description = "RDS automated backup retention period in days"
  type        = number
  default     = 1
}