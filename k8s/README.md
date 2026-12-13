# Kubernetes

The API runs on AKS as an [Argo Rollouts](https://argoproj.github.io/argo-rollouts/) `Rollout`
with a canary step. The same Kustomize manifests are deployed by the `deploy` workflow to AKS
and by the `ci` job `k8s` to a kind cluster.

| File | What |
|---|---|
| `namespace.yaml` | Namespace `gridcast`, Pod Security `restricted` enforced |
| `rollout.yaml` | API, 2 replicas, canary strategy, probes, resources, hardening |
| `analysis.yaml` | `AnalysisTemplate` `gridcast-smoke`: a Job running `gridcast smoke` |
| `services.yaml` | `gridcast-api` (LoadBalancer, public), `gridcast-api-stable`, `gridcast-api-canary` |
| `pdb.yaml` | At most one API pod disrupted at a time |
| `kustomization.yaml` | Secret from `secrets.env`, Argo Rollouts kinds taught to kustomize |
| `e2e/` | The kind test: seed data, three rollouts |

## Canary

A change of the pod template (new image, new model, changed secret) starts a canary:

1. One canary pod starts next to the two stable ones (`maxSurge: 1`, `maxUnavailable: 0`).
   It takes traffic only once `/readyz` passes: the baked-in model loaded and produced a
   trial forecast.
2. At weight 50 the canary and one stable pod serve the public Service; Argo Rollouts points
   `gridcast-api-canary` at canary pods only and `gridcast-api-stable` at stable pods only.
3. The analysis runs `gridcast smoke http://gridcast-api-canary --baseline http://gridcast-api-stable`
   three times, 20 s apart, from the canary's own image. It fails if the canary
   - serves another model version or another model than the one in its image;
   - breaks the forecast contract (intervals of the local day, finite, P10 <= P50 <= P90);
   - answers worse than stable on the same database: a fallback or a 503 where stable
     serves the model (e.g. a wrong database password: the pod is ready, forecasts are not).
4. Passed: the canary becomes stable and the old pods go. Failed, or not ready within
   10 minutes (`progressDeadlineAbort`): the rollout is aborted, the canary scaled down,
   stable keeps serving and the `deploy` run fails.

The separate canary Service matters: behind one shared Service kube-proxy would send the
analysis to a stable pod about half the time, and the version check would fail at random.

The canary checks that the new image works. Whether a new model is better is decided
before it gets here: the gate in Azure ML, then the shadow period (stage 7).

Useful commands:

```bash
kubectl argo rollouts get rollout gridcast-api -n gridcast --watch
kubectl argo rollouts abort gridcast-api -n gridcast     # stop a canary by hand
kubectl argo rollouts retry rollout gridcast-api -n gridcast
# Which version answers the public address (canary and stable alternate during step 2):
for i in $(seq 20); do curl -s -H "X-API-Key: $KEY" "http://$IP/v1/model" | jq -r .version; done | sort | uniq -c
```

To go back to an earlier model, run `deploy` with that registry version as input: it builds
or reuses that image and sends it through the same canary.

## Resources

Measured with the 10-year v1 model in the production image, read-only root filesystem:

| Process | Memory | Notes |
|---|---|---|
| API idle, after startup | 150 MiB | ready about 2 s after start |
| API peak | 175 MiB | 246 requests, 8 concurrent: forecasts computed for 40 past days, windows, metrics |
| `gridcast smoke` (analysis job) | 180 MiB | the CLI imports the whole package |

| Container | Requests | Limits |
|---|---|---|
| API | 100m CPU, 256 Mi | 1 CPU, 384 Mi |
| Analysis job | 50m CPU, 192 Mi | 0.5 CPU, 256 Mi |

During a canary the cluster holds three API pods and one analysis pod: about 1 GiB of
requests on one DS2_v2 node (2 vCPU, 7 GiB, about 5 GiB allocatable next to the system pods).
Topology spread is `ScheduleAnyway`, so all pods share the one node.

## Security and simplifications

- Pods run as uid 10001 with a read-only root filesystem, no capabilities, seccomp
  `RuntimeDefault` and no service-account token; the namespace enforces Pod Security `restricted`.
- `enableServiceLinks: false`: Kubernetes would otherwise set `GRIDCAST_API_PORT=tcp://...`
  for the Service `gridcast-api`, which collides with the `GRIDCAST_API_PORT` setting.
- Secrets: `deploy` writes `k8s/secrets.env` from the GitHub secrets `GRIDCAST_DATABASE_URL`
  and `GRIDCAST_API_KEY` on the runner; kustomize turns it into a Secret named with a content
  hash. Nothing secret is in Git. The API talks to no Azure service, only to PostgreSQL with
  a password over TLS, so it needs no workload identity (AKS has it enabled for later use).
- **Plain HTTP without TLS is a conscious simplification.** The API is a Service of type
  LoadBalancer with a public IP and no ingress, so the `X-API-Key` header travels unencrypted.
  For production: TLS at a Gateway (e.g. Application Gateway for Containers) with a
  certificate, or at least `loadBalancerSourceRanges` limited to the clients' addresses.
- The canary's share of public traffic during the analysis (about half, for under a
  minute) sees whatever the canary answers. That is the price of testing with real pods.

