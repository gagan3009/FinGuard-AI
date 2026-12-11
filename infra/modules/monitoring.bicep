metadata name = 'Monitoring'
metadata description = 'Log Analytics workspace and a workspace-based Application Insights component. Compiles with az bicep build. Not deployed to any subscription.'

@description('Name of the Log Analytics workspace.')
param workspaceName string

@description('Name of the Application Insights component.')
param appInsightsName string

@description('Azure region.')
param location string

@description('Resource tags.')
param tags object

@description('Default retention of the workspace tables in days. The audit table sets its own retention in audit-table.bicep.')
@minValue(30)
@maxValue(730)
param retentionInDays int = 30

@description('Reject telemetry that is not authenticated with Microsoft Entra ID. The app then needs the Monitoring Metrics Publisher role on the component and a telemetry exporter that passes a credential. Set to false only if the exporter cannot do that.')
param localAuthDisabled bool = true

resource workspace 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: workspaceName
  location: location
  tags: tags
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: retentionInDays
    features: {
      // Shared-key access is switched off: ingestion and queries need Microsoft Entra ID.
      // The Container Apps environment sends logs through Azure Monitor diagnostic settings
      // (container-environment.bicep), which does not use the workspace key.
      disableLocalAuth: true
    }
    // The app reads and writes the audit table over the public endpoints. Both stay enabled
    // until private link is added (see docs/deployment/azure-deployment.md).
    publicNetworkAccessForIngestion: 'Enabled'
    publicNetworkAccessForQuery: 'Enabled'
  }
}

resource appInsights 'Microsoft.Insights/components@2020-02-02' = {
  name: appInsightsName
  location: location
  tags: tags
  kind: 'web'
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: workspace.id
    IngestionMode: 'LogAnalytics'
    DisableLocalAuth: localAuthDisabled
    publicNetworkAccessForIngestion: 'Enabled'
    publicNetworkAccessForQuery: 'Enabled'
  }
}

@description('Resource ID of the workspace.')
output workspaceId string = workspace.id

@description('Name of the workspace.')
output workspaceName string = workspace.name

@description('Workspace (customer) ID, the GUID that log queries use. This is not the resource ID.')
output workspaceCustomerId string = workspace.properties.customerId

@description('Name of the Application Insights component. The container app reads its connection string directly, so the value never travels through an output.')
output appInsightsName string = appInsights.name
