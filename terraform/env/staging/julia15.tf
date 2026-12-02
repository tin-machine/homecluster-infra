variable "julia15_enabled" {
  type        = bool
  description = "Run the Julia 1.5 CPU decision model on staging."
  default     = false
}

variable "julia15_node_selector" {
  type        = map(string)
  description = "Optional site-specific worker labels for Julia 1.5."
  default     = {}
}

locals {
  julia15_name   = "julia15"
  julia15_image  = "docker.io/library/python@sha256:209c477b2d5268b578d813ae5a4668682b55252a5b32ad1148dd49e937119101"
  julia15_labels = { "app.kubernetes.io/name" = local.julia15_name }
  julia15_bootstrap = {
    for name in ["bootstrap.sh", "download.py"] :
    name => file("${path.module}/julia15/${name}")
  }
  julia15_resources = {
    requests = { cpu = "250m", memory = "1Gi", ephemeral-storage = "1Gi" }
    limits   = { cpu = "2", memory = "2Gi", ephemeral-storage = "2Gi" }
  }
}

resource "kubernetes_namespace_v1" "julia15" {
  count = var.julia15_enabled ? 1 : 0

  metadata {
    name   = "julia15-stg"
    labels = local.julia15_labels
  }
}

resource "kubernetes_config_map_v1" "julia15_bootstrap" {
  count = var.julia15_enabled ? 1 : 0

  metadata {
    name      = "bootstrap"
    namespace = kubernetes_namespace_v1.julia15[0].metadata[0].name
  }

  data = local.julia15_bootstrap
}

resource "kubernetes_deployment_v1" "julia15" {
  count = var.julia15_enabled ? 1 : 0

  metadata {
    name      = local.julia15_name
    namespace = kubernetes_namespace_v1.julia15[0].metadata[0].name
    labels    = local.julia15_labels
  }

  spec {
    replicas = 1

    selector {
      match_labels = local.julia15_labels
    }

    strategy {
      type = "Recreate"
    }

    template {
      metadata {
        labels      = local.julia15_labels
        annotations = { "bootstrap-sha256" = sha256(jsonencode(local.julia15_bootstrap)) }
      }

      spec {
        automount_service_account_token = false
        node_selector = merge(var.workload_node_selector, var.julia15_node_selector, {
          "kubernetes.io/arch" = "arm64"
          "kubernetes.io/os"   = "linux"
        })

        security_context {
          run_as_non_root = true
          run_as_user     = 65532
          run_as_group    = 65532
          fs_group        = 65532

          seccomp_profile {
            type = "RuntimeDefault"
          }
        }

        init_container {
          name    = "bootstrap"
          image   = local.julia15_image
          command = ["/bin/sh", "/bootstrap/bootstrap.sh"]

          env {
            name  = "HOME"
            value = "/work"
          }

          env {
            name  = "TMPDIR"
            value = "/work/tmp"
          }

          volume_mount {
            name       = "bootstrap"
            mount_path = "/bootstrap"
            read_only  = true
          }

          volume_mount {
            name       = "model"
            mount_path = "/work"
          }

          resources {
            requests = local.julia15_resources.requests
            limits   = local.julia15_resources.limits
          }

          security_context {
            allow_privilege_escalation = false
            read_only_root_filesystem  = true

            capabilities {
              drop = ["ALL"]
            }
          }
        }

        container {
          name    = "julia15"
          image   = local.julia15_image
          command = ["python", "-u", "-B", "-m", "julia15", "serve"]
          args = [
            "--root", "/work/model", "--host", "0.0.0.0", "--port", "8080",
            "--device", "cpu", "--dtype", "float32", "--threads", "2", "--cache-entries", "0",
          ]

          env {
            name  = "PYTHONPATH"
            value = "/work/site:/work/model/runtime"
          }

          port {
            name           = "http"
            container_port = 8080
          }

          volume_mount {
            name       = "model"
            mount_path = "/work"
            read_only  = true
          }

          startup_probe {
            period_seconds    = 2
            failure_threshold = 60
            http_get {
              path = "/health"
              port = "http"
            }
          }

          readiness_probe {
            period_seconds = 5
            http_get {
              path = "/health"
              port = "http"
            }
          }

          resources {
            requests = local.julia15_resources.requests
            limits   = local.julia15_resources.limits
          }

          security_context {
            allow_privilege_escalation = false
            read_only_root_filesystem  = true

            capabilities {
              drop = ["ALL"]
            }
          }
        }

        volume {
          name = "bootstrap"
          config_map {
            name = kubernetes_config_map_v1.julia15_bootstrap[0].metadata[0].name
          }
        }

        volume {
          name = "model"
          empty_dir {
            size_limit = "2Gi"
          }
        }
      }
    }
  }
}

resource "kubernetes_service_v1" "julia15" {
  count = var.julia15_enabled ? 1 : 0

  metadata {
    name      = local.julia15_name
    namespace = kubernetes_namespace_v1.julia15[0].metadata[0].name
    labels    = local.julia15_labels
  }

  spec {
    type     = "ClusterIP"
    selector = local.julia15_labels

    port {
      name        = "http"
      port        = 8080
      target_port = "http"
    }
  }
}
