#!/usr/bin/env bash
# Kind cluster "costcast" + Prometheus + OpenCost with Azure prices + labelled workloads.
# Then waits WAIT_MIN minutes for data and exports the allocation to gold.k8s_allocation.
# Remove everything with: make k8s-down
set -euo pipefail
cd "$(dirname "$0")/.."
WAIT_MIN=${WAIT_MIN:-15}
PY=${PY:-.venv/bin/python}

kind get clusters | grep -qx costcast || kind create cluster --config k8s/kind.yaml --wait 120s
kubectl config use-context kind-costcast >/dev/null

helm upgrade --install prometheus prometheus --repo https://prometheus-community.github.io/helm-charts \
  --version 31.0.2 --namespace prometheus-system --create-namespace -f k8s/prometheus-values.yaml --wait

# CPU and RAM prices from a Standard_D2s_v3 node (2 vCPU, 8 GiB) at the Azure retail price
$PY -m costcast opencost-values > k8s/opencost-values.generated.yaml
helm upgrade --install opencost opencost --repo https://opencost.github.io/opencost-helm-chart \
  --version 2.5.37 --namespace opencost --create-namespace -f k8s/opencost-values.generated.yaml --wait

kubectl apply -f k8s/workloads.yaml
kubectl wait --for=condition=available deploy --all -n site-01 -n site-02 --timeout=180s || true

echo "waiting ${WAIT_MIN} min for OpenCost to collect data..."
sleep $((WAIT_MIN * 60))
kubectl -n opencost port-forward svc/opencost 19003:9003 >/dev/null 2>&1 &
PF=$!
trap 'kill $PF 2>/dev/null || true' EXIT
sleep 6
$PY -m costcast k8s-export --url http://localhost:19003 --window "${WAIT_MIN}m"
