# Run from infra/modules/site: the module rejects incomplete tags on its own.
mock_provider "azurerm" {
  mock_resource "azurerm_resource_group" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-mock" }
  }
  mock_resource "azurerm_storage_account" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-mock/providers/Microsoft.Storage/storageAccounts/stmock" }
  }
}

variables {
  site           = "site-02"
  env            = "prod"
  location       = "francecentral"
  monthly_budget = 50
  tags           = { owner = "data-team", team = "data", cost_center = "cc-2002" }
}

run "tags_are_merged" {
  command = plan
  assert {
    condition     = azurerm_storage_account.data.tags["site"] == "site-02" && azurerm_storage_account.data.tags["owner"] == "data-team"
    error_message = "the storage account must carry the merged tags"
  }
  assert {
    condition     = length(azurerm_consumption_budget_resource_group.monthly) == 0
    error_message = "no budget without contact emails"
  }
}

run "missing_cost_center_fails" {
  command = plan
  variables { tags = { owner = "data-team", team = "data" } }
  expect_failures = [var.tags]
}

run "unknown_team_fails" {
  command = plan
  variables { tags = { owner = "x", team = "marketing", cost_center = "cc-1" } }
  expect_failures = [var.tags]
}

run "bad_site_name_fails" {
  command = plan
  variables { site = "paris" }
  expect_failures = [var.site]
}
