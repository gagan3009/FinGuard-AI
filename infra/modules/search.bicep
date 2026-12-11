metadata name = 'Azure AI Search'
metadata description = 'Azure AI Search service for the policy passages. API keys are disabled, so only Microsoft Entra ID roles can query or manage it. The index itself is a data-plane object that Bicep does not create. Compiles with az bicep build. Not deployed to any subscription.'

@description('Name of the search service. Lower case, 2 to 60 characters.')
param name string

@description('Azure region.')
param location string

@description('Resource tags.')
param tags object

@description('Pricing tier. Basic is enough for the policy passages of the proof of concept. Free does not support Entra role-based access.')
@allowed([
  'basic'
  'standard'
])
param sku string = 'basic'

@description('Public network access. Disabled needs a private endpoint that this template does not create.')
@allowed([
  'Enabled'
  'Disabled'
])
param publicNetworkAccess string

resource search 'Microsoft.Search/searchServices@2025-05-01' = {
  name: name
  location: location
  tags: tags
  sku: {
    name: sku
  }
  properties: {
    replicaCount: 1
    partitionCount: 1
    hostingMode: 'Default'
    publicNetworkAccess: publicNetworkAccess
    // Entra ID only. authOptions must stay unset: setting it would re-enable API keys.
    disableLocalAuth: true
    // The adapter uses plain keyword search; the semantic ranker is billed separately.
    semanticSearch: 'disabled'
  }
}

@description('Name of the search service.')
output name string = search.name

@description('HTTPS endpoint of the search service.')
output endpoint string = search.properties.endpoint
