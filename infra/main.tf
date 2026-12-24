# One site's footprint: a resource group, a storage account with a lifecycle rule and a monthly budget
# alert. Every resource gets the required tags from the module; the plan fails without them.

module "site" {
  source = "./modules/site"

  site           = var.site
  env            = var.env
  location       = var.location
  monthly_budget = var.monthly_budget
  budget_emails  = var.budget_emails
  tags = {
    owner       = var.owner
    team        = "platform"
    cost_center = var.cost_center
  }
}

output "resource_group" { value = module.site.resource_group }
output "required_tags" { value = module.site.tags }