## The deploy workflow

After a green `ci` on `main` (once the repository variable `DEPLOY_ENABLED=true`), after
`train` registered a model (called with that version; a `new_version` model waits for its
shadow period instead) and on demand:

1. **Model**: the version given as input, else the newest `stage=champion` in the Azure ML
   registry, else the newest version (the same rule as the gate's reference model).
   It is downloaded into `models/serving/` and baked into the image as `gridcast:<version>`.
2. **Image**: `<registry>/gridcast:<api>-<commit>-m<version>` (API semver from `pyproject.toml`),
   pushed to ACR; an existing tag is reused.
3. **Cluster stopped**: runs from `train` and manual runs start it (`start_cluster`,
   default `stop-after`), roll out, check, and stop it again, also when the rollout fails;
   `keep-running` leaves it on for a demo. Deploys after `ci` only push the image and leave
   the rollout pending. An absent cluster always ends the run here with a warning.
   Trade-off: while the cluster is stopped the API on AKS is offline; the daily pipeline,
   the database and the static site do not depend on it.
4. **Rollout**: migrations (`gridcast db upgrade`), Argo Rollouts controller install or
   upgrade, `kustomize build k8s | kubectl apply`, wait for the canary to finish.
5. **Journal**: a model that reaches AKS for the first time is recorded as `promoted`, an
   aborted canary as `rolled_back` (`gridcast journal decision`); the site's Decisions table
   and `/v1/decisions` show both.
6. **Check from outside**: `gridcast smoke` against the LoadBalancer IP from the runner.
   The job summary shows the address.

**Fallback when Azure ML is down.** Deploying depends on the Azure ML registry for the model.
If listing or downloading fails, or nothing is registered yet, `deploy` takes the model out
of the newest image in ACR, keeps its version, and says so as a warning and in the summary.
With no earlier image either, the run fails and the cluster keeps what it runs.

Settings, on top of those of `train`:

| Kind | Name | Purpose |
|---|---|---|
| variable | `DEPLOY_ENABLED` | `true` to deploy after every green `ci` on `main` and every scheduled `train` that registered a model |
| variable | `AKS_CLUSTER` | default `aks-gridcast` |
| secret | `GRIDCAST_API_KEY` | optional; without it `/v1/*` is open |

The managed identity is already Contributor on the resource group (AKS credentials,
Azure ML) and AcrPush on the registry; AKS pulls with its kubelet identity (AcrPull).

## Cost

AKS itself (`infra/README.md`): about 3.3 EUR/day with one DS2_v2 node running (only while
`train` or a manual `deploy` rolls out, see above), about
0.11 EUR/day for the outbound public IP while stopped. The LoadBalancer Service adds a
second public IP at about the same price, also while the cluster is stopped; deleting the
Service (or the namespace) releases it. Images in ACR fall within the included storage.

## In CI (kind)

The `k8s` job validates the rendered manifests with kubeconform (Argo Rollouts CRD schemas
included), starts kind, PostgreSQL with 400 synthetic days, trains a small model and builds
two images that differ only in the model version. `e2e/run.sh` then checks:

1. the first rollout becomes stable and serves the model from outside the cluster;
2. a new image passes the analysis and becomes stable;
3. a canary with a wrong database password is ready but fails the analysis against stable;
   the rollout aborts and the public Service keeps answering with the previous pods.

The job is also the recipe for a local cluster.
