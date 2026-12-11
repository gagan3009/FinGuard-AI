metadata name = 'Foundry access'
metadata description = 'Gives the application identity the Foundry User role on an existing Microsoft Foundry account that this template does not create. Deploy it at the scope of the resource group that holds the account. Compiles with az bicep build. Not deployed to any subscription.'

@description('Name of the existing Foundry (Microsoft.CognitiveServices) account.')
param accountName string

@description('Object (principal) ID of the application identity.')
param principalId string

// Foundry User (formerly Azure AI User): reader on the account and the data actions of a
// Foundry project, which cover model calls and agents. Checked against the Azure built-in roles
// reference. It does not allow creating or deleting resources.
var foundryUserRoleId = '53ca6127-db72-4b80-b1b0-d745d6d5456d'

resource account 'Microsoft.CognitiveServices/accounts@2025-06-01' existing = {
  name: accountName
}

resource foundryUser 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(account.id, principalId, foundryUserRoleId)
  scope: account
  properties: {
    roleDefinitionId: subscriptionResourceId(
      'Microsoft.Authorization/roleDefinitions',
      foundryUserRoleId
    )
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}
