from __future__ import annotations

import argparse
from pathlib import Path
from types import SimpleNamespace

import pytest

import deploy_demo


def make_deployment(tmp_path: Path, runtime_args: list[str]) -> deploy_demo.Deployment:
    manifest = {
        "schema_version": 1,
        "name": "live_peer_demo",
        "version": "1.0.0",
        "device": {"model": "reCamera 2002", "os_min": "0.2.4"},
        "build": {"kind": "cpp", "binary": "live_peer_demo", "sources": ["main.c"]},
        "runtime": {
            "executable": "live_peer_demo",
            "args": runtime_args,
            "sudo": False,
        },
        "live": {"transport": "udp", "video": {"codec": "h264", "width": 1920, "height": 1080, "fps": 30}},
        "evaluation": {"task": "custom"},
    }
    args = argparse.Namespace(
        host="192.168.42.1", user="recamera", port=22,
        password_env="RECAMERA_PASSWORD", no_password=True,
        insecure_host_key=False, remote_dir=None,
    )
    return deploy_demo.Deployment(args, manifest, tmp_path)


def test_live_peer_is_injected_for_live_manifests(tmp_path, monkeypatch):
    deployment = make_deployment(tmp_path, [])
    monkeypatch.setenv("LIVE_PEER", "192.168.42.2")
    command, stdin = deployment._run_command(False, "/tmp/run.log", "/tmp/run.pid")
    assert stdin is None
    assert "--peer 192.168.42.2" in command
    assert "LIVE_PEER" not in command


def test_explicit_peer_wins_over_live_peer(tmp_path, monkeypatch):
    deployment = make_deployment(tmp_path, ["--peer", "10.0.0.9"])
    monkeypatch.setenv("LIVE_PEER", "192.168.42.2")
    command, _ = deployment._run_command(False, "/tmp/run.log", "/tmp/run.pid")
    assert "10.0.0.9" in command
    assert "192.168.42.2" not in command


def test_no_live_section_means_no_injection(tmp_path, monkeypatch):
    deployment = make_deployment(tmp_path, [])
    deployment.manifest.pop("live")
    monkeypatch.setenv("LIVE_PEER", "192.168.42.2")
    command, _ = deployment._run_command(False, "/tmp/run.log", "/tmp/run.pid")
    assert "192.168.42.2" not in command


def test_live_args_injected_for_live_manifests(tmp_path, monkeypatch):
    deployment = make_deployment(tmp_path, [])
    monkeypatch.setenv("LIVE_ARGS", "--port 5100 --control-port 5101")
    command, _ = deployment._run_command(False, "/tmp/run.log", "/tmp/run.pid")
    assert "--port 5100" in command
    assert "--control-port 5101" in command


def test_explicit_ports_win_over_live_args(tmp_path, monkeypatch):
    deployment = make_deployment(tmp_path, ["--port", "5200"])
    monkeypatch.setenv("LIVE_ARGS", "--port 5100 --control-port 5101")
    command, _ = deployment._run_command(False, "/tmp/run.log", "/tmp/run.pid")
    assert "--port 5200" in command
    assert "--port 5100" not in command
    assert "--control-port 5101" in command


def test_no_live_section_means_no_live_args(tmp_path, monkeypatch):
    deployment = make_deployment(tmp_path, [])
    deployment.manifest.pop("live")
    monkeypatch.setenv("LIVE_ARGS", "--port 5100 --control-port 5101")
    command, _ = deployment._run_command(False, "/tmp/run.log", "/tmp/run.pid")
    assert "--port 5100" not in command
    assert "--control-port 5101" not in command


def _start_deployment(tmp_path: Path, *, alive: bool) -> tuple[deploy_demo.Deployment, list[str]]:
    deployment = make_deployment(tmp_path, [])
    deployment.runtime["services_stop"] = ["S03node-red"]
    deployment.runtime["long_running"] = True
    deployment.args.allow_service_stop = True
    deployment.args.no_restore = False
    calls: list[str] = []
    deployment.stop_services = lambda: calls.append("stop")
    deployment.start_services = lambda: calls.append("start")
    deployment._run_command = lambda *args, **kwargs: ("true", None)
    deployment.pid_alive = lambda pidfile=None: alive
    deployment.tail_log = lambda path, lines=40: ""
    deployment.ssh.run = lambda *args, **kwargs: SimpleNamespace(
        ok=True, returncode=0, stdout="", stderr="")
    return deployment, calls


def test_failed_start_restores_services(tmp_path):
    deployment, calls = _start_deployment(tmp_path, alive=False)
    payload = deployment.start()
    assert payload["ok"] is False
    assert calls == ["stop", "start"]


def test_successful_start_keeps_services_stopped(tmp_path):
    deployment, calls = _start_deployment(tmp_path, alive=True)
    payload = deployment.start()
    assert payload["ok"] is True
    assert calls == ["stop"]


def test_failed_start_respects_no_restore(tmp_path):
    deployment, calls = _start_deployment(tmp_path, alive=False)
    deployment.args.no_restore = True
    payload = deployment.start()
    assert payload["ok"] is False
    assert calls == ["stop"]


