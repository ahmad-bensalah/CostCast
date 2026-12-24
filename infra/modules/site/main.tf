terraform {
  required_providers {
    azurerm = { source = "hashicorp/azurerm" }
  }
}

locals {
  # site and env always come from the inputs, so they cannot drift from the names
  tags = merge(var.tags, { site = var.site, env = var.env, managed_by = "opentofu" })
  name = replace("${var.site}${var.env}", "-", "")
}

resource "azurerm_resource_group" "this" {
  name     = "rg-${var.site}-${var.env}"
  location = var.location
  tags     = local.tags
}

resource "azurerm_storage_account" "data" {
  name                            = "st${local.name}cc"
  resource_group_name             = azurerm_resource_group.this.name
  location                        = azurerm_resource_group.this.location
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  min_tls_version                 = "TLS1_2"
  allow_nested_items_to_be_public = false
  tags                            = local.tags
}

# The finding that `costcast savings` reports as no_lifecycle_rule, fixed at the source
resource "azurerm_storage_management_policy" "data" {
  storage_account_id = azurerm_storage_account.data.id
  rule {
    name    = "cool-then-delete"
    enabled = true
    filters { blob_types = ["blockBlob"] }
    actions {
      base_blob {
        tier_to_cool_after_days_since_modification_greater_than = var.cool_after_days
        delete_after_days_since_modification_greater_than       = 365
      }
      snapshot { delete_after_days_since_creation_greater_than = 90 }
    }
  }
}

resource "azurerm_consumption_budget_resource_group" "monthly" {
  count             = length(var.budget_emails) > 0 ? 1 : 0
  name              = "budget-${var.site}-${var.env}"
  resource_group_id = azurerm_resource_group.this.id
  amount            = var.monthly_budget
  time_grain        = "Monthly"
  time_period { start_date = "2026-01-01T00:00:00Z" }
  notification {
    enabled        = true
    threshold      = 80
    operator       = "GreaterThan"
    threshold_type = "Forecasted"
    contact_emails = var.budget_emails
  }
}
