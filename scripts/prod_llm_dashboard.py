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


def dashboard(node_name: str = "", *, desktop: bool = False) -> dict:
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
    panels.extend(_details(len(panels) + 1))
    if desktop:
        panels.extend(_gpu(len(panels) + 1))
    return {
        "uid": UID, "title": "Local LLM", "tags": ["staging", "llm", "llama.cpp"],
        "schemaVersion": 39, "version": 1, "editable": False,
        "timezone": "browser", "refresh": "30s", "time": {"from": "now-6h", "to": "now"},
        "panels": panels,
    }


# Use the existing desktop scrape. The inference node has a separate host exporter.
DESKTOP = '{job="ubuntu-desktop-node-exporter"}'
PI_FILE = "pi-coding-agent.json"


def _details(first):
    return [
        _series(first, "Server throughput gauges (tokens/s)", "short",
                ("llamacpp:prompt_tokens_seconds" + LLM, "Prompt"),
                ("llamacpp:predicted_tokens_seconds" + LLM, "Generation")),
        panel(first + 1, "Decode calls / sec", _llm_rate("n_decode_total"), "short",
              legend="Decode"),
        panel(first + 2, "Mean busy slots per decode",
              "llamacpp:n_busy_slots_per_decode" + LLM, "short", legend="Busy slots"),
        _series(first + 3, "Speculative decoding (per second)", "short",
                (_llm_rate("spec_decode_num_draft_tokens_total"), "Draft tokens"),
                (_llm_rate("spec_decode_num_accepted_tokens_total"), "Accepted tokens"),
                (_llm_rate("spec_decode_num_drafts_total"), "Verification steps")),
    ]


def _gpu(first):
    def metric(suffix):
        return "hc_llm_gpu_" + suffix + DESKTOP
    rows = [
        ("GPU and memory utilization", "percent", ("busy_percent", "GPU"), ("memory_busy_percent", "Memory")),
        ("VRAM", "bytes", ("used_bytes", "Used"), ("free_bytes", "Free"), ("total_bytes", "Total")),
        ("GPU temperature", "celsius", ("temperature_celsius", "GPU")),
        ("GPU power", "watt", ("power_watts", "Board"), ("limit_watts", "Limit")),
        ("GPU clocks", "hertz", ("graphics_hertz", "Graphics"), ("memory_hertz", "Memory")),
        ("GPU fan", "percent", ("fan_percent", "Fan")),
    ]
    fresh = ' and on(instance) (time() - ' + metric("timestamp_seconds") + ' < 120)'
    result = [_series(first + i, title, unit, *((metric(key) + fresh, legend) for key, legend in pairs))
              for i, (title, unit, *pairs) in enumerate(rows)]
    result.append(panel(first + 6, "GPU sample age", "time() - " + metric("timestamp_seconds"),
                        "s", legend="Age"))
    result.append(panel(first + 7, "GPU collection (1 = OK)", metric("success") + fresh,
                        "short", legend="Collection"))
    return result


