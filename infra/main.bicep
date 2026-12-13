// GridCast infrastructure, deployed into one resource group.
targetScope = 'resourceGroup'

@description('Region for every resource; defaults to the resource group region.')
param location string = resourceGroup().location

@description('Short lowercase name used in every resource name.')
@minLength(3)
@maxLength(10)
param prefix string = 'gridcast'

// Repositories created after July 2026 get immutable OIDC subjects: owner@ownerId/name@repoId.
@description('GitHub repository allowed to sign in through OIDC, as it appears in the token subject.')
param githubRepo string = 'MarkLenis@65074181/GridCast@1487414847'

@description('GitHub repository as owner/name, for workflow_dispatch calls.')
param githubRepository string = 'MarkLenis/GridCast'

@description('GitHub environment allowed to sign in besides the main branch.')
param githubEnvironment string = 'azure'

@description('PostgreSQL administrator name; the password comes from the environment.')
param postgresAdminLogin string = 'gridcast'

@secure()
@minLength(12)
param postgresAdminPassword string

@description('Allow Azure-hosted clients, GitHub-hosted runners included, through the PostgreSQL firewall.')
param postgresAllowAzureServices bool = true

@description('Optional developer IP for the PostgreSQL firewall.')
param postgresClientIp string = ''

@description('Standard is on the subscription\'s 12-month free-services list; Basic is the cheapest paid tier.')
@allowed(['Basic', 'Standard'])
param registrySku string = 'Standard'

@description('Create the AKS cluster; keep false until the serving stage to save credit.')
param deployAks bool = false

// Azure for Students allows no B-series size for AKS and offers DS2_v2 with quota for
// AKS only in Belgium Central and Austria East, so the cluster lives outside the group's region.
@description('AKS region; may differ from the resource group (subscription policy).')
param aksLocation string = 'belgiumcentral'

param aksNodeVmSize string = 'Standard_DS2_v2'

@minValue(1)
@maxValue(3)
param aksNodeCount int = 1

param mlComputeVmSize string = 'Standard_DS2_v2'

@minValue(1)
@maxValue(2)
param mlComputeMaxNodes int = 1

@description('Start daily and watchdog from Azure on time instead of GitHub cron.')
param deployScheduler bool = true

@description('Monthly budget for the resource group, in the billing currency.')
param budgetAmount int = 30

@description('Addresses for budget alerts; no budget is created when empty.')
param budgetEmails array = []

@description('First day of the budget period, yyyy-MM-01; never change it after the first deployment.')
param budgetStartDate string

var suffix = take(uniqueString(resourceGroup().id), 6)
var tags = {
  project: 'gridcast'
}

module monitoring 'modules/monitoring.bicep' = {
  name: 'monitoring'
  params: {
    location: location
    name: prefix
    tags: tags
  }
}

module storage 'modules/storage.bicep' = {
  name: 'storage'
  params: {
    location: location
    name: 'st${prefix}${suffix}'
    tags: tags
  }
}

module keyVault 'modules/keyvault.bicep' = {
  name: 'keyvault'
  params: {
    location: location
    name: 'kv-${prefix}-${suffix}'
    tags: tags
  }
}

module registry 'modules/registry.bicep' = {
  name: 'registry'
  params: {
    location: location
    name: 'cr${prefix}${suffix}'
    tags: tags
    sku: registrySku
  }
}

module postgres 'modules/postgres.bicep' = {
  name: 'postgres'
  params: {
    location: location
    name: 'psql-${prefix}-${suffix}'
    tags: tags
    administratorLogin: postgresAdminLogin
    administratorPassword: postgresAdminPassword
    databaseName: 'gridcast'
    allowAzureServices: postgresAllowAzureServices
    clientIp: postgresClientIp
  }
}

module ml 'modules/ml.bicep' = {
  name: 'ml'
  params: {
    location: location
    name: 'mlw-${prefix}'
    tags: tags
    storageAccountId: storage.outputs.id
    keyVaultId: keyVault.outputs.id
    appInsightsId: monitoring.outputs.appInsightsId
    registryId: registry.outputs.id
    computeVmSize: mlComputeVmSize
    computeMaxNodes: mlComputeMaxNodes
  }
}

module aks 'modules/aks.bicep' = if (deployAks) {
  name: 'aks'
  params: {
    location: aksLocation
    name: 'aks-${prefix}'
    tags: tags
    nodeVmSize: aksNodeVmSize
    nodeCount: aksNodeCount
    registryName: registry.outputs.name
  }
}

module githubIdentity 'modules/github-identity.bicep' = {
  name: 'github-identity'
  params: {
    location: location
    name: 'id-${prefix}-github'
    tags: tags
    githubRepo: githubRepo
    githubEnvironment: githubEnvironment
    registryName: registry.outputs.name
    storageAccountName: storage.outputs.name
  }
}

module scheduler 'modules/scheduler.bicep' = if (deployScheduler) {
  name: 'scheduler'
  params: {
    location: location
    name: prefix
    tags: tags
    keyVaultName: keyVault.outputs.name
    githubRepository: githubRepository
  }
}

module budget 'modules/budget.bicep' = if (!empty(budgetEmails)) {
  name: 'budget'
  params: {
    name: 'budget-${prefix}'
    amount: budgetAmount
    contactEmails: budgetEmails
    startDate: budgetStartDate
  }
}

// Values for GitHub variables (AZURE_*) and GRIDCAST_* settings; none of them are secrets.
output azureClientId string = githubIdentity.outputs.clientId
output azureTenantId string = tenant().tenantId
output azureSubscriptionId string = subscription().subscriptionId
output resourceGroup string = resourceGroup().name
output storageAccount string = storage.outputs.name
output rawContainer string = storage.outputs.rawContainer
output postgresHost string = postgres.outputs.host
output postgresDatabase string = postgres.outputs.databaseName
output postgresUser string = postgresAdminLogin
output registryLoginServer string = registry.outputs.loginServer
output mlWorkspace string = ml.outputs.name
output mlCompute string = ml.outputs.computeName
output keyVault string = keyVault.outputs.name
output aksCluster string = deployAks ? aks!.outputs.name : ''
// Static website endpoint of the storage account; the `site` workflow turns it on.
output siteUrl string = storage.outputs.webEndpoint
