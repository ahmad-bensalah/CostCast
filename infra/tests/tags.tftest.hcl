# Offline: the azurerm provider is mocked, so no Azure credentials are needed.
mock_provider "azurerm" {
  mock_resource "azurerm_resource_group" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-mock" }
  }
  mock_resource "azurerm_storage_account" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-mock/providers/Microsoft.Storage/storageAccounts/stmock" }
  }
}

variables {
  site           = "site-01"
  env            = "dev"
  location       = "francecentral"
  owner          = "platform-team"
  cost_center    = "cc-1001"
  monthly_budget = 20
  budget_emails  = ["finops@example.com"]
}

run "every_resource_gets_the_required_tags" {
  command = plan
  assert {
    condition     = alltrue([for k in ["owner", "team", "cost_center", "site", "env"] : contains(keys(module.site.tags), k)])
    error_message = "a required tag is missing"
  }
  assert {
    condition     = module.site.tags["site"] == "site-01" && module.site.tags["env"] == "dev"
    error_message = "site/env tags must come from the inputs"
  }
}

run "missing_owner_fails" {
  command = plan
  variables { owner = "" }
  expect_failures = [var.owner]
}

run "unknown_env_fails" {
  command = plan
  variables { env = "qa" }
  expect_failures = [var.env]
}
