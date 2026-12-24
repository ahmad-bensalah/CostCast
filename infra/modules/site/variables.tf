variable "site" {
  type = string
  validation {
    condition     = can(regex("^site-[0-9]{2}$", var.site))
    error_message = "site must look like site-01."
  }
}

variable "env" {
  type = string
  validation {
    condition     = contains(["prod", "staging", "dev"], var.env)
    error_message = "env must be prod, staging or dev."
  }
}

variable "location" {
  type = string
}

variable "tags" {
  type        = map(string)
  description = "Must hold owner, team and cost_center; site and env are added from the inputs."
  validation {
    condition     = alltrue([for k in ["owner", "team", "cost_center"] : try(length(trimspace(var.tags[k])) > 0, false)])
    error_message = "tags must set non-empty owner, team and cost_center."
  }
  validation {
    condition     = try(contains(["platform", "data", "app"], var.tags["team"]), false)
    error_message = "tags.team must be platform, data or app."
  }
}

variable "monthly_budget" {
  type = number
  validation {
    condition     = var.monthly_budget > 0
    error_message = "monthly_budget must be positive."
  }
}

variable "budget_emails" {
  type    = list(string)
  default = []
}

variable "cool_after_days" {
  type    = number
  default = 30
}
