metadata name = 'Managed identity'
metadata description = 'User-assigned managed identity. The container app uses it for every service-to-service call, so the deployment holds no keys, passwords or connection secrets for those services. Compiles with az bicep build. Not deployed to any subscription.'

@description('Name of the managed identity.')
param name string

@description('Azure region.')
param location string

@description('Resource tags.')
param tags object

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: name
  location: location
  tags: tags
}

@description('Resource ID of the identity.')
output id string = identity.id

@description('Client ID. The app receives it as AZURE_CLIENT_ID so DefaultAzureCredential selects this identity.')
output clientId string = identity.properties.clientId

@description('Object (principal) ID. Every role assignment targets it.')
output principalId string = identity.properties.principalId
