terraform {
  required_version = ">= 1.8"
  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.40"
    }
  }
}

# Credentials come from the environment: ARM_SUBSCRIPTION_ID, ARM_TENANT_ID, ARM_CLIENT_ID and
# ARM_USE_OIDC=true in GitHub Actions; `az login` locally. Nothing is stored here.
provider "azurerm" {
  features {}
  resource_provider_registrations = "none"
}
