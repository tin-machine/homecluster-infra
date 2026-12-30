# Secondary router telemetry

The staging receiver accepts RFC5424 TCP events from one logical device. An operator-owned ConfigMap named `router-telemetry-site` supplies `ROUTER_SITE` and `ROUTER_DEVICE` from inventory. Use test identities for a staging replay. The receiver forwards only heartbeat, link-up, link-down and service-failure to staging Loki. Loss during a network outage is expected.

Apply the receiver with `kubectl -n observability-stg apply -k .`. For an enrolled router, configure the Tailscale operator to expose the router-telemetry TCP Service to the authorized sender. Verify the tailnet grant and sender identity before enabling the sender. Use separate receiver identities for different sites.

The secondary appliance runs the explicitly tagged `router_telemetry` role in `ansible/openwrt/management.yml`. Supply `openwrt_router_telemetry_host` as the receiver's tailnet IPv4 address. The role installs Tailscale and requires enrollment before enabling forwarding. It converts local health events into fixed strings in memory. No DNS queries or original log lines leave the sender. Disable the service with the appliance's router-telemetry init script.
