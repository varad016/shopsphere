variable "project_name" {
  description = "Name of the project"
  type        = string
}

variable "service_names" {
  description = "Names of services requiring ECR repositories"
  type        = set(string)
}