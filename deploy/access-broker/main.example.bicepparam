// Copy to a folder outside the clone, fill in real names there, and keep it: it is how a list is
// changed later. Never commit the filled file.
using './main.bicep'

param functionAppName = 'example-access-broker'
param storageAccountName = 'exampleaccessbroker'
param planName = 'example-access-broker-plan'
param workspaceName = 'example-access-broker-logs'
param insightsName = 'example-access-broker-insights'
param budgetName = 'example-access-broker-budget'
param budgetEmail = 'owner@example.com'
param budgetStartDate = '2027-01-01'
param boxKeySha256 = '0000000000000000000000000000000000000000000000000000000000000000'
param targetAppResourceGroup = 'example-app-group'
param targetAppName = 'example-app'
param targetAppLabel = 'the app'
param sourceVaultResourceGroup = 'example-source-group'
param sourceVaultName = 'example-source-vault'
param sourceVaultLabel = 'main vault'
param targetVaultResourceGroup = 'example-target-group'
param targetVaultName = 'example-target-vault'
param targetVaultLabel = 'the target vault'
param secretNames = [
  'example-secret'
]
param limits = [
  {
    setting: 'EXAMPLE_LIMIT'
    label: 'Requests a day'
    min: 100
    max: 1000
    default: 200
  }
]
