metadata name = 'FinGuardAudit_CL schema'
metadata description = 'Single definition of the audit table, its ingestion stream and its columns. The custom table and the data collection rule both import it, so they cannot drift apart. The Python audit adapter writes the same nine columns. Compiles with az bicep build. Not deployed to any subscription.'

@export()
@description('Name of the custom Log Analytics table that holds the hash-chained audit events.')
var auditTableName = 'FinGuardAudit_CL'

@export()
@description('Data collection rule stream that feeds the audit table. The adapter sends events to this stream.')
var auditStreamName = 'Custom-FinGuardAudit_CL'

// Column types use the data collection rule spelling. The table module maps datetime to the
// table API spelling dateTime. Keep the names and order identical to AuditEvent in
// src/finguard/domain/models.py as written by the audit adapter.
@export()
@description('Columns of the audit table and of the ingestion stream.')
var auditColumns = [
  { name: 'TimeGenerated', type: 'datetime' }
  { name: 'Seq', type: 'long' }
  { name: 'Actor', type: 'string' }
  { name: 'ActorKind', type: 'string' }
  { name: 'Action', type: 'string' }
  { name: 'CaseId', type: 'string' }
  { name: 'Payload', type: 'dynamic' }
  { name: 'PrevHash', type: 'string' }
  { name: 'Hash', type: 'string' }
]
