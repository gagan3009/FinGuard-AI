import { auditColumns, auditStreamName } from './audit-schema.bicep'

metadata name = 'Audit ingestion'
metadata description = 'Data collection endpoint and data collection rule for the Logs Ingestion API. The rule maps the Custom-FinGuardAudit_CL stream onto the audit table with a pass-through transform. Compiles with az bicep build. Not deployed to any subscription.'

@description('Name of the data collection endpoint.')
param endpointName string

@description('Name of the data collection rule.')
param ruleName string

@description('Azure region. The endpoint, the rule and the workspace must be in the same region.')
param location string

@description('Resource tags.')
param tags object

@description('Resource ID of the Log Analytics workspace that holds the audit table.')
param workspaceId string

@description('Name of the audit table. Taking it as a parameter makes the rule wait for the table, which the rule requires to exist.')
param tableName string

@description('Public network access of the data collection endpoint. Disabled needs a private link scope that this template does not create.')
@allowed([
  'Enabled'
  'Disabled'
])
param publicNetworkAccess string

resource endpoint 'Microsoft.Insights/dataCollectionEndpoints@2023-03-11' = {
  name: endpointName
  location: location
  tags: tags
  properties: {
    networkAcls: {
      publicNetworkAccess: publicNetworkAccess
    }
  }
}

var destinationName = 'auditWorkspace'

resource rule 'Microsoft.Insights/dataCollectionRules@2023-03-11' = {
  name: ruleName
  location: location
  tags: tags
  properties: {
    dataCollectionEndpointId: endpoint.id
    streamDeclarations: {
      '${auditStreamName}': {
        columns: auditColumns
      }
    }
    destinations: {
      logAnalytics: [
        {
          name: destinationName
          workspaceResourceId: workspaceId
        }
      ]
    }
    dataFlows: [
      {
        streams: [
          auditStreamName
        ]
        destinations: [
          destinationName
        ]
        // Pass-through: the adapter sends every column, including TimeGenerated.
        transformKql: 'source'
        outputStream: 'Custom-${tableName}'
      }
    ]
  }
}

// The service accepts rows with HTTP 204 and can still drop them afterwards, without any error to
// the sender. The rule's error log is the only place the reason is recorded, so it is on from the
// start. Its table is DCRLogErrors in the same workspace.
resource ruleErrors 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'dcr-errors'
  scope: rule
  properties: {
    workspaceId: workspaceId
    logs: [
      {
        category: 'LogErrors'
        enabled: true
      }
    ]
  }
}

@description('Name of the data collection rule.')
output ruleName string = rule.name

@description('Immutable ID of the rule. The adapter passes it to the Logs Ingestion client as the rule ID.')
output ruleImmutableId string = rule.properties.immutableId

@description('Logs ingestion endpoint of the data collection endpoint.')
output ingestionEndpoint string = endpoint.properties.logsIngestion.endpoint

@description('Stream that the adapter sends audit events to.')
output streamName string = auditStreamName
