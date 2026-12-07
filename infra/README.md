# Infrastructure

Bicep for everything GridCast runs on in Azure, deployed into one resource group
in Switzerland North. CI only lints and builds it; deploying is a manual step.

| Module | Resource | Notes |
| --- | --- | --- |
| `storage` | Storage account, `raw` container | Raw snapshots and the Azure ML default datastore |
| `postgres` | PostgreSQL Flexible Server B1ms, 32 GB, database `gridcast` | Shared state, reachable while AKS is stopped |
| `ml` | Azure ML workspace, `cpu-cluster` (0 to 1 node) | Nodes exist only while a job runs |
| `registry` | Container registry | AKS pulls through its kubelet identity |
| `aks` | AKS, free control plane, 2 x B2s, no ingress | Only with `GRIDCAST_DEPLOY_AKS=true` |
| `github-identity` | Managed identity with GitHub OIDC credentials | Contributor on the group, AcrPush, Blob Data Contributor |
| `keyvault`, `monitoring` | Key Vault, Log Analytics, App Insights | Required by Azure ML; logs capped at 0.2 GB a day |
| `budget` | Monthly budget, alerts at 50/75/90 % and forecast 100 % | Only with `GRIDCAST_BUDGET_EMAIL` set |

## Cost

Pay-as-you-go prices for Switzerland North (Azure Retail Prices API, December 2026):

| Item | Price | Free on Azure for Students |
| --- | --- | --- |
| PostgreSQL B1ms + 32 GB | about 0.02 EUR/h + 4.4 EUR/month, about 19 EUR/month | 750 h, 32 GB, 12 months, new Azure customers only |
| Registry Basic / Standard | 0.15 / 0.61 EUR/day | One Standard registry, 12 months, new customers only |
| AKS nodes, 2 x B2s | 2.3 EUR/day while running | Control plane only (free tier) |
| AKS stopped | public IP, about 0.11 EUR/day | No |
| ML compute DS2 v2 | 0.14 EUR/h while a job runs | No |

Check the subscription's **Free services** page in the portal before the first
deployment. If the Standard registry is listed there, set `registrySku = 'Standard'`
in `main.bicepparam`. If PostgreSQL is not listed, it costs about 19 EUR a month.

Cost Management does not list Azure for Students as a supported offer, so the
budget deployment may fail. The credit itself is a hard limit: resources stop
when it runs out. Watch the balance on the Azure Sponsorships page then.

## Deploy

Needs Azure CLI 2.53 or newer, logged in as the subscription owner (role
assignments need Owner).

```bash
az provider register --namespace Microsoft.ContainerService
az provider register --namespace Microsoft.DBforPostgreSQL
az provider register --namespace Microsoft.MachineLearningServices
az provider register --namespace Microsoft.ContainerRegistry
az provider register --namespace Microsoft.ManagedIdentity
az provider register --namespace Microsoft.OperationalInsights
az provider register --namespace Microsoft.Insights
az provider register --namespace Microsoft.KeyVault
az provider register --namespace Microsoft.Storage

az group create --name rg-gridcast --location switzerlandnorth

export GRIDCAST_PG_ADMIN_PASSWORD='<at least 12 characters>'
export GRIDCAST_CLIENT_IP="$(curl -s https://api.ipify.org)"   # optional
export GRIDCAST_BUDGET_EMAIL='<your address>'                   # optional

az deployment group what-if --resource-group rg-gridcast --parameters infra/main.bicepparam
az deployment group create  --resource-group rg-gridcast --parameters infra/main.bicepparam \
  --query properties.outputs
```

In PowerShell, set the variables with `$env:GRIDCAST_PG_ADMIN_PASSWORD = '...'`.

Keep the password: the server cannot show it again. Redeploying is safe and
changes only what differs.

## After the first deployment

GitHub repository variables (not secrets) from the outputs:

| Variable | Output |
| --- | --- |
| `AZURE_CLIENT_ID` | `azureClientId` |
| `AZURE_TENANT_ID` | `azureTenantId` |
| `AZURE_SUBSCRIPTION_ID` | `azureSubscriptionId` |

Workflows sign in with `azure/login@v2` and `permissions: id-token: write`.
Sign-in is allowed from the `main` branch and from jobs that use the GitHub
environment `azure`; create that environment in the repository settings.
Pull request jobs cannot sign in.

The database password goes into a GitHub secret for the workflows that need it.
The PostgreSQL firewall admits all Azure IP ranges, GitHub-hosted runners
included, plus `GRIDCAST_CLIENT_IP`.

## Kubernetes stage

```bash
export GRIDCAST_DEPLOY_AKS=true
az deployment group create --resource-group rg-gridcast --parameters infra/main.bicepparam
az aks get-credentials --resource-group rg-gridcast --name aks-gridcast
```

Stop the cluster when it is not needed and start it before a demo:

```bash
az aks stop  --resource-group rg-gridcast --name aks-gridcast
az aks start --resource-group rg-gridcast --name aks-gridcast
```

The cluster has no ingress: the API is exposed as a Service of type LoadBalancer.
Redeploying with `GRIDCAST_DEPLOY_AKS` unset leaves an existing cluster alone.

## Tear down

```bash
az group delete --name rg-gridcast
az keyvault purge --name <kv-gridcast-...>
```

Key Vault and the ML workspace are soft-deleted; purge them before redeploying
with the same names.
