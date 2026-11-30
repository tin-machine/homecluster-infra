terraform {
  required_version = ">= 1.7.0"

  backend "local" {}

  required_providers {
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "~> 3.0"
    }
  }
}

variable "kubeconfig_path" {
  type        = string
  description = "Path to the kubeconfig for the staging cluster."
}

variable "workload_node_selector" {
  type        = map(string)
  description = "Node selector for staging worker nodes."
}

provider "kubernetes" {
  config_path = var.kubeconfig_path
}
