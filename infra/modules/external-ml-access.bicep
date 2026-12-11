metadata name = 'Machine Learning endpoint access'
metadata description = 'Gives the application identity the AzureML Data Scientist role on one existing online endpoint that this template does not create. Deploy it at the scope of the resource group that holds the workspace. Compiles with az bicep build. Not deployed to any subscription.'

@description('Name of the existing Azure Machine Learning workspace.')
param workspaceName string

@description('Name of the existing online endpoint.')
param endpointName string

@description('Object (principal) ID of the application identity.')
param principalId string

// AzureML Data Scientist is the built-in role that includes the score action of an online
// endpoint. It is broad inside a workspace, so it is scoped to the single endpoint here.
var azureMlDataScientistRoleId = 'f6c7c914-8db3-469d-8ca1-694a8f32e121'

resource workspace 'Microsoft.MachineLearningServices/workspaces@2025-06-01' existing = {
  name: workspaceName
}

resource endpoint 'Microsoft.MachineLearningServices/workspaces/onlineEndpoints@2025-06-01' existing = {
  parent: workspace
  name: endpointName
}

resource score 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(endpoint.id, principalId, azureMlDataScientistRoleId)
  scope: endpoint
  properties: {
    roleDefinitionId: subscriptionResourceId(
      'Microsoft.Authorization/roleDefinitions',
      azureMlDataScientistRoleId
    )
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}
