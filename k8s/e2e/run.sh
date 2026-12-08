#!/usr/bin/env bash
# Canary end to end on kind with the same manifests as AKS:
#   1. the first rollout goes straight to stable and serves the model;
#   2. a new image passes the canary analysis and is promoted;
#   3. a canary that cannot reach the database is ready (the model loads) but fails
#      the analysis against stable; the rollout aborts and stable keeps serving.
# Needs: a kind cluster with Argo Rollouts, images gridcast:e2e-1 and gridcast:e2e-2
# loaded, the database migrated and seeded (k8s/e2e/seed.py), DATABASE_URL as the pods
# reach it, and the model in models/serving. Run from the repository root.
set -euo pipefail

NS=gridcast
ROLLOUT=gridcast-api
TIMEOUT=6m
export GRIDCAST_API_KEY=e2e-key
WRONG_URL="${DATABASE_URL/:gridcast@/:wrong-password@}"

deploy() { # image, database URL
  printf 'database-url=%s\napi-key=%s\n' "$2" "$GRIDCAST_API_KEY" > k8s/secrets.env
  (cd k8s && kustomize edit set image "gridcast=$1")
  kustomize build k8s | kubectl apply -f -
}

stable_image() {
  local hash
  hash=$(kubectl get rollout "$ROLLOUT" -n "$NS" -o jsonpath='{.status.stableRS}')
  kubectl get rs -n "$NS" -l "rollouts-pod-template-hash=$hash" \
    -o jsonpath='{.items[0].spec.template.spec.containers[0].image}'
}

last_analysis() {
  kubectl get analysisrun -n "$NS" --sort-by=.metadata.creationTimestamp \
    -o jsonpath='{.items[-1:].status.phase}'
}

# Smoke-check the public Service from outside the cluster.
check_public() { # expected model version
  local pid status=0
  kubectl port-forward -n "$NS" svc/gridcast-api 18080:80 > /dev/null &
  pid=$!
  for _ in $(seq 20); do curl -fs localhost:18080/healthz > /dev/null && break; sleep 1; done
  uv run gridcast smoke http://localhost:18080 --expect-version "$1" \
    --model-dir models/serving --require-model || status=$?
  kill "$pid" 2> /dev/null || true
  return "$status"
}

expect() { # what, actual, expected
  echo "$1: $2"
  if [ "$2" != "$3" ]; then
    echo "::error::$1 is '$2', expected '$3'"
    exit 1
  fi
}

echo "::group::1. First rollout"
deploy gridcast:e2e-1 "$DATABASE_URL"
kubectl argo rollouts status "$ROLLOUT" -n "$NS" --timeout "$TIMEOUT"
check_public e2e-1
echo "::endgroup::"

echo "::group::2. Canary of a new image passes the analysis"
deploy gridcast:e2e-2 "$DATABASE_URL"
kubectl argo rollouts status "$ROLLOUT" -n "$NS" --timeout "$TIMEOUT"
expect "analysis" "$(last_analysis)" Successful
expect "stable image" "$(stable_image)" gridcast:e2e-2
check_public e2e-2
echo "::endgroup::"

echo "::group::3. Canary without the database fails the analysis and is aborted"
deploy gridcast:e2e-2 "$WRONG_URL"
if kubectl argo rollouts status "$ROLLOUT" -n "$NS" --timeout "$TIMEOUT"; then
  echo "::error::the broken canary was promoted"
  exit 1
fi
expect "aborted" "$(kubectl get rollout "$ROLLOUT" -n "$NS" -o jsonpath='{.status.abort}')" true
expect "analysis" "$(last_analysis)" Failed
expect "stable image" "$(stable_image)" gridcast:e2e-2
# The aborted canary pod is scaled down after abortScaleDownDelaySeconds (30 s).
stable=$(kubectl get rollout "$ROLLOUT" -n "$NS" -o jsonpath='{.status.stableRS}')
for _ in $(seq 60); do
  others=$(kubectl get pods -n "$NS" -o name \
    -l "app.kubernetes.io/name=gridcast-api,rollouts-pod-template-hash!=$stable")
  [ -z "$others" ] && break
  sleep 2
done
expect "pods outside stable" "${others:-none}" none
check_public e2e-2
kubectl argo rollouts get rollout "$ROLLOUT" -n "$NS"
echo "::endgroup::"
