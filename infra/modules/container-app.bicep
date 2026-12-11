metadata name = 'Container app'
metadata description = 'The FinGuard AI container app: external ingress on port 8000, one replica, probes on /health, a user-assigned managed identity for every Azure call, and the FINGUARD_AZURE_* settings that configs/azure.yaml expects. Compiles with az bicep build. Not deployed to any subscription.'

@description('Non-secret settings that become FINGUARD_AZURE_* environment variables. The names the app reads are fixed by AzureConfig in src/finguard/config/profile.py.')
type azureSettings = {
  @description('Cosmos DB document endpoint.')
  cosmosEndpoint: string
  @description('Cosmos DB database name.')
  cosmosDatabase: string
  @description('Cosmos DB container name.')
  cosmosContainer: string
  @description('Azure AI Search endpoint.')
  searchEndpoint: string
  @description('Azure AI Search index name.')
  searchIndex: string
  @description('Microsoft Foundry project endpoint.')
  foundryEndpoint: string
  @description('Foundry model deployment name.')
  foundryModelDeployment: string
  @description('Fabric workspace ID.')
  fabricWorkspaceId: string
  @description('Fabric lakehouse ID.')
  fabricLakehouseId: string
  @description('Fabric graph model ID.')
  fabricGraphId: string
  @description('Azure Machine Learning scoring URI.')
  mlScoringUri: string
  @description('Azure Machine Learning deployment name. Empty means the endpoint traffic split.')
  mlDeployment: string
  @description('Microsoft Entra tenant ID.')
  entraTenantId: string
  @description('Audience the API requires in access tokens.')
  entraAudience: string
  @description('Log Analytics workspace (customer) ID that the audit adapter queries.')
  logAnalyticsWorkspaceId: string
  @description('Logs ingestion endpoint of the data collection endpoint.')
  auditDcrEndpoint: string
  @description('Immutable ID of the audit data collection rule.')
  auditDcrImmutableId: string
  @description('Stream of the audit data collection rule.')
  auditDcrStream: string
}

@description('Name of the container app.')
param name string

@description('Azure region.')
param location string

@description('Resource tags.')
param tags object

@description('Resource ID of the Container Apps environment.')
param environmentId string

@description('Resource ID of the user-assigned managed identity.')
param identityId string

@description('Client ID of the managed identity. It becomes AZURE_CLIENT_ID so DefaultAzureCredential selects this identity.')
param identityClientId string

@description('Login server of the container registry. The identity needs AcrPull on it before the app starts.')
param registryLoginServer string

@description('Name of the existing Application Insights component. The app receives its connection string as a Container Apps secret.')
param appInsightsName string

@description('Value of azd-service-name. azd deploys the image of the azure.yaml service with this name.')
param serviceName string = 'app'

@description('Image the container runs. main.bicep passes the placeholder on the first deployment and the image that is running afterwards, so provisioning again keeps what azd deploy published.')
param image string

@description('CPU cores of the container.')
param cpu string

@description('Memory of the container.')
param memory string

@description('CIDR ranges allowed to reach the ingress. An empty array leaves the ingress open to the internet.')
param ingressAllowedCidrs array

@description('Profile file the app starts with, relative to /app in the image. It becomes FINGUARD_PROFILE.')
param profileFile string

@description('Settings passed to the app as environment variables.')
param settings azureSettings

var targetPort = 8000
// Name of the variable that holds the Application Insights connection string. The profile
// setting azure.app_insights_connection_string_env names it, and the Azure Monitor exporter
// reads it by default.
var appInsightsConnectionStringVariable = 'APPLICATIONINSIGHTS_CONNECTION_STRING'

resource appInsights 'Microsoft.Insights/components@2020-02-02' existing = {
  name: appInsightsName
}

// These names must match what load_profile reads (FINGUARD_AZURE_ plus the upper-case field
// name). tests/unit/test_azure_profile.py fails when this list and the profile drift apart.
var requiredEnvironment = [
  { name: 'AZURE_CLIENT_ID', value: identityClientId }
  { name: 'FINGUARD_PROFILE', value: profileFile }
  { name: 'FINGUARD_AZURE_COSMOS_ENDPOINT', value: settings.cosmosEndpoint }
  { name: 'FINGUARD_AZURE_COSMOS_DATABASE', value: settings.cosmosDatabase }
  { name: 'FINGUARD_AZURE_COSMOS_CONTAINER', value: settings.cosmosContainer }
  { name: 'FINGUARD_AZURE_ENTRA_TENANT_ID', value: settings.entraTenantId }
  { name: 'FINGUARD_AZURE_ENTRA_AUDIENCE', value: settings.entraAudience }
  { name: 'FINGUARD_AZURE_LOG_ANALYTICS_WORKSPACE_ID', value: settings.logAnalyticsWorkspaceId }
  { name: 'FINGUARD_AZURE_AUDIT_DCR_ENDPOINT', value: settings.auditDcrEndpoint }
  { name: 'FINGUARD_AZURE_AUDIT_DCR_IMMUTABLE_ID', value: settings.auditDcrImmutableId }
  { name: 'FINGUARD_AZURE_AUDIT_DCR_STREAM', value: settings.auditDcrStream }
  { name: 'FINGUARD_AZURE_APP_INSIGHTS_CONNECTION_STRING_ENV', value: appInsightsConnectionStringVariable }
  { name: appInsightsConnectionStringVariable, secretRef: 'appinsights-connection-string' }
]

