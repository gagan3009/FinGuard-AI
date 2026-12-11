metadata name = 'Container Apps environment'
metadata description = 'Container Apps environment that sends its console and system logs to the Log Analytics workspace through a diagnostic setting, so the workspace can keep shared-key access disabled. Compiles with az bicep build. Not deployed to any subscription.'

@description('Name of the environment.')
param name string

@description('Azure region.')
param location string

@description('Resource tags.')
param tags object

@description('Name of the existing Log Analytics workspace that receives the logs.')
param workspaceName string

resource workspace 'Microsoft.OperationalInsights/workspaces@2023-09-01' existing = {
  name: workspaceName
}

resource environment 'Microsoft.App/managedEnvironments@2025-01-01' = {
  name: name
  location: location
  tags: tags
  properties: {
    // The log-analytics destination needs the workspace shared key. azure-monitor routes the
    // logs through the diagnostic setting below instead.
    appLogsConfiguration: {
      destination: 'azure-monitor'
    }
    zoneRedundant: false
    workloadProfiles: [
      {
        name: 'Consumption'
        workloadProfileType: 'Consumption'
      }
    ]
  }
}

resource logs 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-log-analytics'
  scope: environment
  properties: {
    workspaceId: workspace.id
    logAnalyticsDestinationType: 'Dedicated'
    logs: [
      {
        category: 'ContainerAppConsoleLogs'
        enabled: true
      }
      {
        category: 'ContainerAppSystemLogs'
        enabled: true
      }
    ]
  }
}

@description('Resource ID of the environment.')
output id string = environment.id

@description('Name of the environment.')
output name string = environment.name
