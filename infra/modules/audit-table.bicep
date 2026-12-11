import { auditColumns, auditTableName } from './audit-schema.bicep'

metadata name = 'Audit table'
metadata description = 'Custom Log Analytics table FinGuardAudit_CL that receives the hash-chained audit events through the Logs Ingestion API. Compiles with az bicep build. Not deployed to any subscription.'

@description('Name of the existing Log Analytics workspace.')
param workspaceName string

// Audit retention must be set by the institution's record-retention policy. The values passed
// from main.bicep are defaults for a synthetic-data sandbox, not a compliance position.
@description('Interactive retention in days. Queries and alerts run over this period.')
@minValue(4)
@maxValue(730)
param retentionInDays int

@description('Total retention in days, interactive plus archive. Must not be lower than retentionInDays.')
@minValue(4)
@maxValue(4383)
param totalRetentionInDays int

resource workspace 'Microsoft.OperationalInsights/workspaces@2023-09-01' existing = {
  name: workspaceName
}

resource table 'Microsoft.OperationalInsights/workspaces/tables@2022-10-01' = {
  parent: workspace
  name: auditTableName
  properties: {
    plan: 'Analytics'
    retentionInDays: retentionInDays
    totalRetentionInDays: totalRetentionInDays
    schema: {
      name: auditTableName
      description: 'FinGuard AI audit events. Each row is one link of a SHA-256 hash chain (Seq, PrevHash, Hash). Synthetic data only.'
      columns: [
        for column in auditColumns: {
          name: column.name
          // The table API spells the type dateTime; the data collection rule spells it datetime.
          type: column.type == 'datetime' ? 'dateTime' : column.type
        }
      ]
    }
  }
}

@description('Name of the audit table.')
output tableName string = table.name
