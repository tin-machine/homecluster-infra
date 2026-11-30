# Staging Julia 1.5

This Terraform root owns the Julia 1.5 CPU workload and its ClusterIP service.
Use the staging kubeconfig and a dedicated local backend state file for this root.
The staging observability root has its own state and can be applied independently.

The Deployment runs one replica on ARM64 Linux workload nodes. Initializing a new
Pod downloads the pinned Python wheel and model revision. The model files and
Python dependencies survive container restarts in that Pod. A new Pod downloads
them again. The container requires no GPU and runs without a service account token.

Set `kubeconfig_path` to the staging kubeconfig and pass the staging worker
labels in `workload_node_selector`. Review the plan
for the namespace, ConfigMap, Deployment and ClusterIP Service before applying.
Use `julia15_enabled=false` to plan removal of this workload, including its namespace.

Inside the cluster, the API is available at
`http://julia15.julia15-stg.svc.cluster.local:8080`. Check `/health` and `/v1/info`
before testing a classification with `/v1/predict`.
