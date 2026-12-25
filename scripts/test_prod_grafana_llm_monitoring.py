import json
import re
import unittest
from prod_prometheus_config_render import build_manifest
from prod_grafana_terraform_input import terraform_manifest
from prod_llm_dashboard import DASHBOARD_FILE, UID
from test_prod_outside_in_render import fixture

class LlmMonitoringTests(unittest.TestCase):
    def test_opt_in_only_changes_three_prometheus_objects(self):
        before=build_manifest(fixture())
        after=build_manifest(fixture(),llm_address="192.0.2.23")
        self.assertEqual(len(after["items"]),3)
        old={o["kind"]:o for o in before["items"]};new={o["kind"]:o for o in after["items"]}
        a=json.loads(old["ConfigMap"]["data"]["prometheus.json"])
        b=json.loads(new["ConfigMap"]["data"]["prometheus.json"])
        self.assertEqual(b["scrape_configs"][:-1],a["scrape_configs"])
        self.assertEqual(b["rule_files"],a["rule_files"]);self.assertEqual(b["alerting"],a["alerting"])
        job=b["scrape_configs"][-1]
        self.assertEqual(job["job_name"],"local-llm")
        self.assertEqual(job["static_configs"],[{"targets":["192.0.2.23:8080"]}])
        self.assertEqual(job["scrape_interval"],"15s");self.assertEqual(job["scrape_timeout"],"5s")
        self.assertEqual(job["sample_limit"],200)
        self.assertEqual(job["metric_relabel_configs"], [
            {"action": "keep", "source_labels": ["__name__"], "regex": "llamacpp:.*"},
        ])
        keep = job["metric_relabel_configs"][0]["regex"]
        for metric in ("requests_processing", "requests_deferred", "prompt_tokens_cached_total",
                       "spec_decode_num_accepted_tokens_per_pos_total"):
            self.assertIsNotNone(re.fullmatch(keep, "llamacpp:" + metric))
        self.assertIsNone(re.fullmatch(keep, "process_cpu_seconds_total"))
        self.assertEqual(new["NetworkPolicy"]["spec"]["egress"][:-1],old["NetworkPolicy"]["spec"]["egress"])
        self.assertEqual(new["NetworkPolicy"]["spec"]["egress"][-1],{"to":[{"ipBlock":{"cidr":"192.0.2.23/32"}}],"ports":[{"protocol":"TCP","port":8080}]})
        self.assertEqual(new["Deployment"]["spec"]["template"]["spec"],old["Deployment"]["spec"]["template"]["spec"])
        self.assertNotEqual(new["Deployment"]["spec"]["template"]["metadata"],old["Deployment"]["spec"]["template"]["metadata"])
        manifest=terraform_manifest(prometheus_site=fixture(),llm_address="192.0.2.23")
        self.assertEqual(len(manifest["items"]),8)
    def test_disabled_is_identical_and_invalid_targets_rejected(self):
        self.assertEqual(build_manifest(fixture()),build_manifest(fixture(),llm_address=""))
        build_manifest(fixture(),llm_address="100.100.1.1")
        for value in ["8.8.8.8","127.0.0.1","0.0.0.0","224.0.0.1","10.0.0.0/24","host.local"]:
            with self.assertRaises(ValueError):build_manifest(fixture(),llm_address=value)

    def test_llm_address_requires_prometheus_site(self):
        with self.assertRaises(ValueError):
            terraform_manifest(llm_address="192.0.2.23")

    def test_dashboard_uses_existing_staging_mount_and_only_the_matching_host(self):
        site = fixture()
        site["metrics_targets"] = [
            {"name": "llm-node", "target": "192.0.2.23:9100"},
            {"name": "other-node", "target": "192.0.2.24:9100"},
        ]
        before = terraform_manifest(prometheus_site=site)
        after = terraform_manifest(prometheus_site=site, llm_address="192.0.2.23")
        old_config, old_deployment = before["items"][:2]
        config, deployment = after["items"][:2]
        self.assertEqual(set(config["data"]) - set(old_config["data"]), {DASHBOARD_FILE})
        for key, value in old_config["data"].items():
            self.assertEqual(config["data"][key], value)
        dashboard = json.loads(config["data"][DASHBOARD_FILE])
        self.assertEqual(dashboard["uid"], UID)
        template = deployment["spec"]["template"]
        mounted = next(volume for volume in template["spec"]["volumes"]
                       if volume["name"] == "dashboards")
        self.assertIn({"key": DASHBOARD_FILE, "path": DASHBOARD_FILE},
                      mounted["configMap"]["items"])
        self.assertNotEqual(template["metadata"]["annotations"]["checksum/provisioning"],
                            old_deployment["spec"]["template"]["metadata"]["annotations"]["checksum/provisioning"])
        llm_panels = dashboard["panels"][:6]
        self.assertTrue(all('job="local-llm"' in target["expr"] for panel in llm_panels
                            for target in panel["targets"]))
        host_panels = dashboard["panels"][6:10]
        self.assertEqual(len(host_panels), 4)
        for panel in host_panels:
            for target in panel["targets"]:
                self.assertIn('job="staging-node-exporter",node_name="llm-node"', target["expr"])

    def test_dashboard_without_matching_exporter_only_shows_llm(self):
        site = fixture()
        site["metrics_targets"] = [{"name": "other-node", "target": "192.0.2.24:9100"}]
        manifest = terraform_manifest(prometheus_site=site, llm_address="100.100.1.1")
        dashboard = json.loads(manifest["items"][0]["data"][DASHBOARD_FILE])
        self.assertEqual(len(dashboard["panels"]), 10)
        for panel in dashboard["panels"]:
            self.assertEqual(panel["datasource"]["uid"], "prod-prometheus")
            self.assertEqual(len({target["refId"] for target in panel["targets"]}),
                             len(panel["targets"]))

    def test_llm_detail_and_pi_desktop_opt_in(self):
        site = fixture()
        result = terraform_manifest(prometheus_site=site, llm_address="192.0.2.23",
                                    desktop_host_address="192.0.2.24")
        cm, deploy = result["items"][:2]
        pi = json.loads(cm["data"]["pi-coding-agent.json"])
        llm = json.loads(cm["data"][DASHBOARD_FILE])
        self.assertEqual(pi["uid"], "pi-coding-agent")
        self.assertEqual(pi["templating"]["list"][1]["query"], "40")
        self.assertEqual(len(pi["panels"]), 24)
        self.assertEqual(pi["templating"]["list"][0]["query"], "goal,comparison,retry")
        for index, item in enumerate(pi["panels"][16:]):
            expr = item["targets"][0]["expr"]
            self.assertIn('dataset=~"$dataset"', expr)
            if index < 4:
                self.assertIn(f"hc_pi_goal_retry_passed_{index}", expr)
                self.assertIn("hc_pi_goal_retry_samples", expr)
            if index != 4:
                self.assertIn(" > 0)", expr)
                self.assertEqual(item["fieldConfig"]["defaults"]["unit"], "percent")
        self.assertEqual(len(llm["panels"]), 18)
        mounted = next(v for v in deploy["spec"]["template"]["spec"]["volumes"]
                       if v["name"] == "dashboards")
        self.assertIn({"key": "pi-coding-agent.json", "path": "pi-coding-agent.json"},
                      mounted["configMap"]["items"])
        for dash in (llm, pi):
            self.assertEqual(len(dash["panels"]), len({p["id"] for p in dash["panels"]}))
            for panel in dash["panels"]:
                self.assertEqual(panel["datasource"]["uid"], "prod-prometheus")
                for target in panel["targets"]:
                    if "hc_" in target["expr"]:
                        self.assertIn('job="ubuntu-desktop-node-exporter"', target["expr"])
        names = set(re.findall(r"llamacpp:[a-z_]+", json.dumps(llm)))
        self.assertEqual(len(names), 15)
        for args in ({"llm_address": "192.0.2.23"}, {"desktop_host_address": "192.0.2.24"},
                     {"llm_address": "192.0.2.23", "typevt_host_address": "192.0.2.24"}):
            disabled = terraform_manifest(prometheus_site=site, **args)
            self.assertNotIn("pi-coding-agent.json", disabled["items"][0]["data"])

if __name__=="__main__":unittest.main()