def pi_dashboard():
    def metric(suffix):
        if suffix in {"success", "timestamp_seconds"}:
            return "hc_pi_goal_" + suffix + DESKTOP
        return "hc_pi_goal_" + suffix + DESKTOP[:-1] + ',dataset=~"$dataset"}'
    def grouped(suffix):
        return "sum by (model,stage) (" + metric(suffix) + ")"
    def stat(number, title, expr, unit="short", legend="{{model}} · {{stage}}"):
        item = panel(number, title, expr, unit, legend=legend, kind="stat")
        item["targets"][0].update(instant=True, range=False)
        item["options"]["textMode"] = "value_and_name"
        return item
    avg = grouped("duration_seconds") + " / (" + grouped("timed_calls") + " > 0)"
    success = "100 * " + grouped("passed") + " / (" + grouped("tested") + " > 0)"
    energy = 'increase(hc_llm_gpu_energy_joules_total' + DESKTOP + '[$__range]) / 3600000'
    items = [
        stat(1, "初回実装のテスト通過率", success, "percent", "{{model}}"),
        stat(2, "判定できた初回実装数", grouped("tested"), legend="{{model}}"),
        stat(3, "修正の呼び出し回数", grouped("repairs"), legend="{{model}}"),
        stat(4, "レビュー指摘数", grouped("findings"), legend="{{model}}"),
        stat(5, "概算 API 費用（モデル・段階別）", grouped("cost_usd"), "currencyUSD"),
        stat(6, "平均呼び出し時間（計測分のみ）", avg, "s"),
        stat(7, "精算済み・ローカル呼び出し数", grouped("calls")),
        stat(8, "時間を計測できた件数", grouped("timed_calls")),
        stat(9, "共有 GPU の電力量（選択期間）", energy, "kwatth", "GPU"),
        stat(10, "共有 GPU の電気代（選択期間）", "(" + energy + ") * $rate_jpy", "currencyJPY", "GPU"),
        stat(11, "API 費用の合計", "sum(" + metric("cost_usd") + ")", "currencyUSD", "USD"),
        stat(12, "未精算の予約額", metric("reserved_usd"), "currencyUSD", "USD"),
        stat(13, "台帳集計の鮮度", "time() - " + metric("timestamp_seconds"), "s", "経過"),
        stat(14, "台帳集計（1 = 正常）", metric("success"), legend="集計"),
        stat(15, "初版テストの結果が不明な件数", grouped("unknown"), legend="{{model}}"),
        stat(16, "共有 GPU の計測時間（選択期間）",
             "increase(hc_llm_gpu_measured_seconds_total" + DESKTOP + "[$__range])", "s", "計測分"),
    ]
    for item in items:
        item["description"] = ("共有 GPU 全体の観測区間のみ。待機電力を含む。Pi 個別の消費分ではありません。"
                               if item["id"] in (9, 10, 16) else
                               "選択期間の終点での保存台帳の累計。goal は通常実行、comparison は初版比較、retry は同じ初版からの修正実験の追加分。未記録の結果や時間は集計対象外。")
    items[0]["description"] += " 初版の最初の固定テストに通った件数 ÷ 判定できた件数。Issue の完了率とは別です。"
    items[2]["description"] += " 修正を担当したモデル別。"
    items[3]["description"] += " レビューを担当したモデル別。"
    def rate(numerator, denominator):
        return f"100 * sum({metric(numerator)}) / (sum({metric(denominator)}) > 0)"

    # One denominator for all thresholds. A pass before N counts at N as well.
    for attempt in range(4):
        title = "初版" if not attempt else f"修正{attempt}回以内"
        item = stat(17 + attempt, f"Bonsai 累積テスト通過率（{title}）",
                    rate(f"retry_passed_{attempt}", "retry_samples"), "percent", title)
        item["description"] = ("新方式で判定を終えた初版のうち、この回数までにテストを通過した割合。"
                               "修正実験では保存済みの失敗した初版を再利用。Sol の修正は含めない。")
        items.append(item)
    for number, title, expr, unit, label, note in [
        (21, "Bonsai の判定済み初版数", "sum(" + metric("retry_samples") + ")",
         "short", "件", "累積通過率の分母。旧方式と試行中の初版を除く。"),
        (22, "Sol への移行率", rate("retry_sol", "retry_failed"), "percent", "移行",
         "初版のテストに失敗した判定済み候補のうち、Sol に修正を依頼した割合。レビュー後の修正は除く。"),
        (23, "Bonsai 修正時の回帰率", rate("retry_regressions", "retry_checks"),
         "percent", "回帰", "前回と失敗項目を比較できた修正のうち、新しい失敗が生じた割合。"),
        (24, "独立レビュー通過率", rate("review_accepted", "review_decided"),
         "percent", "通過", "判定が記録された初回の独立レビューのうち、方向が一致し指摘がなかった割合。再レビューと監査を除く。"),
    ]:
        item = stat(number, title, expr, unit, label)
        item["description"] = note + " 分母がない割合は未観測。"
        items.append(item)
    return {
        "uid": "pi-coding-agent", "title": "Pi Coding Agent", "tags": ["pi", "llm"],
        "schemaVersion": 39, "version": 1, "editable": False, "timezone": "browser",
        "refresh": "1m", "time": {"from": "now-24h", "to": "now"}, "panels": items,
        "templating": {"list": [{
            "name": "dataset", "label": "集計対象", "type": "custom", "query": "goal,comparison,retry",
            "includeAll": True, "multi": True, "allValue": ".*",
            "current": {"text": "All", "value": "$__all"},
            "options": [{"text": v, "value": v, "selected": False} for v in ("goal", "comparison", "retry")],
        }, {
            "name": "rate_jpy", "label": "電力単価（円/kWh）", "type": "textbox",
            "query": "40", "current": {"text": "40", "value": "40"}, "options": [],
        }]},
    }
