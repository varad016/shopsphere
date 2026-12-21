variable "project_name" {
  description = "Name of the project"
  type        = string
}

variable "visibility_timeout_seconds" {
  description = "SQS message visibility timeout"
  type        = number
  default     = 60
}

variable "max_receive_count" {
  description = "Maximum message receives before moving to DLQ"
  type        = number
  default     = 5
}