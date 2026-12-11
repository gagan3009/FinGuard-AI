metadata name = 'Cosmos DB case store'
metadata description = 'Cosmos DB for NoSQL account with one database and one container that holds the cases. Key and connection-string access is disabled, so only Microsoft Entra ID data-plane roles can read or write. Compiles with az bicep build. Not deployed to any subscription.'

@description('Name of the Cosmos DB account. Lower case, 3 to 44 characters.')
param accountName string

@description('Azure region.')
param location string

@description('Resource tags.')
param tags object

@description('Name of the database.')
param databaseName string

@description('Name of the container. It holds one document per case.')
param containerName string

@description('Public network access. Disabled needs private endpoints that this template does not create.')
@allowed([
  'Enabled'
  'Disabled'
])
param publicNetworkAccess string

@description('Throughput model of the container. Autoscale scales between 10 percent of the value and the value itself.')
@allowed([
  'autoscale'
  'manual'
])
param throughputMode string = 'autoscale'

@description('Request units per second. For autoscale it is the maximum, at least 1000 and a multiple of 1000. For manual it is the fixed rate, at least 400. Keep it small for the synthetic-data sandbox.')
@minValue(400)
@maxValue(100000)
param throughput int = 1000

resource account 'Microsoft.DocumentDB/databaseAccounts@2024-11-15' = {
  name: accountName
  location: location
  tags: tags
  kind: 'GlobalDocumentDB'
  properties: {
    databaseAccountOfferType: 'Standard'
    // No account keys or connection strings: only Entra ID with Cosmos DB data-plane RBAC.
    disableLocalAuth: true
    disableKeyBasedMetadataWriteAccess: true
    minimalTlsVersion: 'Tls12'
    publicNetworkAccess: publicNetworkAccess
    // Session consistency: a reader sees its own writes, which the case store relies on.
    consistencyPolicy: {
      defaultConsistencyLevel: 'Session'
    }
    locations: [
      {
        locationName: location
        failoverPriority: 0
        isZoneRedundant: false
      }
    ]
    // The analytical store is off. Nothing here needs it, and it would copy case data out of the
    // transactional store.
    enableAnalyticalStorage: false
    enableAutomaticFailover: false
    enableMultipleWriteLocations: false
  }
}

resource database 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases@2024-11-15' = {
  parent: account
  name: databaseName
  properties: {
    resource: {
      id: databaseName
    }
  }
}

resource container 'Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers@2024-11-15' = {
  parent: database
  name: containerName
  properties: {
    resource: {
      id: containerName
      // One document per case, keyed by case id: every case read and write is a point operation.
      partitionKey: {
        paths: [
          '/id'
        ]
        kind: 'Hash'
        version: 2
      }
    }
    options: throughputMode == 'autoscale'
      ? {
          autoscaleSettings: {
            maxThroughput: throughput
          }
        }
      : {
          throughput: throughput
        }
  }
}

@description('Name of the account.')
output accountName string = account.name

@description('Document endpoint of the account. The app passes it to the Cosmos client.')
output endpoint string = account.properties.documentEndpoint

@description('Name of the database.')
output databaseName string = database.name

@description('Name of the container.')
output containerName string = container.name
