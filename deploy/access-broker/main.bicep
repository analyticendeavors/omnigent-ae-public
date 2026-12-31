// The access broker (2026-12-24). Deploy into a resource group of its own. It creates the
// Function and what it needs, and gives the Function's identity, and nobody else, the rights
// below. Read README.md first.
targetScope = 'resourceGroup'

param location string = resourceGroup().location
param functionAppName string
param storageAccountName string
param planName string
param workspaceName string
param insightsName string
param budgetName string
param budgetEmail string
@description('First day of the current month, yyyy-MM-01. Keep it the same on later deploys.')
param budgetStartDate string

@description('The one line box-key.py prints, without the name.')
@minLength(64)
@maxLength(64)
param boxKeySha256 string

param targetAppResourceGroup string
param targetAppName string
param targetAppLabel string
param sourceVaultResourceGroup string
param sourceVaultName string
param sourceVaultLabel string
param targetVaultResourceGroup string
param targetVaultName string
param targetVaultLabel string
@maxLength(5)
param secretNames array
@maxLength(10)
param limits array

var tableName = 'brokerstate'
var containerName = 'deployments'
// leak-scan: allow=cloud-id reason="Azure built-in role id, public and the same everywhere"
var blobOwnerRole = 'b7e6dc6d-f1e8-4753-8033-0f276bb0955b'
// leak-scan: allow=cloud-id reason="Azure built-in role id, public and the same everywhere"
var tableContributorRole = '0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3'

var brokerConfig = {
  app: {
    id: resourceId(subscription().subscriptionId, targetAppResourceGroup, 'Microsoft.Web/sites', targetAppName)
    label: targetAppLabel
  }
  source: {
    url: 'https://${toLower(sourceVaultName)}${environment().suffixes.keyvaultDns}'
    label: sourceVaultLabel
  }
  target: {
    url: 'https://${toLower(targetVaultName)}${environment().suffixes.keyvaultDns}'
    label: targetVaultLabel
  }
  secrets: secretNames
  limits: limits
}

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: storageAccountName
  location: location
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: {
    allowSharedKeyAccess: false
    allowBlobPublicAccess: false
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
  }

  resource blobs 'blobServices' = {
    name: 'default'
    resource deployments 'containers' = {
      name: containerName
    }
  }

  resource tables 'tableServices' = {
    name: 'default'
    resource state 'tables' = {
      name: tableName
    }
  }
}

resource workspace 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: workspaceName
  location: location
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 30
    workspaceCapping: { dailyQuotaGb: json('0.1') }
  }
}

resource insights 'Microsoft.Insights/components@2020-02-02' = {
  name: insightsName
  location: location
  kind: 'web'
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: workspace.id
    RetentionInDays: 30
  }
}

resource plan 'Microsoft.Web/serverfarms@2024-04-01' = {
  name: planName
  location: location
  kind: 'functionapp'
  sku: { name: 'FC1', tier: 'FlexConsumption' }
  properties: { reserved: true }
}

resource site 'Microsoft.Web/sites@2024-04-01' = {
  name: functionAppName
  location: location
  kind: 'functionapp,linux'
  identity: { type: 'SystemAssigned' }
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    functionAppConfig: {
      deployment: {
        storage: {
          type: 'blobContainer'
          value: '${storage.properties.primaryEndpoints.blob}${containerName}'
          authentication: { type: 'SystemAssignedIdentity' }
        }
      }
      scaleAndConcurrency: {
        // Kept low on purpose: the platform level is anonymous, so a flood of requests costs money
        // before the broker answers 401. Microsoft gives 1 as the lowest.
        maximumInstanceCount: 2
        instanceMemoryMB: 2048
        triggers: { http: { perInstanceConcurrency: 16 } }
      }
      runtime: { name: 'python', version: '3.12' }
    }
    siteConfig: {
      minTlsVersion: '1.2'
      scmMinTlsVersion: '1.2'
      appSettings: [
        { name: 'AzureWebJobsStorage__accountName', value: storage.name }
        { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: insights.properties.ConnectionString }
        { name: 'BROKER_BOX_KEY_SHA256', value: boxKeySha256 }
        { name: 'BROKER_TABLE_ENDPOINT', value: storage.properties.primaryEndpoints.table }
        { name: 'BROKER_CONFIG', value: string(brokerConfig) }
      ]
    }
  }
}

resource noFtp 'Microsoft.Web/sites/basicPublishingCredentialsPolicies@2024-04-01' = {
  parent: site
  name: 'ftp'
  properties: { allow: false }
}

resource noScm 'Microsoft.Web/sites/basicPublishingCredentialsPolicies@2024-04-01' = {
  parent: site
  name: 'scm'
  properties: { allow: false }
}

resource ownBlobs 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: storage
  name: guid(storage.id, site.id, blobOwnerRole)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', blobOwnerRole)
    principalId: site.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

resource ownTables 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: storage
  name: guid(storage.id, site.id, tableContributorRole)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', tableContributorRole)
    principalId: site.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

module appRights 'modules/app-rights.bicep' = {
  name: 'access-broker-app-rights'
  scope: resourceGroup(targetAppResourceGroup)
  params: {
    appName: targetAppName
    principalId: site.identity.principalId
  }
}

module vaultRights 'modules/vault-rights.bicep' = {
  name: 'access-broker-vault-rights'
  scope: resourceGroup(targetVaultResourceGroup)
  params: {
    vaultName: targetVaultName
    secretNames: secretNames
    principalId: site.identity.principalId
  }
}

module sourcePolicy 'modules/source-policy.bicep' = {
  name: 'access-broker-source-policy'
  scope: resourceGroup(sourceVaultResourceGroup)
  params: {
    vaultName: sourceVaultName
    principalId: site.identity.principalId
    tenantId: site.identity.tenantId
  }
}

resource budget 'Microsoft.Consumption/budgets@2023-11-01' = {
  name: budgetName
  properties: {
    category: 'Cost'
    amount: 5
    timeGrain: 'Monthly'
    timePeriod: { startDate: budgetStartDate }
    notifications: {
      actual80: {
        enabled: true
        operator: 'GreaterThanOrEqualTo'
        threshold: 80
        thresholdType: 'Actual'
        contactEmails: [budgetEmail]
      }
      actual100: {
        enabled: true
        operator: 'GreaterThanOrEqualTo'
        threshold: 100
        thresholdType: 'Actual'
        contactEmails: [budgetEmail]
      }
    }
  }
}

output url string = 'https://${site.properties.defaultHostName}'
output principalId string = site.identity.principalId
output appRoleName string = appRights.outputs.roleName
output vaultRoleName string = vaultRights.outputs.roleName
