variable "project_name" {
  description = "Name of the project"
  type        = string
}

variable "vpc_id" {
  description = "ID of the VPC"
  type        = string
}

variable "public_subnet_id" {
  description = "Public subnet for Jenkins EC2"
  type        = string
}

variable "ami_id" {
  description = "Pinned Amazon Linux 2023 x86_64 AMI ID for Jenkins EC2 in ap-south-1"
  type        = string
}

variable "instance_type" {
  description = "Jenkins EC2 instance type"
  type        = string
  default     = "c7i-flex.large"
}

variable "volume_size" {
  description = "Root EBS volume size in GiB"
  type        = number
  default     = 40
}

variable "admin_cidr" {
  description = "Administrator public IPv4 address in CIDR format"
  type        = string

  validation {
    condition = (
      can(cidrnetmask(var.admin_cidr)) &&
      endswith(var.admin_cidr, "/32")
    )
    error_message = "Use a single public IPv4 address with /32."
  }
}

variable "ssh_public_key" {
  description = "SSH public key for Jenkins EC2"
  type        = string
}

variable "ecr_repository_arns" {
  description = "ECR repositories accessible by Jenkins"
  type        = list(string)
}