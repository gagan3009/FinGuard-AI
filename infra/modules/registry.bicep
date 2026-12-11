metadata name = 'Container Registry'
metadata description = 'Azure Container Registry for the application image. The admin user and anonymous pull are off, so every pull and push needs a Microsoft Entra ID identity with a role on the registry. Compiles with az bicep build. Not deployed to any subscription.'

@description('Name of the registry. Alphanumeric only, 5 to 50 characters.')
param name string

@description('Azure region.')
param location string

@description('Resource tags.')
param tags object

@description('Pricing tier. Basic and Standard both support the remote builds that azd uses. Premium features such as private endpoints are not provisioned by this template.')
@allowed([
  'Basic'
  'Standard'
])
param sku string = 'Basic'

resource registry 'Microsoft.ContainerRegistry/registries@2025-04-01' = {
  name: name
  location: location
  tags: tags
  sku: {
    name: sku
  }
  properties: {
    adminUserEnabled: false
    anonymousPullEnabled: false
  }
}

@description('Name of the registry.')
output name string = registry.name

@description('Login server host name, for example myregistry.azurecr.io.')
output loginServer string = registry.properties.loginServer
