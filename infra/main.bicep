metadata name = 'FinGuard AI on Azure'
metadata description = 'Resource group scoped deployment of the FinGuard AI case workspace: one container app, Cosmos DB for NoSQL, Azure AI Search, a Log Analytics audit table, Application Insights, Container Registry and the role assignments for one user-assigned managed identity. Compiles with az bicep build. Not deployed to any subscription.'

targetScope = 'resourceGroup'

// ---------------------------------------------------------------------------------------------
// General
// ---------------------------------------------------------------------------------------------

@description('Azure region for every resource. Choose a region where Container Apps, Azure AI Search and Cosmos DB are all available, close to the existing Foundry project and Fabric capacity.')
param location string = resourceGroup().location

@description('Environment label. It is written to the resource tags only. The application environment is set by the profile file configs/azure.yaml, which environment variables cannot change.')
@allowed([
  'sandbox'
  'prod'
])
param environment string = 'sandbox'

@description('Extra resource tags. The workload, dataClassification and environment tags are always set.')
param tags object = {}

// ---------------------------------------------------------------------------------------------
// Network posture
// ---------------------------------------------------------------------------------------------

@description('Public network access for Cosmos DB, Azure AI Search and the data collection endpoint. Enabled is the default because the container app is not VNet-integrated and could not reach private endpoints. Access is Entra ID only either way. Set Disabled only after adding private endpoints and VNet integration, which this template does not provision.')
@allowed([
  'Enabled'
  'Disabled'
])
param publicNetworkAccess string = 'Enabled'

@description('CIDR ranges allowed to reach the container app ingress. An empty list leaves the ingress open to the internet. Use documentation or corporate ranges, for example 203.0.113.0/24.')
param ingressAllowedCidrs array = []

// ---------------------------------------------------------------------------------------------
// Retention
// ---------------------------------------------------------------------------------------------

@description('Default retention in days of the Log Analytics workspace tables.')
@minValue(30)
@maxValue(730)
param workspaceRetentionInDays int = 30

// Audit retention must be set from the institution's record-retention policy, not from this
// default. The defaults suit a synthetic-data sandbox only.
@description('Interactive retention in days of the FinGuardAudit_CL table. Set it from the institution audit retention policy.')
@minValue(4)
@maxValue(730)
param auditRetentionInDays int = 365

@description('Total retention in days of the FinGuardAudit_CL table, including archive. Must not be lower than the interactive retention. Set it from the institution audit retention policy.')
@minValue(4)
@maxValue(4383)
param auditTotalRetentionInDays int = 365

// ---------------------------------------------------------------------------------------------
// Existing services (prerequisites provisioned outside this template)
// ---------------------------------------------------------------------------------------------

@description('Endpoint of the existing Microsoft Foundry project, for example https://ACCOUNT.services.ai.azure.com/api/projects/PROJECT. Needed from phase 3 only; leave empty before then.')
param foundryEndpoint string = ''

@description('Name of the existing model deployment in the Foundry project that the narrative composer calls. Needed from phase 3 only.')
param foundryModelDeployment string = ''

@description('ID of the existing Microsoft Fabric workspace that holds the lakehouse and the graph. Needed from phase 2 only; leave empty before then.')
param fabricWorkspaceId string = ''

@description('ID of the existing Fabric lakehouse with the synthetic Delta tables. Needed from phase 2 only.')
param fabricLakehouseId string = ''

@description('ID of the existing Fabric graph model. Needed from phase 2 only.')
param fabricGraphId string = ''

@description('Scoring URI of the existing Azure Machine Learning online endpoint for the mule risk model. Needed from phase 2 only.')
param mlScoringUri string = ''

@description('Optional name of the Azure Machine Learning deployment that receives the scoring calls. Leave empty to use the endpoint traffic split.')
param mlDeployment string = ''

@description('Optional resource ID of the existing Foundry account, for example /subscriptions/SUB/resourceGroups/RG/providers/Microsoft.CognitiveServices/accounts/NAME. When set, the template assigns the Foundry User role on it to the application identity. The deploying principal needs permission to create role assignments there (Role Based Access Control Administrator or Owner). Leave empty to grant the role yourself.')
param foundryAccountResourceId string = ''