def test_remote_install_must_be_inside_demo_root(tmp_path):
    original = make_deployment(tmp_path, [])
    for remote_dir in ["/userdata/demos/", "/userdata/demos/demo/../other", "/userdata"]:
        original.args.remote_dir = remote_dir
        with pytest.raises(ValueError):
            deploy_demo.Deployment(original.args, original.manifest, tmp_path)


def test_live_verify_requires_requested_markers(tmp_path):
    deploy = make_deployment(tmp_path, [])
    deploy.runtime.update(long_running=True, expect_stdout=["started"])
    deploy.status = lambda: {"ok": True, "pid_alive": True, "log_tail": "waiting"}
    assert deploy.verify()["ok"] is False


def test_foreground_verify_requires_successful_exit(tmp_path):
    deploy = make_deployment(tmp_path, [])
    deploy.status = lambda: {"ok": True, "pid_alive": False, "log": "run.log", "log_tail": ""}
    deploy.ssh.run = lambda *args, **kwargs: SimpleNamespace(ok=True, stdout="1")
    assert deploy.verify()["ok"] is False
    deploy.ssh.run = lambda *args, **kwargs: SimpleNamespace(ok=True, stdout="0")
    assert deploy.verify()["ok"] is True


def test_admin_action_cannot_claim_device_execution(tmp_path, monkeypatch):
    import json
    deploy = make_deployment(tmp_path, [])
    (tmp_path / "demo.json").write_text(json.dumps(deploy.manifest))
    monkeypatch.setattr(deploy_demo.Deployment, "check_remote_path", lambda self: None)
    for action in ["clean", "collect", "status", "stop"]:
        monkeypatch.setattr(deploy_demo.Deployment, action, lambda self: {"ok": True})
        report = tmp_path / "report.json"
        assert deploy_demo.main(["--demo-dir", str(tmp_path), "--host", "fixture",
                                 "--skip-validate", "--action", action, "--report", str(report)]) == 0
        assert json.loads(report.read_text())["stages"]["device-run"]["status"] == "not_run"


def test_device_probe_gates_all_deployment_routes(tmp_path, monkeypatch):
    import json
    deploy = make_deployment(tmp_path, [])
    (tmp_path / "demo.json").write_text(json.dumps(deploy.manifest))
    calls = []
    def failed_probe(ssh, command, **kwargs):
        calls.append(command)
        return SimpleNamespace(ok=True, stdout="SECTION device\narch=wrong", stderr="")
    monkeypatch.setattr(deploy_demo.SSH, "run", failed_probe)
    for action in ["upload", "install", "start", "restart"]:
        assert deploy_demo.main(["--demo-dir", str(tmp_path), "--skip-validate",
                                 "--host", "fixture", "--action", action]) == 1
    from probe_device import PROBE
    assert calls == [PROBE] * 4


def test_replacement_prunes_only_timestamped_backups(tmp_path, monkeypatch):
    import os
    import subprocess
    deploy = make_deployment(tmp_path, [])
    deploy.remote_dir = str(tmp_path / "demo")
    deploy.args.replace = True
    stage = tmp_path / "stage"
    stage.mkdir()
    (stage / deploy.name).write_text("fixture")
    old, latest, manual = [tmp_path / ("demo.bak-" + suffix) for suffix in
                           ["20240101T000000Z", "20240102T000000Z", "manual"]]
    for backup in (old, latest, manual):
        backup.mkdir()
    os.utime(old, (1, 1))
    os.utime(latest, (2, 2))
    monkeypatch.setattr(deploy, "upload", lambda: str(stage))
    monkeypatch.setattr(deploy, "local_files", lambda: [])
    monkeypatch.setattr(deploy, "remote_hashes", lambda *args: {})
    def local_shell(command, **kwargs):
        result = subprocess.run(["sh", "-c", command], capture_output=True, text=True, cwd=tmp_path)
        return SimpleNamespace(ok=result.returncode == 0, stdout=result.stdout, stderr=result.stderr)
    monkeypatch.setattr(deploy.ssh, "run", local_shell)
    deploy.install()
    assert latest.is_dir() and manual.is_dir() and not old.exists()


def test_background_identity_rejects_stale_boot_reused_pid_or_other_elf(tmp_path):
    import subprocess
    proc = tmp_path / "proc"
    pidfile = tmp_path / "run.pid"
    identity = tmp_path / "run.pid.identity"
    pidfile.write_text("42")
    boot = proc / "sys/kernel/random/boot_id"
    boot.parent.mkdir(parents=True)
    boot.write_text("new-boot")
    task = proc / "42"
    task.mkdir()
    executable = str(tmp_path / "demo")
    (task / "exe").symlink_to(executable)
    (task / "stat").write_text("42 (test ) app) " + " ".join(["S"] + ["0"] * 18 + ["111"]))
    script = deploy_demo.process_identity_shell(executable, str(pidfile), str(proc)) + "same_run"
    def matches():
        return subprocess.run(["sh", "-c", script], capture_output=True).returncode == 0
    assert not matches()  # Older installs with only a numeric PID.
    for stale in ("42 old-boot 111", "42 new-boot 222"):
        identity.write_text(stale)
        assert not matches()
    identity.write_text("42 new-boot 111")
    assert matches()
    (task / "exe").unlink()
    (task / "exe").symlink_to(str(tmp_path / "other"))
    assert not matches()
