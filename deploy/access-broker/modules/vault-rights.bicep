// A custom role that can only set a secret, assigned on each listed secret and nowhere wider.
param vaultName string
param secretNames array
param principalId string

var roleName = guid(resourceGroup().id, vaultName, 'access-broker-set-secret')

resource vault 'Microsoft.KeyVault/vaults@2023-07-01' existing = {
  name: vaultName
}

resource listed 'Microsoft.KeyVault/vaults/secrets@2023-07-01' existing = [
  for name in secretNames: {
    parent: vault
    name: name
  }
]

resource role 'Microsoft.Authorization/roleDefinitions@2022-04-01' = {
  name: roleName
  properties: {
    roleName: 'Access broker: set listed secrets in ${vaultName} (${uniqueString(resourceGroup().id)})'
    description: 'Set a new version of a secret. No read, list or delete.'
    type: 'CustomRole'
    assignableScopes: [resourceGroup().id]
    permissions: [
      {
        actions: []
        notActions: []
        dataActions: ['Microsoft.KeyVault/vaults/secrets/setSecret/action']
        notDataActions: []
      }
    ]
  }
}

resource assignments 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for (name, i) in secretNames: {
    scope: listed[i]
    name: guid(vault.id, name, principalId, roleName)
    properties: {
      roleDefinitionId: role.id
      principalId: principalId
      principalType: 'ServicePrincipal'
    }
  }
]

output roleName string = role.name
