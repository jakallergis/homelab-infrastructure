"""Check the edge settings and run the Certbot deploy hook with fake commands, without the LAN."""

import os
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
EDGE = yaml.safe_load((ROOT / "inventory/group_vars/edge.yml").read_text())
HOOK = ROOT / "roles/edge_tls/files/edge-haproxy-pem"


def test_staging_is_the_default():
    assert EDGE["edge_acme_staging"] is True


def test_the_certificate_is_the_lab_wildcard():
    assert EDGE["edge_cert_domains"] == ["*.{{ lab_domain }}"]


def test_keepalived_is_masked_before_it_is_installed():
    tasks = yaml.safe_load((ROOT / "roles/edge_install/tasks/main.yml").read_text())
    names = [task["name"] for task in tasks]
    assert names.index("Mask Keepalived before it is installed") < names.index(
        "Install HAProxy, Keepalived and Certbot with its Cloudflare plugin"
    )
    assert tasks[0]["ansible.builtin.file"] == {
        "src": "/dev/null",
        "dest": "/etc/systemd/system/keepalived.service",
        "state": "link",
    }


@pytest.fixture
def hook_env(tmp_path):
    """Make a fake certificate directory and fake haproxy and systemctl commands that log their arguments."""
    lineage = tmp_path / "live"
    lineage.mkdir()
    (lineage / "fullchain.pem").write_text("CHAIN\n")
    (lineage / "privkey.pem").write_text("KEY\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    for name in ("haproxy", "systemctl"):
        fake = bin_dir / name
        variable = f"FAKE_{name.upper()}_EXIT"
        fake.write_text(f'#!/bin/sh\necho "{name} $*" >> "{log}"\nexit "${{{variable}:-0}}"\n')
        fake.chmod(0o755)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "RENEWED_LINEAGE": str(lineage)}
    return tmp_path, env, log


def run_hook(tmp_path, env, **extra):
    pem = tmp_path / "certs/lab.pem"
    result = subprocess.run([HOOK, pem], env={**env, **extra}, capture_output=True, text=True)
    return result, pem


def test_hook_writes_the_pem_and_reloads(hook_env):
    tmp_path, env, log = hook_env
    result, pem = run_hook(tmp_path, env)
    assert result.returncode == 0, result.stderr
    assert pem.read_text() == "CHAIN\nKEY\n"
    assert stat.S_IMODE(os.stat(pem).st_mode) == 0o600
    assert log.read_text().splitlines() == [
        "haproxy -c -q -f /etc/haproxy/haproxy.cfg",
        "systemctl is-active --quiet haproxy",
        "systemctl reload haproxy",
    ]


def test_hook_does_not_reload_a_broken_configuration(hook_env):
    tmp_path, env, log = hook_env
    result, _ = run_hook(tmp_path, env, FAKE_HAPROXY_EXIT="1")
    assert result.returncode != 0
    assert "systemctl reload haproxy" not in log.read_text()


def test_hook_does_not_start_a_stopped_haproxy(hook_env):
    tmp_path, env, log = hook_env
    result, _ = run_hook(tmp_path, env, FAKE_SYSTEMCTL_EXIT="3")
    assert result.returncode == 0, result.stderr
    assert "systemctl reload haproxy" not in log.read_text()