// Services that later phases add. An empty value is left out, so a phase that does not use a
// service never sees a setting for it. The profile loader refuses a profile that selects an
// adapter whose setting is missing, so a forgotten value stops the app at startup.
var optionalEnvironment = filter(
  [
    { name: 'FINGUARD_AZURE_SEARCH_ENDPOINT', value: settings.searchEndpoint }
    { name: 'FINGUARD_AZURE_SEARCH_INDEX', value: settings.searchIndex }
    { name: 'FINGUARD_AZURE_FOUNDRY_ENDPOINT', value: settings.foundryEndpoint }
    { name: 'FINGUARD_AZURE_FOUNDRY_MODEL_DEPLOYMENT', value: settings.foundryModelDeployment }
    { name: 'FINGUARD_AZURE_FABRIC_WORKSPACE_ID', value: settings.fabricWorkspaceId }
    { name: 'FINGUARD_AZURE_FABRIC_LAKEHOUSE_ID', value: settings.fabricLakehouseId }
    { name: 'FINGUARD_AZURE_FABRIC_GRAPH_ID', value: settings.fabricGraphId }
    { name: 'FINGUARD_AZURE_ML_SCORING_URI', value: settings.mlScoringUri }
    { name: 'FINGUARD_AZURE_ML_DEPLOYMENT', value: settings.mlDeployment }
  ],
  item => !empty(item.value)
)

var healthProbe = {
  httpGet: {
    path: '/health'
    port: targetPort
  }
}

// An empty array leaves the ingress open to every address.
var ipRestrictions = [
  for (cidr, index) in ingressAllowedCidrs: {
    name: 'allow-${index}'
    description: 'Allowed by ingressAllowedCidrs'
    ipAddressRange: cidr
    action: 'Allow'
  }
]

resource app 'Microsoft.App/containerApps@2025-01-01' = {
  name: name
  location: location
  // azd finds the host of the service by this tag.
  tags: union(tags, { 'azd-service-name': serviceName })
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${identityId}': {}
    }
  }
  properties: {
    environmentId: environmentId
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: targetPort
        transport: 'auto'
        allowInsecure: false
        ipSecurityRestrictions: ipRestrictions
        traffic: [
          {
            latestRevision: true
            weight: 100
          }
        ]
      }
      // The registry is reached with the managed identity (AcrPull). No registry password exists.
      registries: [
        {
          server: registryLoginServer
          identity: identityId
        }
      ]
      // The connection string carries an instrumentation key, which only allows sending
      // telemetry. It is read from the Application Insights resource at deployment time and
      // stored as a Container Apps secret, never written in this template or in a parameter file.
      secrets: [
        {
          name: 'appinsights-connection-string'
          value: appInsights.properties.ConnectionString
        }
      ]
    }
    template: {
      containers: [
        {
          name: 'app'
          image: image
          resources: {
            cpu: json(cpu)
            memory: memory
          }
          env: concat(requiredEnvironment, optionalEnvironment)
          probes: [
            // Startup gets a long budget because the app builds its Azure clients and reads the
            // dataset manifest before it listens.
            union(healthProbe, {
              type: 'Startup'
              initialDelaySeconds: 5
              periodSeconds: 5
              timeoutSeconds: 3
              failureThreshold: 36
            })
            union(healthProbe, {
              type: 'Liveness'
              periodSeconds: 30
              timeoutSeconds: 5
              failureThreshold: 3
            })
            union(healthProbe, {
              type: 'Readiness'
              periodSeconds: 10
              timeoutSeconds: 5
              failureThreshold: 3
            })
          ]
        }
      ]
      // Exactly one replica, always. The audit hash chain keeps its head in memory, so a second
      // replica, or a scale-out during a rollout, would fork the chain. Do not raise maxReplicas
      // until the audit sink has a shared, serialised head.
      scale: {
        minReplicas: 1
        maxReplicas: 1
      }
    }
  }
}

@description('Name of the container app.')
output name string = app.name

@description('Fully qualified domain name of the ingress.')
output fqdn string = app.properties.configuration.ingress.fqdn
