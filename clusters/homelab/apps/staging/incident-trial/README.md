# Staging incident trial

One Grafana rule observes the staging telemetry scrape. The receiver records the proposed Issue and Slack actions in SQLite. This stage has no external delivery credentials. Each recurrence uses the same logical incident ID. The database lives on a single-writer PVC.

1. Verify staging cluster identity and namespace, then apply this directory with `kubectl apply -k`. Keep the PVC across restarts.
2. Provision the folder, webhook contact point and managed rule from `grafana.json` in that order using the Grafana provisioning API. Check existing UIDs before creation. The rule uses its own contact point. The default notification policy is unaffected.
3. Optionally supply the site-local chat completions URL in ConfigMap `incident-trial-site`, key `local-chat-url`, and a site NetworkPolicy allowing only that address and port. Configure before starting the Pod. Failed generation uses a local static template.
4. For read-only receipt counts run `kubectl -n observability-stg exec deploy/incident-trial -- python3 /app/receiver.py summary`.
5. To stop the trial, remove the dedicated rule, then its contact point. Scale down the receiver; preserve the PVC for inspection.

The NAS collector requires the restricted SSH command to read both kernel protocol versions and counters in order (`cat /proc/fs/nfsd/versions && cat /proc/net/rpc/nfsd`). Legacy counters remain readable. Update the server-side forced command separately before testing disabled NFSv4 on a live NAS.
