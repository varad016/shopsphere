variable "project_name" {
  description = "Name of the project"
  type        = string
}

variable "cluster_name" {
  description = "Name of the EKS cluster"
  type        = string
}

variable "cluster_arn" {
  description = "ARN of the EKS cluster"
  type        = string
}

variable "sqs_queue_arn" {
  description = "ARN of the SQS order queue"
  type        = string
}

variable "vpc_id" {
  description = "ID of the VPC"
  type        = string
}

variable "private_subnet_ids" {
  description = "IDs of private application subnets"
  type        = list(string)
}

variable "private_subnet_cidrs" {
  description = "CIDR blocks of private application subnets"
  type        = list(string)
}