# Infrastructure

Bicep for everything GridCast runs on in Azure, deployed into one resource group
in Switzerland North. CI only lints and builds it; deploying is a manual step.

| Module | Resource | Notes |
| --- | --- | --- |
| `storage` | Storage account, `raw` container, static website | Raw snapshots, the Azure ML default datastore and the public site |
| `postgres` | PostgreSQL Flexible Server B1ms, 32 GB, database `gridcast` | Shared state, reachable while AKS is stopped |
| `ml` | Azure ML workspace, `cpu-cluster` (0 to 1 node) | Nodes exist only while a job runs |
| `registry` | Container registry | AKS pulls through its kubelet identity |
| `aks` | AKS, free control plane, 1 x DS2_v2 in Belgium Central, no ingress | Only with `GRIDCAST_DEPLOY_AKS=true`; the subscription allows no B-series AKS size |
| `github-identity` | Managed identity with GitHub OIDC credentials | Contributor on the group, AcrPush, Blob Data Contributor |
| `keyvault`, `monitoring` | Key Vault, Log Analytics, App Insights | Required by Azure ML; logs capped at 0.2 GB a day |
| `budget` | Monthly budget, alerts at 50/75/90 % and forecast 100 % | Only with `GRIDCAST_BUDGET_EMAIL` set |

## Cost

Pay-as-you-go prices for Switzerland North (Azure Retail Prices API, December 2026):

| Item | Price | Free on this subscription |
| --- | --- | --- |
| PostgreSQL B1ms + 32 GB | about 19 EUR/month | 750 h, 32 GB storage, 32 GB backup, 12 months |
| Registry Standard (Basic) | 0.61 (0.15) EUR/day | One Standard registry, 100 GB, 12 months |
| AKS node, 1 x DS2_v2 | about 3.3 EUR/day while running | Control plane only (free tier) |
| AKS stopped | public IP, about 0.11 EUR/day; the API's LoadBalancer IP about as much again | No |
| ML compute DS2 v2 | 0.14 EUR/h while a job runs | No |
| Static website (storage) | cents a month for storage and traffic | No |

The portal's **Free services** page lists both PostgreSQL B1ms and one Standard
registry, so the sizes here match that allowance; do not raise PostgreSQL above
B1ms or 32 GB. When the 12 months end, switch `registrySku` to `'Basic'`.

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
az provider register --namespace Microsoft.Web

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
| `AZURE_RESOURCE_GROUP` | `resourceGroup` |
| `AZURE_STORAGE_ACCOUNT` | `storageAccount` |

Workflows sign in with `azure/login@v2` and `permissions: id-token: write`.
Sign-in is allowed from the `main` branch and from jobs that use the GitHub
environment `azure`; create that environment in the repository settings.
Pull request jobs cannot sign in.

The database password goes into a GitHub secret for the workflows that need it.
The PostgreSQL firewall admits all Azure IP ranges, GitHub-hosted runners
included, plus `GRIDCAST_CLIENT_IP`. Workflows add no rules of their own. This is a
deliberate simplification: access rests on the password and TLS. Closing the server
to Azure ranges would need a VNet or fixed egress for Azure ML and AKS.

## Kubernetes stage

```bash
export GRIDCAST_DEPLOY_AKS=true
az deployment group create --resource-group rg-gridcast --parameters infra/main.bicepparam
az aks get-credentials --resource-group rg-gridcast --name aks-gridcast
```

`deploy` starts a stopped cluster for each new model from `train` and stops it again
afterwards, so it normally runs only for those minutes. To keep it on for a demo:

```bash
az aks stop  --resource-group rg-gridcast --name aks-gridcast
az aks start --resource-group rg-gridcast --name aks-gridcast
```

The cluster has no ingress: the API is exposed as a Service of type LoadBalancer.
Redeploying with `GRIDCAST_DEPLOY_AKS` unset leaves an existing cluster alone.
The `deploy` workflow installs Argo Rollouts and the API; after `az aks start`, run it
again to finish a rollout that was pending while the cluster was stopped
([`k8s/README.md`](../k8s/README.md)).

## Site

The `site` workflow exports the snapshot (`gridcast site-export`), builds `web/` and
uploads it to the storage account's static website (`$web`). It runs after every
full `daily` cycle, on pushes to `web/` and by hand; set the repository variable
`SITE_ENABLED=true` to turn the automatic runs on. The public address is the
`siteUrl` output.

Azure for Students only allows Belgium Central, Italy North, Austria East,
Switzerland North and France Central, and Static Web Apps is offered in none of
them. The static website has no `/api` proxy, so the site always shows the snapshot.

## Scheduler

GitHub's cron is best effort and has started `daily` 8-12 hours late. The
`scheduler` module adds one Consumption Logic App per slot that calls
`workflow_dispatch` at a fixed Brussels time: `daily` full at 07:15 and 11:30,
ingest only at 22:55 and 23:10, `watchdog` at 13:00. A few runs a day cost cents.

The GitHub token lives in Key Vault; each Logic App reads it with its managed identity.

1. Create a fine-grained personal access token: repository `MarkLenis/GridCast` only,
   permission **Actions: Read and write**.
2. Deploy (the whole template, or the module alone as here):

   ```bash
   kv=$(az keyvault list -g rg-gridcast --query "[0].name" -o tsv)
   az deployment group create -g rg-gridcast -f infra/modules/scheduler.bicep \
     -p location="$(az group show -n rg-gridcast --query location -o tsv)" name=gridcast \
        tags='{"project":"gridcast"}' keyVaultName="$kv" githubRepository=MarkLenis/GridCast
   ```

3. Store the token (the vault uses RBAC, so grant yourself write access first):

   ```bash
   az role assignment create --role "Key Vault Secrets Officer" \
     --assignee "$(az ad signed-in-user show --query id -o tsv)" \
     --scope "$(az keyvault show -n "$kv" --query id -o tsv)"
   az keyvault secret set --vault-name "$kv" -n github-dispatch-token --value "<token>"
   ```

4. Test one slot, then check that a `watchdog` run appears in GitHub Actions:

   ```bash
   az rest -m post -u "$(az resource show -g rg-gridcast -n logic-gridcast-watchdog \
     --resource-type Microsoft.Logic/workflows --query id -o tsv)/triggers/Schedule/run?api-version=2016-06-01"
   ```

5. `gh variable set SCHEDULER -b azure` so the late GitHub cron runs are skipped.
   Remove the variable to fall back to GitHub cron.

## Tear down

```bash
az group delete --name rg-gridcast
az keyvault purge --name <kv-gridcast-...>
```

Key Vault and the ML workspace are soft-deleted; purge them before redeploying
with the same names.
