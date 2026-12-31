#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
import copy
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
FILTER_PATH = (
    REPO_ROOT
    / "ansible/openwrt/roles/openwrt_pxe_client_catalog/filter_plugins/openwrt_pxe_client_catalog.py"
)


def load_filter_module():
    spec = importlib.util.spec_from_file_location("openwrt_pxe_client_catalog", FILTER_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"failed to load {FILTER_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_k3s_stg_storage_vars() -> None:
    module = load_filter_module()
    hostvars = {
        "server1": {
            "ansible_host": "192.0.2.10",
            "k3s_local_storage_enabled": True,
            "k3s_local_storage_device": "/dev/disk/by-id/example-server-part1",
            "k3s_local_storage_node_password_sync_enabled": False,
            "k3s_local_storage_scrub_containerd_on_boot": True,
            "k3s_local_storage_scrub_containerd_confirm": "scrub-containerd-state",
            "k3s_server_node_taints": ["example.com/control-plane-only=true:NoSchedule"],
            "k3s_start_on_boot": False,
            "openwrt_pxe_client": {
                "enabled": True,
                "router": "router1",
                "roles": ["k3s_stg_server"],
                "overlay": {"id": "k3s_stg_server"},
            },
        },
        "agent1": {
            "ansible_host": "192.0.2.11",
            "k3s_agent": {
                "kubelet-arg": [
                    "container-log-max-size=10Mi",
                    "container-log-max-files=3",
                    "runtime-request-timeout=15m",
                ],
            },
            "k3s_local_storage_enabled": True,
            "k3s_local_storage_device": "/dev/disk/by-id/example-agent-part1",
            "k3s_local_storage_scrub_containerd_on_boot": True,
            "k3s_local_storage_scrub_containerd_confirm": "scrub-containerd-state",
            "k3s_start_on_boot": False,
            "openwrt_pxe_client": {
                "enabled": True,
                "router": "router1",
                "roles": ["k3s_stg_agent"],
                "overlay": {"id": "k3s_stg_agent1"},
            },
        },
        "host2": {
            "ansible_host": "192.0.2.12",
            "k3s_local_storage_enabled": True,
            "k3s_local_storage_device": "/dev/disk/by-id/example-storage-part1",
            "k3s_local_storage_scrub_containerd_on_boot": True,
            "k3s_local_storage_scrub_containerd_confirm": "scrub-containerd-state",
            "k3s_iscsi_session_enabled": True,
            "k3s_iscsi_session_portal": "192.0.2.100",
            "k3s_iscsi_session_target_iqn": "iqn.2023-10.com.example:storage",
            "k3s_iscsi_session_initiator_iqn": "iqn.2023-10.com.example:host",
            "k3s_iscsi_session_device_path": "/dev/sdb",
            "k3s_iscsi_session_node_startup": "true",
            "k3s_iscsi_session_open_iscsi_package": "true",
            "k3s_iscsi_session_discovery_timeout": 30,
            "k3s_iscsi_session_udev_settle_timeout": 30,
            "openwrt_pxe_client": {
                "enabled": True,
                "router": "router1",
                "roles": ["base", "k3s_stg_storage", "k3s_stg_agent"],
                "overlay": {"id": "k3s_stg_storage"},
            },
        },
        "gpu1": {
            "ansible_host": "192.0.2.13",
            "k3s_local_storage_enabled": True,
            "k3s_local_storage_device": "/dev/disk/by-id/example-gpu-part1",
            "rpi5_egpu_local_llm_enabled": True,
            "rpi5_egpu_llama_bind_host": "192.0.2.13",
            "rpi5_egpu_llama_context_size": 131072,
            "rpi5_egpu_llama_model_path": "/var/lib/llm-local/models/gemma4/example.gguf",
            "rpi5_egpu_llama_extra_args": [
                "--reasoning",
                "off",
                "--parallel",
                "1",
                "--cache-ram",
                "0",
            ],
            "openwrt_pxe_client": {
                "enabled": True,
                "router": "router1",
                "roles": ["base", "k3s_stg_storage", "k3s_stg_agent"],
                "overlay": {"id": "k3s_stg_gpu"},
            },
        },
    }

    hostvars["usb-agent"] = {
        "k3s_local_storage_enabled": True,
        "k3s_local_storage_device": "/dev/disk/by-id/usb-Example_Disk-part1",
        "k3s_local_storage_usb_swap_enabled": True,
        "k3s_local_storage_usb_swap_size_mib": 512,
        "k3s_local_storage_usb_data_size_mib": 10240,
        "openwrt_pxe_client": {
            "enabled": True, "router": "router1",
            "roles": ["k3s_stg_storage", "k3s_stg_agent"],
            "overlay": {"id": "usb-agent"},
        },
    }

    result = module.build_openwrt_pxe_client_catalog(
        hostvars,
        {"all": list(hostvars)},
        "router1",
        None,
        None,
        None,
        True,
        [],
        [],
        [],
        "224",
        "start4.elf",
        "192.0.2.1",
        "192.0.2.1",
        1,
    )
    client_vars = {
        (item["overlay_id"], item["role"]): item["vars"]
        for item in result["ansible_pull_client_vars"]
    }
    for role in ("k3s_stg_storage", "k3s_stg_agent"):
        usb = client_vars["usb-agent", role]
        assert usb["k3s_local_storage_usb_swap_enabled"] is True
        assert usb["k3s_local_storage_usb_swap_size_mib"] == 512
        assert usb["k3s_local_storage_usb_data_size_mib"] == 10240
        assert usb["k3s_local_storage_allow_format"] is False
        assert usb["k3s_local_storage_ephemeral_agent_data"] is False

    server = client_vars[("k3s_stg_server", "k3s_stg_server")]
    agent = client_vars[("k3s_stg_agent1", "k3s_stg_agent")]

    assert server["k3s_server"]["data-dir"] == "/var/lib/rancher/k3s"
    assert server["k3s_server"]["write-kubeconfig-mode"] == "0600"
    assert server["k3s_server"]["node-taint"] == [
        "example.com/control-plane-only=true:NoSchedule"
    ]
    assert server["k3s_local_storage_enabled"] is True
    assert server["k3s_local_storage_device"] == "/dev/disk/by-id/example-server-part1"
    assert server["k3s_local_storage_ephemeral_agent_data"] is False
    assert server["k3s_local_storage_node_password_sync_enabled"] is False
    assert server["k3s_local_storage_scrub_containerd_on_boot"] is True
    assert server["k3s_local_storage_scrub_containerd_confirm"] == "scrub-containerd-state"
    assert server["k3s_start_on_boot"] is False

    assert agent["k3s_agent"]["data-dir"] == "/var/lib/rancher/k3s"
    assert agent["k3s_agent"]["kubelet-arg"] == [
        "container-log-max-size=10Mi",
        "container-log-max-files=3",
        "runtime-request-timeout=15m",
    ]
    assert agent["k3s_local_storage_enabled"] is True
    assert agent["k3s_local_storage_device"] == "/dev/disk/by-id/example-agent-part1"
    assert agent["k3s_local_storage_ephemeral_agent_data"] is True
    assert agent["k3s_local_storage_scrub_containerd_on_boot"] is True
    assert agent["k3s_local_storage_scrub_containerd_confirm"] == "scrub-containerd-state"
    assert agent["k3s_start_on_boot"] is False
    assert "k3s_local_storage_node_password_sync_enabled" not in agent

    storage = client_vars[("k3s_stg_storage", "k3s_stg_storage")]
    agent_2 = client_vars[("k3s_stg_storage", "k3s_stg_agent")]
    gpu_agent = client_vars[("k3s_stg_gpu", "k3s_stg_agent")]

    assert storage["k3s_local_storage_enabled"] is True
    assert storage["k3s_local_storage_device"] == "/dev/disk/by-id/example-storage-part1"
    assert storage["k3s_local_storage_ephemeral_agent_data"] is False
    assert storage["k3s_local_storage_scrub_containerd_on_boot"] is True
    assert storage["k3s_iscsi_session_enabled"] is True
    assert storage["k3s_iscsi_session_portal"] == "192.0.2.100"
    assert "k3s_agent" not in storage
    assert "k3s_server" not in storage
    assert "k3s_start_on_boot" not in storage

    assert agent_2["k3s_agent"]["data-dir"] == "/var/lib/rancher/k3s"
    assert "kubelet-arg" not in agent_2["k3s_agent"]
    assert gpu_agent["k3s_agent"]["data-dir"] == "/var/lib/rancher/k3s"
    assert gpu_agent["rpi5_egpu_local_llm_enabled"] is True
    assert gpu_agent["rpi5_egpu_llama_bind_host"] == "192.0.2.13"
    assert gpu_agent["rpi5_egpu_llama_context_size"] == 131072
    assert (
        gpu_agent["rpi5_egpu_llama_model_path"]
        == "/var/lib/llm-local/models/gemma4/example.gguf"
    )
    assert gpu_agent["rpi5_egpu_llama_extra_args"] == [
        "--reasoning",
        "off",
        "--parallel",
        "1",
        "--cache-ram",
        "0",
    ]


def test_k3s_production_server_and_storage_vars() -> None:
    module = load_filter_module()
    hostvars = {
        "prod-node": {
            "ansible_host": "192.0.2.30",
            "k3s_release_version": "v1.35.4+k3s1",
            "k3s_iscsi_session_enabled": True,
            "k3s_iscsi_session_portal": "192.0.2.100",
            "k3s_iscsi_session_target_iqn": "iqn.2026-10.example:prod-node",
            "k3s_iscsi_session_initiator_iqn": "iqn.2026-10.example:initiator",
            "k3s_iscsi_session_device_path": "/dev/disk/by-path/ip-192.0.2.100:3260-iscsi-iqn.2026-10.example:prod-node-lun-1",
            "k3s_local_storage_enabled": True,
            "k3s_local_storage_device": "/dev/disk/by-path/ip-192.0.2.100:3260-iscsi-iqn.2026-10.example:prod-node-lun-1-part1",
            "openwrt_pxe_client": {
                "enabled": True,
                "router": "router1",
                "stage": "prod",
                "roles": ["base", "k3s_prd_storage", "k3s_prd_server"],
                "overlay": {"id": "prod-node"},
            },
        }
    }
    result = module.build_openwrt_pxe_client_catalog(
        hostvars, {"all": ["prod-node"]}, "router1"
    )
    client_vars = {
        (item["overlay_id"], item["role"]): item["vars"]
        for item in result["generated_ansible_pull_client_vars"]
    }
    storage = client_vars[("prod-node", "k3s_prd_storage")]
    server = client_vars[("prod-node", "k3s_prd_server")]
    assert storage["k3s_iscsi_session_enabled"] is True
    assert storage["k3s_local_storage_enabled"] is True
    assert storage["k3s_local_storage_device"].endswith("-part1")
    assert storage["k3s_local_storage_node_password_sync_enabled"] is False
    assert storage["k3s_local_storage_allow_format"] is True
    assert "k3s_server" not in storage
    assert server["k3s_release_version"] == "v1.35.4+k3s1"
    assert server["k3s_build_cluster"] is False
    assert server["k3s_control_node"] is True
    assert server["k3s_flannel_backend"] == "vxlan"
    assert server["k3s_flannel_mtu"] == 1400
    assert server["k3s_server"]["node-ip"] == "192.0.2.30"
    assert server["k3s_server"]["write-kubeconfig-mode"] == "0644"
    assert "k3s_iscsi_session_target_iqn" in server


def test_host_specific_tftp_artifacts() -> None:
    module = load_filter_module()
    hostvars = {
        "node1": {
            "ansible_host": "192.0.2.20",
            "openwrt_pxe_client": {
                "enabled": True,
                "router": "router1",
                "stage": "stg",
                "pxe_host": {
                    "board_hash": "abcdef12",
                    "rpi5_kernel_image": "kernel8-nvidia.img",
                    "rpi5_initramfs": "initramfs-pxe-v8-nvidia.img",
                    "rpi5_device_tree": "bcm2712-rpi-5-b-nvidia.dtb",
                    "rpi5_pciex1_enabled": True,
                },
            },
        },
    }
    result = module.build_openwrt_pxe_client_catalog(
        hostvars,
        {"all": ["node1"]},
        "router1",
        None,
        None,
        None,
        True,
        [],
        [],
        [],
        "224",
        "start4.elf",
        "192.0.2.1",
        "192.0.2.1",
        1,
    )
    [pxe_host] = result["pxe_hosts"]
    assert pxe_host["board_hash"] == "abcdef12"
    assert pxe_host["rpi5_kernel_image"] == "kernel8-nvidia.img"
    assert pxe_host["rpi5_initramfs"] == "initramfs-pxe-v8-nvidia.img"
    assert pxe_host["rpi5_device_tree"] == "bcm2712-rpi-5-b-nvidia.dtb"
    assert pxe_host["rpi5_pciex1_enabled"] is True


def test_picoclaw_base_vars_are_host_scoped() -> None:
    module = load_filter_module()
    hostvars = {
        "picoclaw-node": {
            "openwrt_pxe_client": {
                "enabled": True,
                "router": "router1",
                "roles": ["base"],
                "overlay": {"id": "picoclaw-node"},
            },
            "picoclaw": {"enabled": True, "install": True, "service": True},
        },
        "plain-node": {
            "openwrt_pxe_client": {
                "enabled": True,
                "router": "router1",
                "roles": ["base"],
                "overlay": {"id": "plain-node"},
            },
        },
    }
    result = module.build_openwrt_pxe_client_catalog(
        hostvars,
        {"all": ["picoclaw-node", "plain-node"]},
        "router1",
    )
    client_vars = {
        (item["overlay_id"], item["role"]): item["vars"]
        for item in result["generated_ansible_pull_client_vars"]
    }

    assert client_vars[("picoclaw-node", "base")]["picoclaw"] == {
        "enabled": True,
        "install": True,
        "service": True,
    }
    assert ("plain-node", "base") not in client_vars


def test_staging_persistent_server_format_boundary() -> None:
    module = load_filter_module()
    base = {
        "ansible_host": "192.0.2.10",
        "k3s_local_storage_enabled": True,
        "k3s_local_storage_device": "/dev/disk/by-id/fixture-part1",
        "openwrt_pxe_client": {
            "enabled": True, "router": "router1", "stage": "stg",
            "roles": ["base", "k3s_stg_storage", "k3s_stg_server"],
        },
    }

    def build(host):
        result = module.build_openwrt_pxe_client_catalog(
            {"fixture-server": host}, {"all": ["fixture-server"]}, "router1"
        )
        return {item["role"]: item["vars"] for item in result["ansible_pull_client_vars"]}

    flags = (
        "k3s_local_storage_allow_format",
        "k3s_local_storage_force_format",
        "k3s_local_storage_ephemeral_agent_data",
    )
    for role, values in build(base).items():
        if role in {"k3s_stg_storage", "k3s_stg_server"}:
            assert all(values.get(key) is False for key in flags), role

    # Disabling generation or omitting manual flags must not restore role defaults.
    for roles in (["k3s_stg_server"], ["k3s_stg_storage", "k3s_stg_server"]):
        host = copy.deepcopy(base)
        host["openwrt_pxe_client"]["roles"] = roles
        host["openwrt_pxe_client"]["ansible_pull"] = {
            "k3s_stg_storage_vars_enabled": False,
            "k3s_stg_server_vars_enabled": False,
            "extra_vars": {role: {"k3s_local_storage_enabled": True} for role in roles},
        }
        before = copy.deepcopy(host)
        values = build(host)
        assert set(values) == set(roles)
        assert all(values[role][key] is False for role in roles for key in flags)
        assert host == before, "catalog changed the original host input"

    # Explicit initialization/ephemeral intent still belongs to prod and agents.
    for roles in (["k3s_prd_storage", "k3s_prd_server"], ["k3s_stg_storage", "k3s_stg_agent"]):
        host = copy.deepcopy(base)
        host.update({key: True for key in flags})
        host["openwrt_pxe_client"]["roles"] = roles
        host["openwrt_pxe_client"]["stage"] = "prod" if "k3s_prd_server" in roles else "stg"
        values = build(host)
        assert all(values[role][key] is True for role in roles for key in flags)

    # Existing explicit persistent settings remain valid, including manual vars.
    safe = copy.deepcopy(base)
    safe.update({key: False for key in flags})
    safe_vars = {"k3s_local_storage_enabled": True, **{key: False for key in flags}}
    for generated in (True, False):
        host = copy.deepcopy(safe)
        host["openwrt_pxe_client"]["ansible_pull"] = {
            "k3s_stg_storage_vars_enabled": generated,
            "extra_vars": {"k3s_stg_storage": safe_vars},
        }
        assert all(build(host)["k3s_stg_storage"][key] is False for key in flags)

    # Host input and the manual client-vars path must both reject format intent.
    for key in flags:
        host = copy.deepcopy(safe)
        host[key] = True
        try:
            build(host)
        except ValueError:
            pass
        else:
            raise AssertionError(f"persistent server accepted host flag: {key}")
        for role in ("k3s_stg_storage", "k3s_stg_server"):
            for unsafe in (True, "true", 1):
                host = copy.deepcopy(safe)
                host["openwrt_pxe_client"]["ansible_pull"] = {
                    f"{role}_vars_enabled": False,
                    "extra_vars": {role: {**safe_vars, key: unsafe}},
                }
                try:
                    build(host)
                except ValueError:
                    pass
                else:
                    raise AssertionError(f"persistent server accepted manual flag: {role}/{key}")


def test_staging_agent_snapshotter_requires_ext4() -> None:
    module = load_filter_module()
    host = {
        "k3s_local_storage_enabled": True,
        "k3s_local_storage_filesystem_type": "ext4",
    }

    def snapshotter(values):
        return module._build_k3s_stg_agent_vars("agent1", values, {}, "agent1")["k3s_agent"]["snapshotter"]

    assert snapshotter(host) == "native"
    assert snapshotter({**host, "k3s_agent_snapshotter": "overlayfs"}) == "overlayfs"
    for invalid in (
        {**host, "k3s_agent_snapshotter": "unknown"},
        {**host, "k3s_agent_snapshotter": "overlayfs", "k3s_local_storage_enabled": False},
        {**host, "k3s_agent_snapshotter": "overlayfs", "k3s_local_storage_filesystem_type": "f2fs"},
    ):
        try:
            snapshotter(invalid)
        except ValueError:
            pass
        else:
            raise AssertionError(f"unsafe snapshotter accepted: {invalid!r}")


def main() -> None:
    test_k3s_stg_storage_vars()
    test_k3s_production_server_and_storage_vars()
    test_host_specific_tftp_artifacts()
    test_picoclaw_base_vars_are_host_scoped()
    test_staging_persistent_server_format_boundary()
    test_staging_agent_snapshotter_requires_ext4()
    print("openwrt_pxe_client_catalog checks ok")


if __name__ == "__main__":
    main()
