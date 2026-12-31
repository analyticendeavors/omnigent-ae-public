// A custom role with exactly the three actions, assigned on the one target app.
param appName string
param principalId string

var roleName = guid(resourceGroup().id, appName, 'access-broker-app')

resource app 'Microsoft.Web/sites@2024-04-01' existing = {
  name: appName
}

resource role 'Microsoft.Authorization/roleDefinitions@2022-04-01' = {
  name: roleName
  properties: {
    roleName: 'Access broker: ${appName} (${uniqueString(resourceGroup().id)})'
    description: 'Restart the app, list its settings, change one setting.'
    type: 'CustomRole'
    assignableScopes: [resourceGroup().id]
    permissions: [
      {
        // Keep the wildcard: Microsoft's permission list does not show it, but it is what covers the
        // one-setting write. Measured 2026-12-24 with an identity holding only this right: PUT
        // config/web/appsettings/<name> and the reference refresh gave 200. With only the listed
        // config/web/appsettings/read and /write the PUT gave 403, asking for
        // Microsoft.Web/sites/config/appsettings/write.
        actions: [
          'Microsoft.Web/sites/restart/Action'
          'Microsoft.Web/sites/config/list/Action'
          'Microsoft.Web/sites/config/appsettings/*'
        ]
        notActions: []
        dataActions: []
        notDataActions: []
      }
    ]
  }
}

resource assignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: app
  name: guid(app.id, principalId, roleName)
  properties: {
    roleDefinitionId: role.id
    principalId: principalId
    principalType: 'ServicePrincipal'
  }
}

output roleName string = role.name
