variable "site" {
  type    = string
  default = "site-01"
}

variable "env" {
  type    = string
  default = "dev"
  validation {
    condition     = contains(["prod", "staging", "dev"], var.env)
    error_message = "env must be prod, staging or dev."
  }
}

variable "location" {
  type    = string
  default = "francecentral"
}

variable "owner" {
  type        = string
  description = "Owner tag: the person or team alias that answers for this spend."
  default     = "platform-team"
  validation {
    condition     = length(trimspace(var.owner)) > 0
    error_message = "owner must not be empty: every resource needs an owner tag."
  }
}

variable "cost_center" {
  type    = string
  default = "cc-1001"
}

variable "monthly_budget" {
  type    = number
  default = 20
}

variable "budget_emails" {
  type    = list(string)
  default = []
}
