variable "root_volume_gb" {
  description = "Root volume GiB, including the restore peak and restic cache."
  type        = number
  default     = 30

  validation {
    condition     = var.root_volume_gb > 0 && floor(var.root_volume_gb) == var.root_volume_gb
    error_message = "root_volume_gb must be a positive whole number of GiB."
  }
}

variable "availability_zone" {
  description = "Zone of the instance. Its region must hold the parameters. Changing it replaces the instance and its disk."
  type        = string
  default     = "ap-south-2a"

  validation {
    condition     = can(regex("^[a-z]+(-[a-z]+)+-[0-9]+[a-z]$", var.availability_zone))
    error_message = "availability_zone must be a zone such as ap-south-2a, not a region."
  }
}

variable "monthly_budget_usd" {
  description = "Monthly account cost alert limit; set privately in terraform.tfvars."
  type        = number
  default     = null
  sensitive   = true

  validation {
    condition     = var.monthly_budget_usd == null ? true : var.monthly_budget_usd > 0
    error_message = "monthly_budget_usd must be positive."
  }
}

variable "alert_email" {
  description = "Cost alert recipient; set privately in terraform.tfvars."
  type        = string
  default     = null
  sensitive   = true

  validation {
    condition     = var.alert_email == null ? true : can(regex("^[^[:space:]@]+@[^[:space:]@]+\\.[^[:space:]@]+$", var.alert_email))
    error_message = "alert_email must be an email address."
  }
}

variable "enable_budget" {
  description = "Disable only for LocalStack, which may not emulate Budgets."
  type        = bool
  default     = true
}
