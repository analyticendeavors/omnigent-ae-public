// Secrets Get on the source vault, added beside the policies already there. The vault resource
// itself is never written: that would replace its settings and its other policies.
param vaultName string
param principalId string
param tenantId string

resource vault 'Microsoft.KeyVault/vaults@2023-07-01' existing = {
  name: vaultName
}

resource policy 'Microsoft.KeyVault/vaults/accessPolicies@2023-07-01' = {
  parent: vault
  name: 'add'
  properties: {
    accessPolicies: [
      {
        tenantId: tenantId
        objectId: principalId
        permissions: { secrets: ['get'] }
      }
    ]
  }
}