@description('Optional resource ID of the existing online endpoint, for example /subscriptions/SUB/resourceGroups/RG/providers/Microsoft.MachineLearningServices/workspaces/WS/onlineEndpoints/NAME. When set, the template assigns AzureML Data Scientist on that endpoint to the application identity. The deploying principal needs permission to create role assignments there. Leave empty to grant the role yourself.')
param mlEndpointResourceId string = ''

// ---------------------------------------------------------------------------------------------
// Microsoft Entra ID
// ---------------------------------------------------------------------------------------------

@description('Microsoft Entra tenant ID that issues the tokens the API accepts.')
param entraTenantId string = tenant().tenantId

@description('Audience (aud claim) the API requires in access tokens. It must match the value the identity adapter compares, which depends on the token version of the app registration. See docs/deployment/azure-deployment.md.')
@minLength(1)
param entraAudience string

// ---------------------------------------------------------------------------------------------
// Container app
// ---------------------------------------------------------------------------------------------

@description('Set to true when the container app already exists. azd supplies it from SERVICE_APP_RESOURCE_EXISTS so that provisioning keeps the image that azd deploy published instead of resetting it to the placeholder.')
param appExists bool = false

@description('CPU cores of the container. Valid pairs with the memory value are listed in the Container Apps documentation.')
param containerCpu string = '1.0'

@description('Container memory.')
param containerMemory string = '2Gi'

@description('Profile file the app starts with, relative to /app in the image. configs/azure-core.yaml is phase 1 (Azure platform services, local data). configs/azure.yaml is the full Azure profile and needs the Fabric, Azure Machine Learning, AI Search and Foundry settings.')
@allowed([
  'configs/azure-core.yaml'
  'configs/azure.yaml'
])
param profileFile string = 'configs/azure-core.yaml'

@description('Provision Azure AI Search. The phase 1 profile searches policy locally, so the default is false. Set it to true for the phase 2 profile, then publish the index with finguard azure index-policy.')
param deploySearch bool = false

// ---------------------------------------------------------------------------------------------
// Service tiers and capacity (small defaults for a synthetic-data sandbox)
// ---------------------------------------------------------------------------------------------

@description('Container Registry tier. Basic and Standard support the remote builds that azd uses.')
@allowed([
  'Basic'
  'Standard'
])
param registrySku string = 'Basic'

@description('Azure AI Search tier.')
@allowed([
  'basic'
  'standard'
])
param searchSku string = 'basic'

@description('Cosmos DB throughput model of the cases container.')
@allowed([
  'autoscale'
  'manual'
])
param cosmosThroughputMode string = 'autoscale'

@description('Cosmos DB request units per second: the autoscale maximum (at least 1000, multiples of 1000) or the manual rate (at least 400).')
@minValue(400)
@maxValue(100000)
param cosmosThroughput int = 1000

@description('Reject Application Insights telemetry that is not authenticated with Microsoft Entra ID. The telemetry exporter must then pass the managed identity credential. Set to false if it does not.')
param appInsightsLocalAuthDisabled bool = true

// ---------------------------------------------------------------------------------------------
// Names and tags
// ---------------------------------------------------------------------------------------------

var token = toLower(uniqueString(resourceGroup().id))
var resourceTags = union(tags, {
  workload: 'finguard-ai'
  dataClassification: 'synthetic-only'
  environment: environment
})

var names = {
  identity: 'id-finguard-${token}'
  workspace: 'log-finguard-${token}'
  appInsights: 'appi-finguard-${token}'
  dataCollectionEndpoint: 'dce-finguard-${token}'
  dataCollectionRule: 'dcr-finguard-audit-${token}'
  cosmos: 'cosmos-finguard-${token}'
  search: 'srch-finguard-${token}'
  registry: 'acrfinguard${token}'
  containerEnvironment: 'cae-finguard-${token}'
  containerApp: 'ca-finguard-${token}'
}

// Fixed by the architecture: the profile and the audit adapter expect these names.
var cosmosDatabaseName = 'finguard'
var cosmosContainerName = 'cases'
var searchIndexName = 'policy-passages'

// ---------------------------------------------------------------------------------------------
// Identity and monitoring
// ---------------------------------------------------------------------------------------------

module identity 'modules/identity.bicep' = {
  name: 'identity'
  params: {
    name: names.identity
    location: location
    tags: resourceTags
  }
}

