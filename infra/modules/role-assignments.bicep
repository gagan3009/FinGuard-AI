metadata name = 'Role assignments'
metadata description = 'Every role the application identity holds on resources that this template creates, in one file so a reviewer can audit the grants. Each role is the narrowest built-in role that does the job and is scoped to a single resource, never to the resource group or the subscription. Compiles with az bicep build. Not deployed to any subscription.'

@description('Object (principal) ID of the application identity.')
param principalId string

@description('Name of the container registry.')
param registryName string

@description('Name of the Azure AI Search service. Empty when Search is not deployed, which skips its role assignment.')
param searchName string

@description('Name of the Cosmos DB account.')
param cosmosAccountName string

@description('Name of the audit data collection rule.')
param dataCollectionRuleName string

@description('Name of the Log Analytics workspace.')
param workspaceName string

@description('Name of the Application Insights component.')
param appInsightsName string

@description('Grant Monitoring Metrics Publisher on Application Insights. Needed when the component rejects unauthenticated telemetry.')
param grantAppInsightsPublisher bool

// Built-in role definition IDs, checked against the Azure built-in roles reference.
var roles = {
  acrPull: '7f951dda-4ed3-4680-a7ca-43fe172d538d'
  searchIndexDataReader: '1407120a-92aa-4202-b7e9-c0e197c71c8f'
  monitoringMetricsPublisher: '3913510d-42f4-4e42-8a64-420c390055eb'
  logAnalyticsReader: '73c42c96-874c-492b-b04d-ab87d138a893'
}

// Cosmos DB data-plane role: built in to every account, not an Azure RBAC role.
var cosmosDataContributorRoleId = '00000000-0000-0000-0000-000000000002'

resource registry 'Microsoft.ContainerRegistry/registries@2025-04-01' existing = {
  name: registryName
}

resource search 'Microsoft.Search/searchServices@2025-05-01' existing = if (!empty(searchName)) {
  name: searchName
}

resource cosmos 'Microsoft.DocumentDB/databaseAccounts@2024-11-15' existing = {
  name: cosmosAccountName
}

resource rule 'Microsoft.Insights/dataCollectionRules@2023-03-11' existing = {
  name: dataCollectionRuleName
}

resource workspace 'Microsoft.OperationalInsights/workspaces@2023-09-01' existing = {
  name: workspaceName
}

resource appInsights 'Microsoft.Insights/components@2020-02-02' existing = {
  name: appInsightsName
}

// Pull the application image.
resource registryPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(registry.id, principalId, roles.acrPull)
  scope: registry
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.acrPull)
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}

// Query the policy index. Creating or filling the index needs more and is done by a person.
resource searchRead 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(searchName)) {
  name: guid(search.id, principalId, roles.searchIndexDataReader)
  scope: search
  properties: {
    roleDefinitionId: subscriptionResourceId(
      'Microsoft.Authorization/roleDefinitions',
      roles.searchIndexDataReader
    )
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}

// Read and write case documents through Cosmos DB data-plane RBAC. The scope is the account;
// narrowing it to the database or the container is possible and listed in the deployment guide.
resource cosmosData 'Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments@2024-11-15' = {
  parent: cosmos
  name: guid(cosmos.id, principalId, cosmosDataContributorRoleId)
  properties: {
    roleDefinitionId: '${cosmos.id}/sqlRoleDefinitions/${cosmosDataContributorRoleId}'
    principalId: principalId
    scope: cosmos.id
  }
}

// Send audit events through the Logs Ingestion API to this rule only.
resource auditIngest 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(rule.id, principalId, roles.monitoringMetricsPublisher)
  scope: rule
  properties: {
    roleDefinitionId: subscriptionResourceId(
      'Microsoft.Authorization/roleDefinitions',
      roles.monitoringMetricsPublisher
    )
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}

// Read the audit table back to verify the hash chain. Log Analytics Reader is the narrowest
// built-in role that can run queries; it can read every table in the workspace.
resource auditRead 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(workspace.id, principalId, roles.logAnalyticsReader)
  scope: workspace
  properties: {
    roleDefinitionId: subscriptionResourceId(
      'Microsoft.Authorization/roleDefinitions',
      roles.logAnalyticsReader
    )
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}

// Send telemetry to Application Insights with Entra ID instead of the instrumentation key.
resource telemetryPublish 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (grantAppInsightsPublisher) {
  name: guid(appInsights.id, principalId, roles.monitoringMetricsPublisher)
  scope: appInsights
  properties: {
    roleDefinitionId: subscriptionResourceId(
      'Microsoft.Authorization/roleDefinitions',
      roles.monitoringMetricsPublisher
    )
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}
