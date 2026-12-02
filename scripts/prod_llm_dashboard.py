"""Grafana panels for the local llama.cpp scrape and its matching node exporter."""

import json
from string import ascii_uppercase

from prod_host_monitoring_dashboard import panel

DASHBOARD_FILE = "local-llm-overview.json"
UID = "local-llm-overview"
LLM = '{job="local-llm"}'


def _series(number: int, title: str, unit: str, *queries: tuple[str, str]) -> dict:
    expr, legend = queries[0]
    result = panel(number, title, expr, unit, legend=legend)
    result["targets"].extend(
        {"refId": ref, "expr": expr, "legendFormat": legend}
        for ref, (expr, legend) in zip(ascii_uppercase[1:], queries[1:])
    )
    return result


def _llm_rate(metric: str) -> str:
    return f"rate(llamacpp:{metric}{LLM}[5m])"


def _host_panels(node_name: str) -> list[dict]:
    label = 'job="staging-node-exporter",node_name=' + json.dumps(node_name)
    node = "{" + label + "}"
    idle = "{" + label + ',mode="idle"}'
    disk = "{" + label + ',mountpoint=~"/|/var/lib/rancher/k3s"}'
    net = "{" + label + ',device!~"lo|veth.*|cali.*|cni.*|flannel.*"}'
    return [
        panel(7, "Host CPU busy", f"100 * (1 - avg(rate(node_cpu_seconds_total{idle}[5m])))",
              "percent", legend="CPU"),
        panel(8, "Host memory used",
              f"100 * (1 - node_memory_MemAvailable_bytes{node} / node_memory_MemTotal_bytes{node})",
              "percent", legend="RAM"),
        panel(9, "Host filesystem available", f"node_filesystem_avail_bytes{disk}",
              "bytes", legend="{{mountpoint}}"),
        _series(10, "Host network traffic", "Bps",
                (f"rate(node_network_receive_bytes_total{net}[5m])", "{{device}} receive"),
                (f"rate(node_network_transmit_bytes_total{net}[5m])", "{{device}} transmit")),
    ]


def dashboard(node_name: str = "") -> dict:
    prompt = _llm_rate("prompt_tokens_total")
    cached = _llm_rate("prompt_tokens_cached_total")
    output = _llm_rate("tokens_predicted_total")
    prompt_seconds = _llm_rate("prompt_seconds_total")
    output_seconds = _llm_rate("tokens_predicted_seconds_total")
    all_prompt = f"({prompt} + {cached})"

    status = panel(1, "Metrics scrape (1 = reachable)", "up" + LLM, "short", kind="stat")
    status["targets"][0].update(instant=True, range=False)
    status["description"] = "Shows whether Prometheus could read the llama.cpp metrics endpoint."
    requests = _series(2, "Processing and waiting requests", "short",
                       ("llamacpp:requests_processing" + LLM, "Processing"),
                       ("llamacpp:requests_deferred" + LLM, "Waiting"))
    requests["description"] = "Counts sampled every 15 seconds. Short waits can fall between scrapes."
    throughput = _series(3, "Token throughput (tokens/s, 5m)", "short",
                         (prompt, "New input"), (cached, "Cached input"), (output, "Output"))
    throughput["description"] = "Tokens per wall-clock second, including idle time."
    speed = _series(4, "Active processing speed (tokens/s, 5m)", "short",
                    (f"{prompt} / ({prompt_seconds} > 0)", "New input"),
                    (f"{output} / ({output_seconds} > 0)", "Generation"))
    speed["description"] = "Token counts divided by the corresponding processing time."
    cache = panel(5, "Input tokens reused from cache (5m)",
                  f"100 * {cached} / ({all_prompt} > 0)", "percent", legend="Cache reuse")
    context = panel(6, "Longest observed sequence (tokens)",
                    "llamacpp:n_tokens_max" + LLM, "short", legend="Input + output")
    context["description"] = "High-water mark reported by llama.cpp since its last start."
    panels = [status, requests, throughput, speed, cache, context]
    if node_name:
        panels.extend(_host_panels(node_name))
    return {
        "uid": UID, "title": "Local LLM", "tags": ["staging", "llm", "llama.cpp"],
        "schemaVersion": 39, "version": 1, "editable": False,
        "timezone": "browser", "refresh": "30s", "time": {"from": "now-6h", "to": "now"},
        "panels": panels,
    }
