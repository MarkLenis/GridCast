// On-time schedule for the GitHub workflows. GitHub's own cron is best effort and has
// started runs 8-12 hours late, so one Consumption Logic App per slot calls
// workflow_dispatch at a fixed Brussels time (daylight saving included).
// The GitHub token is the Key Vault secret `tokenSecretName`; each Logic App reads it
// with its managed identity.
param location string
param name string
param tags object
param keyVaultName string
@description('Repository the workflows live in, owner/name.')
param githubRepository string
param tokenSecretName string = 'github-dispatch-token'

@description('Slots: workflow file, Brussels time and workflow_dispatch inputs.')
param slots array = [
  { name: 'daily-morning', workflow: 'daily.yml', hour: 7, minute: 15, inputs: { mode: 'full' } }
  { name: 'daily-midday', workflow: 'daily.yml', hour: 11, minute: 30, inputs: { mode: 'full' } }
  { name: 'daily-evening', workflow: 'daily.yml', hour: 22, minute: 55, inputs: { mode: 'ingest' } }
  { name: 'daily-evening-retry', workflow: 'daily.yml', hour: 23, minute: 10, inputs: { mode: 'ingest' } }
  { name: 'watchdog', workflow: 'watchdog.yml', hour: 13, minute: 0, inputs: {} }
]

// Key Vault Secrets User
var secretsUser = '4633458b-17de-408a-b874-0445c86b69e6'
var vaultAudience = 'https://${skip(environment().suffixes.keyvaultDns, 1)}'

resource vault 'Microsoft.KeyVault/vaults@2023-07-01' existing = {
  name: keyVaultName
}

resource apps 'Microsoft.Logic/workflows@2019-05-01' = [
  for slot in slots: {
    name: 'logic-${name}-${slot.name}'
    location: location
    tags: tags
    identity: { type: 'SystemAssigned' }
    properties: {
      state: 'Enabled'
      definition: {
        '$schema': 'https://schema.management.azure.com/providers/Microsoft.Logic/schemas/2016-06-01/workflowdefinition.json#'
        contentVersion: '1.0.0.0'
        triggers: {
          Schedule: {
            type: 'Recurrence'
            recurrence: {
              frequency: 'Day'
              interval: 1
              timeZone: 'Romance Standard Time'
              schedule: { hours: [slot.hour], minutes: [slot.minute] }
            }
          }
        }
        actions: {
          Token: {
            type: 'Http'
            inputs: {
              method: 'GET'
              uri: '${vault.properties.vaultUri}secrets/${tokenSecretName}?api-version=7.4'
              authentication: { type: 'ManagedServiceIdentity', audience: vaultAudience }
            }
            runtimeConfiguration: { secureData: { properties: ['outputs'] } }
          }
          Dispatch: {
            type: 'Http'
            runAfter: { Token: ['Succeeded'] }
            inputs: {
              method: 'POST'
              uri: 'https://api.github.com/repos/${githubRepository}/actions/workflows/${slot.workflow}/dispatches'
              headers: {
                Accept: 'application/vnd.github+json'
                Authorization: 'Bearer @{body(\'Token\')?[\'value\']}'
                'User-Agent': 'gridcast-scheduler'
                'X-GitHub-Api-Version': '2022-11-28'
              }
              body: empty(slot.inputs) ? { ref: 'main' } : { ref: 'main', inputs: slot.inputs }
            }
            runtimeConfiguration: { secureData: { properties: ['inputs'] } }
          }
        }
      }
    }
  }
]

resource readToken 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for (slot, i) in slots: {
    name: guid(vault.id, slot.name, secretsUser)
    scope: vault
    properties: {
      roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', secretsUser)
      principalId: apps[i].identity.principalId
      principalType: 'ServicePrincipal'
    }
  }
]

output names array = [for (slot, i) in slots: apps[i].name]
