#!/usr/bin/env python3
"""Orchestrate a gated, seeded 4-VM live ZMQ telemetry run."""

import argparse
import json
from pathlib import Path
import random
import re
import shlex
import subprocess
import sys
import time

import yaml

ROOT = Path(__file__).resolve().parent.parent
INVENTORY = Path(__file__).with_name("addressing.yaml")
DEFAULT_ADDR = "mvPv5KhwPGk8sTP97VgBhCSHkcwcbGW5BK"
CLI_PATH = "/home/ubuntu/btq-core/src/btq-cli"
PROBE_PATH = "/home/ubuntu/btq-core/deploy/probe.py"


def run_cmd(argv, timeout=30):
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    if proc.returncode:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}")
    return proc.stdout.strip()


def run_node(name, node, cmd, timeout=30):
    if name == "node1":
        return run_cmd(["bash", "-lc", cmd], timeout=timeout)
    return run_cmd(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", node["ssh_host"], cmd],
        timeout=timeout,
    )


def check_mesh():
    report = json.loads(
        run_cmd([sys.executable, str(ROOT / "deploy/mesh_check.py"), "--json"], timeout=120)
    )
    if not report["pass"]:
        raise RuntimeError(f"mesh_check failed: {report['failures']}")
    return report


def check_clocks(active, gate_ms):
    results = {}
    for name, node in active.items():
        tracking = run_node(name, node, "chronyc tracking")
        sys_m = re.search(r"^System time\s*:\s*([\d.]+) seconds", tracking, re.M)
        disp_m = re.search(r"^Root dispersion\s*:\s*([\d.]+) seconds", tracking, re.M)
        leap_m = re.search(r"^Leap status\s*:\s*(\w+)", tracking, re.M)
        if not (sys_m and disp_m and leap_m):
            raise RuntimeError(f"unparseable chronyc tracking on {name}")
        sys_ms = float(sys_m.group(1)) * 1000.0
        disp_ms = float(disp_m.group(1)) * 1000.0
        leap = leap_m.group(1)
        if leap != "Normal" or sys_ms >= gate_ms or disp_ms >= gate_ms:
            raise RuntimeError(
                f"clock gate failed on {name}: leap={leap}, sys={sys_ms:.3f}ms, disp={disp_ms:.3f}ms"
            )
        results[name] = {"sys_ms": round(sys_ms, 4), "disp_ms": round(disp_ms, 4), "leap": leap}
    return results


def start_probes(active):
    local_proc = None
    remote_pids = {}
    for name, node in active.items():
        out_path = f"/home/ubuntu/{name}_probe.jsonl"
        if name == "node1":
            run_cmd(["bash", "-lc", f"pkill -f '^python3 .*/deploy/probe\\.py' 2>/dev/null || true; : > {out_path}"])
            local_proc = subprocess.Popen(
                [sys.executable, PROBE_PATH, name, out_path],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            cmd = (
                f"pkill -f '^python3 .*/deploy/probe\\.py' 2>/dev/null || true; "
                f": > {shlex.quote(out_path)}; "
                f"nohup python3 {shlex.quote(PROBE_PATH)} {shlex.quote(name)} {shlex.quote(out_path)} "
                f"> /dev/null 2>&1 < /dev/null & echo $!"
            )
            remote_pids[name] = int(run_node(name, node, cmd))
    time.sleep(0.6)
    if local_proc and local_proc.poll() is not None:
        raise RuntimeError("local probe.py on node1 exited prematurely")
    return local_proc, remote_pids


def stop_probes(active, local_proc, remote_pids):
    if local_proc and local_proc.poll() is None:
        local_proc.terminate()
        try:
            local_proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            local_proc.kill()
            local_proc.wait()
    for name, pid in remote_pids.items():
        try:
            run_node(name, active[name], f"kill -TERM {pid} 2>/dev/null || true")
        except RuntimeError:
            pass


def mine_batch(origin, origin_node, blocks, seed, mean_interval, address):
    rng = random.Random(seed)
    wallet_flag = "-rpcwallet=miner " if origin == "node1" else ""
    mine_cmd = f"{CLI_PATH} -regtest {wallet_flag}generatetoaddress 1 {shlex.quote(address)}"
    print(f"Mining {blocks} blocks on {origin} (seed={seed}, mean={mean_interval}s)...", flush=True)
    for idx in range(1, blocks + 1):
        run_node(origin, origin_node, mine_cmd)
        if idx % 10 == 0 or idx == blocks:
            print(f"  [{idx:02d}/{blocks}] mined", flush=True)
        if idx < blocks:
            time.sleep(rng.expovariate(1.0 / mean_interval))
    time.sleep(1.0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id", help="Unique run identifier for metrics.sqlite")
    parser.add_argument("--origin", default="node1", help="Mining origin node (default: node1)")
    parser.add_argument("--blocks", type=int, default=50, help="Number of blocks to mine (default: 50)")
    parser.add_argument("--seed", type=int, default=7, help="RNG seed for exponential intervals")
    parser.add_argument("--mean-interval", type=float, default=1.0, help="Mean interval in seconds")
    parser.add_argument("--clock-gate-ms", type=float, default=2.0, help="Max clock offset/dispersion in ms")
    parser.add_argument("--address", default=DEFAULT_ADDR, help="Regtest mining address")
    args = parser.parse_args()

    inventory = yaml.safe_load(INVENTORY.read_text())["nodes"]
    active = {k: v for k, v in inventory.items() if v["status"] == "active"}
    if args.origin not in active:
        parser.error(f"--origin must be one of: {', '.join(active)}")

    print(f"=== Pre-flight checks for {args.run_id} (origin={args.origin}) ===", flush=True)
    check_mesh()
    clocks_before = check_clocks(active, args.clock_gate_ms)
    print(f"Clocks before: {clocks_before}", flush=True)

    local_proc, remote_pids = start_probes(active)
    try:
        mine_batch(args.origin, active[args.origin], args.blocks, args.seed, args.mean_interval, args.address)
    finally:
        stop_probes(active, local_proc, remote_pids)

    print("=== Post-flight checks ===", flush=True)
    clocks_after = check_clocks(active, args.clock_gate_ms)
    print(f"Clocks after: {clocks_after}", flush=True)
    check_mesh()

    subprocess.run(
        [
            sys.executable,
            str(ROOT / "deploy/aggregate.py"),
            args.run_id,
            "--origin",
            args.origin,
            "--seed",
            str(args.seed),
            "--mean-interval",
            str(args.mean_interval),
        ],
        check=True,
    )
    subprocess.run([sys.executable, str(ROOT / "deploy/analyze_baseline.py"), args.run_id], check=True)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
        print(f"Telemetry run failed: {exc}", file=sys.stderr)
        sys.exit(1)
