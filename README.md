[![Generic badge](https://img.shields.io/badge/Environment-development-green.svg)](https://img.shields.io)

```yaml
tenantId: 6e06e42d-6925-47c6-b9e7-9581c7ca302a
subscription:
  id: ce96966b-c3ca-4151-b306-f34ce32ae485
  name: azp-cto-analytics-fcp-dev-vcx86-d-0FrMG8bZlEw
```

# cto-da3-adapt-gitops-dev

GitOps repository for the DA3 development environment. It uses an **ArgoCD App-of-Apps** pattern to declaratively manage all Kubernetes service deployments on AKS through Helm.

---

## Table of Contents

- [Architecture Overview](#architecture-overview)
- [App-of-Apps Pattern](#app-of-apps-pattern)
- [Repository Structure](#repository-structure)
- [Services](#services)
- [Adding a New Service](#adding-a-new-service)
- [GitHub Actions Workflows](#github-actions-workflows)
  - [Render Apps (render.yaml)](#render-apps)
- [Configuration Reference](#configuration-reference)

---

## Architecture Overview

```
┌────────────────────────────────────────────────────────────────┐
│                        GitHub Repository                       │
│                   (cto-da3-adapt-gitops-dev)                   │
└──────────────────────────────┬─────────────────────────────────┘
                               │  
                               ▼
┌────────────────────────────────────────────────────────────────┐
│          Bootstrap ArgoCD Application (00-bootstrap)           │
│                                                                │
│  - Applied once via kubectl (only manual step)                 │
│  - Watches sync-app/ folder                                    │
│  - Auto-syncs any Application manifest inside it               │
└──────────────────────────────┬─────────────────────────────────┘
                               │  manages
                               ▼
┌────────────────────────────────────────────────────────────────┐
│         Root ArgoCD Application (01-app-sync-dev)              │
│                                                                │
│  - Auto-updated by CI                                          │
│  - Points to services Helm chart                               │
│  - Merges values.yaml + all values-<service>.yaml files        │
│  - Renders child Application manifests                         │
└──────────────────────────────┬─────────────────────────────────┘
                               │  generates
                               ▼
┌────────────────────────────────────────────────────────────────┐
│                   Child ArgoCD Applications                    │
│                                                                │
│  Each points to its own Helm chart repo                        │
│  postgres ─► azpa-data-platform/cto-da3-helm-postgres.git      │
│  mlflow   ─► cto-da3-helm-mlflow.git                           │
│  grafana  ─► cto-da3-helm-grafana.git                          │
│  temporal ─► cto-da3-helm-temporal.git                         │
└──────────────────────────────┬─────────────────────────────────┘
                               │  deploys to
                               ▼
┌────────────────────────────────────────────────────────────────┐
│                AKS Cluster (aks-azp-cto-dev)                   │
│                                                                │
│  da3-gitops  │ da3-runner │ da3-mlflow │ da3-monitoring │ ...  │
└────────────────────────────────────────────────────────────────┘
```
---

## App-of-Apps Pattern

This repository implements the [ArgoCD App-of-Apps](https://argo-cd.readthedocs.io/en/stable/operator-manual/cluster-bootstrapping/#app-of-apps-pattern) pattern with three levels:

1. **Bootstrap Application** (`sync-app/bootstrap.yaml`). A lightweight ArgoCD `Application` that watches the `sync-app/` folder. This is the only resource that requires a one-time `kubectl apply` to the cluster. Once applied, it manages the root application entirely through Git.

2. **Root Application** (`sync-app/sync-app-dev.yaml`). It points to the `services/` Helm chart and its `valueFiles` list is built automatically by discovering all `values-*.yaml` files in `services/`. Managed by the bootstrap application (no manual `kubectl apply` needed).

3. **Child Applications** (`services/templates/`). The root application renders the `services/` Helm chart, which produces one ArgoCD `Application` resource per service. Each child application points to an external Git repository containing the actual Helm chart for that service (e.g., PostgreSQL, MLflow, Grafana).

This separation means:
- The **bootstrap app** ensures the root application is always in sync with Git, no manual cluster access required after initial setup.
- The **root app** controls *what* gets deployed and with *which configuration*. Its `valueFiles` list is auto-updated, so adding or removing a service requires no manual edits.
- The **child apps** control *how* each service is deployed via their own Helm charts.
- Changes to service configuration in this repo trigger ArgoCD to reconcile the child applications automatically.

All applications are deployed to the `da3-gitops` namespace and managed under the `dev-project` ArgoCD project. Sync policies enforce automated pruning, self-healing, and retry with exponential backoff.

### How Values Are Composed

The root application (`sync-app-dev.yaml`) references multiple Helm value files that are merged in order. The `valueFiles` list is **auto-updated**, which discovers all `values-*.yaml` files in `services/` and writes them into the manifest:

```yaml
# sync-app/sync-app-dev.yaml (do not edit manually)
spec:
  source:
    path: services
    helm:
      valueFiles:
        - values.yaml                        # Global defaults (ArgoCD config, tenant info)
        - values-argoproj.yaml               # Image Updater config
        - values-basechart.yaml              # Generic app deployments
        - values-mlflow.yaml                 # MLflow config
        - values-postgres.yaml               # PostgreSQL config
        - ...                                # Auto-discovered from services/
```

Helm merges these files top-down. The global `values.yaml` provides shared configuration (ArgoCD sync policy, cluster destination, tenant variables), while each `values-<service>.yaml` defines service-specific instances. The templates in `services/templates/` then iterate over these instances to produce one ArgoCD `Application` per enabled instance.

### Rendering Flow

```
bootstrap.yaml (applied once)
  │
  │  watches sync-app/ folder, auto-syncs contents
  ▼
sync-app-dev.yaml (auto-updated by CI)
  │
  │  references services/ Helm chart with merged values
  ▼
services/templates/*.yaml
  │
  │  iterates over <service>.instances
  │  skips instances where enabled: false
  ▼
Child ArgoCD Application manifests
  │
  │  each points to an external Helm chart repo
  │  (e.g. cto-da3-helm-postgres.git @ v0.3.1)
  │  with inline values from the values file
  ▼
Kubernetes resources deployed to AKS
```

For example, `services/templates/postgres/postgres.yaml` iterates over `.Values.postgres.instances`, and for each enabled instance it renders an ArgoCD `Application` that:
- Points to `cto-da3-helm-postgres.git` at the specified `version`.
- Passes the instance's `values` block as inline Helm values.
- Targets the instance's `namespace` on the AKS cluster.

### Sync Wave Ordering

ArgoCD [sync waves](https://argo-cd.readthedocs.io/en/stable/user-guide/sync-waves/) control the order in which child applications are deployed. This repository uses two wave levels:

| Wave   | Resources                                                                                    | Purpose                                                       |
|--------|----------------------------------------------------------------------------------------------|---------------------------------------------------------------|
| `100`  | K8s Resources                                                                                | Core resurces                                                 |
| `1000` | GHA Runner Controller, Image Updater, PostgresSQL, Grafana, Prometheus, Tempo, OpenTelemetry | Core infrastructure and monitoring                            |
| `2000` | Basechart, dbt, MLflow, Temporal, Langfuse, OAuth2 Proxy, Redis, GHA Runners                 | Application-layer services that depend on core infrastructure |

Lower waves are synced first, ensuring that foundational resources (namespaces, databases, monitoring) are available before dependent services start.

### Automated Image Updates

Several services configure the [ArgoCD Image Updater](https://argocd-image-updater.readthedocs.io/) to automatically detect new container images and update this repository. The flow is:

```
New image pushed to ACR
  │
  ▼
Image Updater detects new tag
  │
  ▼
Commits updated tag to values-<service>.yaml on main branch
  │
  ▼
ArgoCD detects Git change → syncs child application
```

Services that use this mechanism include MLflow, Basechart, dbt Docs, and OAuth2 Proxy. Each defines an `updater` block in its values file specifying the image name, update strategy, tag filter regex, and the write-back target path in this repository.

### Lifecycle of a Configuration Change

1. A developer opens a PR modifying a `values-<service>.yaml` file (e.g., bumping a chart version or changing resource limits).
2. The **Render Apps** workflow updates `sync-app-dev.yaml` (if `valueFiles` changed), renders Helm templates from both `main` and the PR branch, then posts a unified diff as a PR comment.
3. On merge, the **bootstrap application** detects the change in `sync-app/sync-app-dev.yaml` and syncs it to the cluster — no `kubectl apply` needed.
4. The root application re-renders the `services/` chart, producing updated child `Application` manifests.
5. ArgoCD syncs each affected child application, applying the new configuration to the AKS cluster.
6. If the sync fails, the retry policy (exponential backoff, 5 attempts) kicks in. Self-heal ensures any manual drift is reverted.

### Initial Bootstrap (One-Time Setup)

The bootstrap application is the only resource that requires manual cluster access:

```bash
kubectl apply -f sync-app/bootstrap.yaml
```

After this single command, the bootstrap application manages itself and the root application entirely through Git. No further `kubectl apply` or ArgoCD CLI commands are needed.

---

## Repository Structure

```
.
├── CODEOWNERS
├── README.md
├── .github/
│   └── workflows/
│       ├── render.yaml                          # PR diff workflow: renders & compares Helm templates
│       └── scripts/
│           ├── render.py                        # Recursively renders ArgoCD app templates via Helm
│           ├── diff_folder.py                   # Compares two rendered output folders
│           └── requirements.txt                 # Python dependencies (pyyaml, gitpython)
├── bootstrap/
│   └── bootstrap.yaml                           # Bootstrap ArgoCD Application (applied once, manages sync-app/)
├── sync-app/
│   └── sync-app-dev.yaml                        # Root ArgoCD Application (auto-generated, do not edit)
└── services/
    ├── Chart.yaml                               # Helm chart metadata (cto-da3-services v1.0.0)
    ├── values.yaml                              # Global defaults (ArgoCD config, tenant info, K8s resources)
    ├── values-<service>.yaml                    # Per-service value overrides (one per service)
    └── templates/
        ├── _helpers.tpl                         # Common Helm labels
        ├── resources.yaml                       # K8s namespace & identity resources (via k8s-resources chart)
        ├── argoproj/
        │   └── image-updater.yaml               # ArgoCD Image Updater application
        ├── basechart/
        │   └── basechart.yaml                   # Generic basechart applications
        ├── dbx/
        │   └── dbt.yaml                         # dbt documentation application
        ├── gha-runner/
        │   ├── 01.gha-runner-controller.yaml    # GitHub Actions runner controller
        │   └── 02.gha-runner.yaml               # GitHub Actions runner scale sets
        ├── langfuse/
        │   └── 02.langfuse-deploy.yaml          # Langfuse LLM observability
        ├── mlflow/
        │   └── 01.mlflow.yaml                   # MLflow experiment tracking
        ├── monitoring/
        │   ├── grafana.yaml                     # Grafana dashboards
        │   ├── prometheus.yaml                  # Prometheus + kube-prometheus-stack
        │   ├── opentelemetry-collector.yaml     # OpenTelemetry Collector
        │   └── tempo.yaml                       # Grafana Tempo (distributed tracing)
        ├── oauth2proxy/
        │   └── 01.oauth2-proxy.yaml             # OAuth2 Proxy for service authentication
        ├── postgres/
        │   └── postgres.yaml                    # PostgreSQL database
        ├── redis/
        │   ├── 01.redis-operator.yaml           # Redis Operator
        │   ├── 02.redis-cluster.yaml            # Redis Cluster
        │   ├── 02.redis-insight.yaml            # RedisInsight UI
        │   └── 03.redis-standalone.yaml         # Redis Standalone
        └── temporal/
            └── 01.temporal.yaml                 # Temporal workflow engine

```

---

## Services

Each service is defined by a **values file** (`services/values-<service>.yaml`) and one or more **templates** (`services/templates/<service>/`). The template renders an ArgoCD `Application` that points to the service's own Helm chart repository.

| Service | Values File | Namespace | Helm Chart Repository |
|---|---|---|---|
| ArgoCD Image Updater | `values-argoproj.yaml` | `da3-gitops` | `cto-da3-helm-image-updater` |
| Basechart (generic apps) | `values-basechart.yaml` | `da3-dev` | `cto-da3-adapt-basechart` |
| dbt Docs | `values-dbx.yaml` | `da3-dev` | `cto-da3-adapt-basechart` |
| GitHub Actions Runners | `values-gha-runner.yaml` | `da3-runner` | `cto-da3-helm-arc` / `cto-da3-helm-gha-runner` |
| Grafana | `values-grafana.yaml` | `da3-monitoring` | `cto-da3-helm-grafana` |
| Langfuse | `values-langfuse.yaml` | `da3-langfuse` | `cto-da3-helm-langfuse` |
| MLflow | `values-mlflow.yaml` | `da3-mlflow` | `cto-da3-helm-mlflow` |
| OAuth2 Proxy | `values-oauth2.yaml` | `da3-temporal` | `cto-da3-helm-oauth2-proxy` |
| OpenTelemetry Collector | `values-opentelemetry-collector.yaml` | `da3-monitoring` | `cto-da3-helm-opentelemetry-collector` |
| PostgreSQL | `values-postgres.yaml` | `da3-postgres` | `cto-da3-helm-postgres` |
| Prometheus | `values-prometheus.yaml` | `da3-monitoring` | `cto-da3-helm-prometheus` |
| Redis Operator | `values-redis.yaml` | `da3-redis` | `cto-da3-helm-redis-operator` |
| Redis Standalone | `values-redis.yaml` | `da3-redis` | `cto-da3-helm-redis-standalone` |
| Redis Cluster | `values-redis.yaml` | `da3-redis` | `cto-da3-helm-redis-cluster` |
| RedisInsight | `values-redis.yaml` | `da3-redis` | `cto-da3-helm-redisinsight` |
| Tempo | `values-tempo.yaml` | `da3-monitoring` | `cto-da3-adapt-grafana-tempo` |
| Temporal | `values-temporal.yaml` | `da3-temporal` | `cto-da3-helm-temporal` |
| K8s Resources | `values.yaml` | `da3-gitops` | `cto-da3-helm-k8s-resources` |

Services can be enabled/disabled per instance by setting `enabled: true/false` in their values file.

---

## Adding a New Service

1. Create a values file: `services/values-<service>.yaml` with the instance configuration.
2. Create a template: `services/templates/<service>/<name>.yaml` that renders an ArgoCD `Application` pointing to the service's Helm chart repository.
3. Open a PR — the [Render Apps](#render-apps) workflow will auto-generate an updated `sync-app-dev.yaml` with the new values file and show the Helm template diff.
4. Merge — the bootstrap application syncs the updated `sync-app-dev.yaml` to the cluster, ArgoCD picks up the change and deploys the new child application.

Removing a service works the same way: delete the `values-<service>.yaml` file and the CI will regenerate `sync-app-dev.yaml` without it.
---

## GitHub Actions Workflows

### Render Apps

- **File:** `.github/workflows/render.yaml`
- **Trigger:** Pull requests to `main` (changes in `services/`, `sync-app/`, or `.github/workflows/`)

This workflow provides a **Helm template diff preview** on every PR. It has four jobs:

```
            ┌──► render-main   ─┐
sync-apps ──┤                   ├──► compare
            └──► render-branch ─┘ 
```

1. **sync-apps**, reconciles the `valueFiles` list in `sync-app-dev.yaml` against the actual `values-*.yaml` files in `services/`. New files are added and deleted files are removed from the list. If anything changed, it commits the update to the PR branch.
2. **render-main**, checks out the `main` branch, clones all referenced Helm chart repos, and recursively renders the full set of Kubernetes manifests using `render.py`.
3. **render-branch**, does the same from the PR branch, passing `--branch` to override `targetRevision` so it renders with the proposed changes.
4. **compare**, downloads both rendered outputs, runs `diff_folder.py` to produce a unified diff, and posts it as a PR comment.

The `render.py` script works by:
- Parsing the root ArgoCD Application YAML.
- Cloning each referenced Git repository at the specified `targetRevision`.
- Running `helm template` with the inline values from each child Application spec.
- Recursively processing any nested ArgoCD Applications found in the output.

---

## Configuration Reference

### Global Values (`services/values.yaml`)

| Key                                    | Description                                                 |
|----------------------------------------|-------------------------------------------------------------|
| `argocd.project`                       | ArgoCD project name                                         |
| `argocd.destination.server`            | Target AKS cluster name                                     |
| `argocd.destination.namespace`         | Default deployment namespace                                |
| `argocd.syncPolicy.automated.prune`    | Automated prune, removes resources no longer defined in Git |
| `argocd.syncPolicy.automated.selfHeal` | Reverts manual cluster changes to match Git state           |
| `argocd.syncPolicy.retry.backoff`      | Exponential backoff (60s base, factor 2, max 15m)           |
| `argocd.syncPolicy.retry.limit`        | Backoff limit (5 attempts)                                  |
| `env`                                  | Environment identifier                                      |
| `tenantId`                             | Azure AD tenant ID                                          |
| `tenantNetworkResourceGroupName`       | Resource group for tenant networking                        |
| `tenantNetworkPrivateDnsZoneName`      | Private DNS zone for the tenant                             |
| `tenantNetworkTransitionalSubnetCidr`  | CIDR range for the transitional subnet                      |
| `tenantNetworkTransitionalSubnetName`  | Name of the transitional subnet                             |
| `k8sResources`                         | Namespace creation and managed identity bindings            |

### Per-Service Values (`services/values-<service>.yaml`)

Each file follows the pattern:

```yaml
<serviceKey>:
  instances:
    <instance-name>:
      enabled: true|false
      version: <chart-version>        # or targetRevision
      namespace: <target-namespace>
      values:
        # Helm values passed to the child chart
```
