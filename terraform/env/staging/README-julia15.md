# Staging Julia 1.5

Enable the Julia 1.5 CPU workload with `julia15_enabled = true` in the staging
site inputs. The standard staging Terraform plan includes its namespace,
ConfigMap, Deployment and ClusterIP service.

The Deployment runs one replica on ARM64 Linux workload nodes. Initializing a new
Pod downloads the pinned Python wheel and model revision. The model files and
Python dependencies survive container restarts in that Pod. A new Pod downloads
them again. The container requires no GPU and runs without a service account token.

Julia inherits `workload_node_selector` and accepts additional worker labels in
`julia15_node_selector`. When adopting an existing standalone installation,
transfer the four Julia resource addresses to the staging state before applying
the staging plan. Preserve their namespace, names and existing node selector.
Use `julia15_enabled=false` to plan removal of this workload, including its namespace.

Inside the cluster, the API is available at
`http://julia15.julia15-stg.svc.cluster.local:8080`. Check `/health` and `/v1/info`
before testing a classification with `/v1/predict`.