module monitoring 'modules/monitoring.bicep' = {
  name: 'monitoring'
  params: {
    workspaceName: names.workspace
    appInsightsName: names.appInsights
    location: location
    tags: resourceTags
    retentionInDays: workspaceRetentionInDays
    localAuthDisabled: appInsightsLocalAuthDisabled
  }
}

// ---------------------------------------------------------------------------------------------
// Audit ingestion: custom table, data collection endpoint and rule
// ---------------------------------------------------------------------------------------------

module auditTable 'modules/audit-table.bicep' = {
  name: 'audit-table'
  params: {
    workspaceName: monitoring.outputs.workspaceName
    retentionInDays: auditRetentionInDays
    totalRetentionInDays: auditTotalRetentionInDays
  }
}

module auditIngestion 'modules/audit-ingestion.bicep' = {
  name: 'audit-ingestion'
  params: {
    endpointName: names.dataCollectionEndpoint
    ruleName: names.dataCollectionRule
    location: location
    tags: resourceTags
    workspaceId: monitoring.outputs.workspaceId
    tableName: auditTable.outputs.tableName
    publicNetworkAccess: publicNetworkAccess
  }
}

// ---------------------------------------------------------------------------------------------
// Data and knowledge services
// ---------------------------------------------------------------------------------------------

module cosmos 'modules/cosmos.bicep' = {
  name: 'cosmos'
  params: {
    accountName: names.cosmos
    location: location
    tags: resourceTags
    databaseName: cosmosDatabaseName
    containerName: cosmosContainerName
    publicNetworkAccess: publicNetworkAccess
    throughputMode: cosmosThroughputMode
    throughput: cosmosThroughput
  }
}

// The index named in searchIndexName is a data-plane object and is not created here. Create it
// with `finguard azure index-policy` after provisioning (docs/deployment/azure-deployment.md).
module search 'modules/search.bicep' = if (deploySearch) {
  name: 'search'
  params: {
    name: names.search
    location: location
    tags: resourceTags
    sku: searchSku
    publicNetworkAccess: publicNetworkAccess
  }
}

// ---------------------------------------------------------------------------------------------
// Registry and container platform
// ---------------------------------------------------------------------------------------------

module registry 'modules/registry.bicep' = {
  name: 'registry'
  params: {
    name: names.registry
    location: location
    tags: resourceTags
    sku: registrySku
  }
}

module containerEnvironment 'modules/container-environment.bicep' = {
  name: 'container-environment'
  params: {
    name: names.containerEnvironment
    location: location
    tags: resourceTags
    workspaceName: monitoring.outputs.workspaceName
  }
}

// ---------------------------------------------------------------------------------------------
// Role assignments for the application identity
// ---------------------------------------------------------------------------------------------

module roleAssignments 'modules/role-assignments.bicep' = {
  name: 'role-assignments'
  params: {
    principalId: identity.outputs.principalId
    registryName: registry.outputs.name
    searchName: deploySearch ? search!.outputs.name : ''
    cosmosAccountName: cosmos.outputs.accountName
    dataCollectionRuleName: auditIngestion.outputs.ruleName
    workspaceName: monitoring.outputs.workspaceName
    appInsightsName: monitoring.outputs.appInsightsName
    grantAppInsightsPublisher: appInsightsLocalAuthDisabled
  }
}

// Existing resources outside this template. The resource IDs are split into the pieces the
// cross-scope deployments need. An empty parameter skips the module. A malformed ID fails the
// deployment.
var foundryParts = split(foundryAccountResourceId, '/')
var foundryPartsValid = length(foundryParts) == 9
var mlParts = split(mlEndpointResourceId, '/')
var mlPartsValid = length(mlParts) == 11

module foundryAccess 'modules/external-foundry-access.bicep' = if (!empty(foundryAccountResourceId)) {
  name: 'foundry-access'
  scope: resourceGroup(
    foundryPartsValid ? foundryParts[2] : subscription().subscriptionId,
    foundryPartsValid ? foundryParts[4] : resourceGroup().name
  )
  params: {
    accountName: foundryPartsValid ? foundryParts[8] : foundryAccountResourceId
    principalId: identity.outputs.principalId
  }
}

module mlAccess 'modules/external-ml-access.bicep' = if (!empty(mlEndpointResourceId)) {
  name: 'ml-endpoint-access'
  scope: resourceGroup(
    mlPartsValid ? mlParts[2] : subscription().subscriptionId,
    mlPartsValid ? mlParts[4] : resourceGroup().name
  )
  params: {
    workspaceName: mlPartsValid ? mlParts[8] : mlEndpointResourceId
    endpointName: mlPartsValid ? mlParts[10] : mlEndpointResourceId
    principalId: identity.outputs.principalId
  }
}

// ---------------------------------------------------------------------------------------------
// Container app
// ---------------------------------------------------------------------------------------------

var placeholderImage = 'mcr.microsoft.com/azuredocs/containerapps-helloworld:latest'

// Once the app exists, keep the image that is running. The lookup is its own module because a
// container app that reads its own image depends on itself, which Azure Resource Manager rejects.
module currentImage 'modules/current-image.bicep' = if (appExists) {
  name: 'current-image'
  params: {
    name: names.containerApp
  }
}

module app 'modules/container-app.bicep' = {
  name: 'app'
  params: {
    name: names.containerApp
    location: location
    tags: resourceTags
    environmentId: containerEnvironment.outputs.id
    identityId: identity.outputs.id
    identityClientId: identity.outputs.clientId
    registryLoginServer: registry.outputs.loginServer
    appInsightsName: monitoring.outputs.appInsightsName
    image: appExists ? currentImage!.outputs.image : placeholderImage
    cpu: containerCpu
    memory: containerMemory
    ingressAllowedCidrs: ingressAllowedCidrs
    profileFile: profileFile
    settings: {
      cosmosEndpoint: cosmos.outputs.endpoint
      cosmosDatabase: cosmos.outputs.databaseName
      cosmosContainer: cosmos.outputs.containerName
      searchEndpoint: deploySearch ? search!.outputs.endpoint : ''
      searchIndex: deploySearch ? searchIndexName : ''
      foundryEndpoint: foundryEndpoint
      foundryModelDeployment: foundryModelDeployment
      fabricWorkspaceId: fabricWorkspaceId
      fabricLakehouseId: fabricLakehouseId
      fabricGraphId: fabricGraphId
      mlScoringUri: mlScoringUri
      mlDeployment: mlDeployment
      entraTenantId: entraTenantId
      entraAudience: entraAudience
      logAnalyticsWorkspaceId: monitoring.outputs.workspaceCustomerId
      auditDcrEndpoint: auditIngestion.outputs.ingestionEndpoint
      auditDcrImmutableId: auditIngestion.outputs.ruleImmutableId
      auditDcrStream: auditIngestion.outputs.streamName
    }
  }
  // The identity must be able to pull from the registry before the first revision starts.
  dependsOn: [
    roleAssignments
  ]
}

// ---------------------------------------------------------------------------------------------
// Outputs. azd writes them to the environment; none of them is a secret.
// ---------------------------------------------------------------------------------------------

output AZURE_LOCATION string = location
output AZURE_TENANT_ID string = tenant().tenantId
output AZURE_CONTAINER_REGISTRY_ENDPOINT string = registry.outputs.loginServer
output AZURE_CONTAINER_REGISTRY_NAME string = registry.outputs.name
output AZURE_CONTAINER_APP_NAME string = app.outputs.name
output SERVICE_APP_URI string = 'https://${app.outputs.fqdn}'
output AZURE_MANAGED_IDENTITY_NAME string = names.identity
output AZURE_MANAGED_IDENTITY_CLIENT_ID string = identity.outputs.clientId
output AZURE_MANAGED_IDENTITY_PRINCIPAL_ID string = identity.outputs.principalId
output AZURE_COSMOS_ENDPOINT string = cosmos.outputs.endpoint
output AZURE_SEARCH_NAME string = deploySearch ? search!.outputs.name : ''
output AZURE_SEARCH_ENDPOINT string = deploySearch ? search!.outputs.endpoint : ''
output AZURE_SEARCH_INDEX string = deploySearch ? searchIndexName : ''
output AZURE_LOG_ANALYTICS_WORKSPACE_ID string = monitoring.outputs.workspaceCustomerId
output AZURE_AUDIT_DCR_ENDPOINT string = auditIngestion.outputs.ingestionEndpoint
output AZURE_AUDIT_DCR_IMMUTABLE_ID string = auditIngestion.outputs.ruleImmutableId
output AZURE_AUDIT_DCR_STREAM string = auditIngestion.outputs.streamName

