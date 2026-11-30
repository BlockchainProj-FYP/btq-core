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
import tempfile
import threading
import time

import yaml

from tx_workload import ALL_ADDR_TYPES, TxGenerator, ensure_miner_addresses

ROOT = Path(__file__).resolve().parent.parent
INVENTORY = Path(__file__).with_name("addressing.yaml")
DEFAULT_ADDR = "mvPv5KhwPGk8sTP97VgBhCSHkcwcbGW5BK"
CLI_PATH = "/home/ubuntu/btq-core/src/btq-cli"
PROBE_PATH = "/home/ubuntu/btq-core/deploy/probe.py"

COMPETE_WORKER_SCRIPT = r"""
import json, random, subprocess, sys, threading

cfg = json.loads(sys.stdin.readline())
node = cfg["node"]
cli = cfg["cli"]
addr = cfg["addr"]
rate = float(cfg["rate"])
rng = random.Random(int(cfg["seed"]))

stop_ev = threading.Event()
go_ev = threading.Event()

def stdin_loop():
    for line in sys.stdin:
        cmd = line.strip()
        if cmd == "GO":
            go_ev.set()
        elif cmd == "STOP":
            stop_ev.set()
            go_ev.set()
            return
    stop_ev.set()
    go_ev.set()

threading.Thread(target=stdin_loop, daemon=True).start()
print("READY", flush=True)
go_ev.wait()

while not stop_ev.is_set():
    delay = rng.expovariate(rate)
    if stop_ev.wait(delay):
        break
    try:
        out = subprocess.check_output(
            [cli, "-regtest", "-rpcwallet=miner", "generatetoaddress", "1", addr],
            text=True, stderr=subprocess.PIPE, timeout=15,
        )
        bhash = json.loads(out)[0]
        hdr = json.loads(subprocess.check_output(
            [cli, "-regtest", "getblockheader", bhash], text=True, timeout=5
        ))
        print(json.dumps({"node": node, "hash": bhash, "height": hdr.get("height")}), flush=True)
    except Exception as exc:
        print(json.dumps({"node": node, "error": str(exc)}), flush=True)
"""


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
            run_cmd(["bash", "-lc", f"pkill -f '^[^ ]*python[^ ]* .*/deploy/probe\\.py' 2>/dev/null || true; : > {out_path}"])
            local_proc = subprocess.Popen(
                [sys.executable, PROBE_PATH, name, out_path],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            py_cmd = "/home/ubuntu/btq-core/.venv/bin/python"
            cmd = (
                f"pkill -f '^[^ ]*python[^ ]* .*/deploy/probe\\.py' 2>/dev/null || true; "
                f": > {shlex.quote(out_path)}; "
                f"PY={py_cmd}; [ -x \"$PY\" ] || PY=python3; "
                f"nohup \"$PY\" {shlex.quote(PROBE_PATH)} {shlex.quote(name)} {shlex.quote(out_path)} "
                f"> /dev/null 2>&1 < /dev/null & echo $!"
            )
            remote_pids[name] = int(run_node(name, node, cmd))
    time.sleep(0.6)
    if local_proc and local_proc.poll() is not None:
        raise RuntimeError("local probe.py on node1 exited prematurely")
    for name, pid in remote_pids.items():
        try:
            run_node(name, active[name], f"kill -0 {pid}")
        except RuntimeError as exc:
            raise RuntimeError(f"remote probe.py on {name} (pid={pid}) exited prematurely: {exc}")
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


def mine_batch(origin, active, blocks, seed, mean_interval, address):
    interval_rng = random.Random(seed)
    miner_rng = random.Random(seed + 1000)
    node_names = list(active.keys())
    use_local_miners = not address or address == DEFAULT_ADDR
    miner_addrs = ensure_miner_addresses(active) if use_local_miners else {}
    block_origins = {}
    print(f"Mining {blocks} blocks (origin={origin}, seed={seed}, mean={mean_interval}s)...", flush=True)
    for idx in range(1, blocks + 1):
        miner = miner_rng.choice(node_names) if origin == "all" else origin
        payout = miner_addrs.get(miner, address) if use_local_miners else address
        wallet_flag = "-rpcwallet=miner " if (use_local_miners or miner == "node1") else ""
        mine_cmd = f"{CLI_PATH} -regtest {wallet_flag}generatetoaddress 1 {shlex.quote(payout)}"
        block_hash = json.loads(run_node(miner, active[miner], mine_cmd))[0]
        block_origins[block_hash] = miner
        if idx % 10 == 0 or idx == blocks:
            print(f"  [{idx:02d}/{blocks}] mined (last={miner})", flush=True)
        if idx < blocks:
            time.sleep(interval_rng.expovariate(1.0 / mean_interval))
    time.sleep(1.0)
    return block_origins, []


def collect_fork_report(active, start_height, block_origins, mined_records):
    end_height = int(run_node("node1", active["node1"], f"{CLI_PATH} -regtest getblockcount"))
    canonical = {}
    for h in range(start_height + 1, end_height + 1):
        bhash = run_node("node1", active["node1"], f"{CLI_PATH} -regtest getblockhash {h}")
        canonical[bhash] = h

    tips_by_hash = {}
    for name, node in active.items():
        try:
            tips = json.loads(run_node(name, node, f"{CLI_PATH} -regtest getchaintips"))
            for t in tips:
                bh = t.get("hash")
                if not bh:
                    continue
                if t.get("height", 0) <= start_height and bh not in block_origins:
                    continue
                entry = tips_by_hash.setdefault(bh, {
                    "height": t.get("height"),
                    "branchlen": t.get("branchlen", 0),
                    "status": t.get("status"),
                    "seen_on": [],
                })
                if name not in entry["seen_on"]:
                    entry["seen_on"].append(name)
                if entry["status"] != "valid-fork" and t.get("status") == "valid-fork":
                    entry["status"] = "valid-fork"
        except Exception:
            pass

    height_by_hash = {r["hash"]: r.get("height") for r in mined_records if r.get("hash")}
    fork_rows = []
    seen_hashes = set()

    for bhash, origin_node in block_origins.items():
        seen_hashes.add(bhash)
        tip_info = tips_by_hash.get(bhash, {})
        if bhash in canonical:
            status = "active"
            height = canonical[bhash]
            branchlen = 0
        else:
            status = tip_info.get("status") or "valid-fork"
            if status == "active":
                status = "valid-fork"
            height = tip_info.get("height") or height_by_hash.get(bhash)
            branchlen = tip_info.get("branchlen") or 1
        fork_rows.append({
            "block_id": bhash,
            "height": height,
            "branchlen": branchlen,
            "status": status,
            "origin_node": origin_node,
            "seen_on_nodes": tip_info.get("seen_on") or [origin_node],
        })

    for bhash, tip_info in tips_by_hash.items():
        if bhash in seen_hashes or tip_info.get("status") == "active":
            continue
        if (tip_info.get("height") or 0) > start_height:
            fork_rows.append({
                "block_id": bhash,
                "height": tip_info.get("height"),
                "branchlen": tip_info.get("branchlen", 1),
                "status": tip_info.get("status", "valid-fork"),
                "origin_node": block_origins.get(bhash),
                "seen_on_nodes": tip_info.get("seen_on", []),
            })
    return fork_rows


def mine_compete(active, blocks, seed, mean_interval, address):
    use_local_miners = not address or address == DEFAULT_ADDR
    miner_addrs = ensure_miner_addresses(active) if use_local_miners else {n: address for n in active}
    start_height = int(run_node("node1", active["node1"], f"{CLI_PATH} -regtest getblockcount"))
    node_names = list(active.keys())
    rate_per_node = (1.0 / max(0.05, mean_interval)) / max(1, len(node_names))

    procs = {}
    ready_evs = {}
    for idx, name in enumerate(node_names):
        cmd = [sys.executable, "-u", "-c", COMPETE_WORKER_SCRIPT]
        if name != "node1":
            cmd = [
                "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
                active[name]["ssh_host"],
                f"python3 -u -c {shlex.quote(COMPETE_WORKER_SCRIPT)}",
            ]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        cfg = {
            "node": name,
            "cli": CLI_PATH,
            "addr": miner_addrs[name],
            "rate": rate_per_node,
            "seed": seed + 500 + idx * 97,
        }
        proc.stdin.write(json.dumps(cfg) + "\n")
        proc.stdin.flush()
        procs[name] = proc
        ready_evs[name] = proc.stdout.readline().strip()
        if ready_evs[name] != "READY":
            raise RuntimeError(f"Compete worker {name} failed ready handshake: {ready_evs[name]}")

    records = []
    block_origins = {}
    lock = threading.Lock()
    done_ev = threading.Event()

    def reader(name, proc):
        for line in proc.stdout:
            s = line.strip()
            if not s:
                continue
            try:
                rec = json.loads(s)
            except json.JSONDecodeError:
                continue
            if rec.get("error"):
                continue
            with lock:
                records.append(rec)
                block_origins[rec["hash"]] = rec["node"]
                cnt = len(records)
                if cnt % 10 == 0 or cnt == blocks:
                    print(f"  [{cnt:02d}/{blocks}] mined (node={rec['node']} h={rec.get('height')})", flush=True)
                if cnt >= blocks:
                    done_ev.set()

    threads = [threading.Thread(target=reader, args=(n, p), daemon=True) for n, p in procs.items()]
    for t in threads:
        t.start()

    print(
        f"Competing {len(active)}-node race started (target={blocks} blocks, combined mean={mean_interval}s, "
        f"per-node rate={rate_per_node:.3f}/s)...",
        flush=True,
    )
    for proc in procs.values():
        proc.stdin.write("GO\n")
        proc.stdin.flush()

    done_ev.wait(timeout=max(60, blocks * mean_interval * 4))
    for proc in procs.values():
        try:
            proc.stdin.write("STOP\n")
            proc.stdin.flush()
            proc.stdin.close()
        except OSError:
            pass
    for proc in procs.values():
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    for t in threads:
        t.join(timeout=2)

    time.sleep(1.5)
    # Break any remaining equal-work chain split at the final height so nodes converge cleanly
    for _ in range(3):
        tips = {run_node(n, nd, f"{CLI_PATH} -regtest getbestblockhash") for n, nd in active.items()}
        if len(tips) <= 1:
            break
        tie_hash = json.loads(
            run_node("node1", active["node1"], f"{CLI_PATH} -regtest -rpcwallet=miner generatetoaddress 1 {shlex.quote(miner_addrs['node1'])}")
        )[0]
        block_origins[tie_hash] = "node1"
        records.append({"node": "node1", "hash": tie_hash, "height": None})
        time.sleep(1.0)

    fork_rows = collect_fork_report(active, start_height, block_origins, records)
    accepted = sum(1 for r in fork_rows if r["status"] == "active")
    unaccepted = sum(1 for r in fork_rows if r["status"] != "active")
    print(f"Competition complete: mined={len(fork_rows)}, accepted={accepted}, unaccepted(fork)={unaccepted}", flush=True)
    return block_origins, fork_rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id", help="Unique run identifier for metrics.sqlite")
    parser.add_argument("--origin", default="node1", help="Mining origin node or 'all' (default: node1)")
    parser.add_argument("--compete", action="store_true", help="Run 4 independent competing miner loops (allows stale forks)")
    parser.add_argument("--blocks", type=int, default=50, help="Number of blocks to mine (default: 50)")
    parser.add_argument("--seed", type=int, default=7, help="RNG seed for block and tx schedules")
    parser.add_argument("--mean-interval", type=float, default=1.0, help="Mean block interval in seconds")
    parser.add_argument("--tx-rate", type=float, default=0.0, help="Mean transactions/sec across all nodes (0=empty)")
    parser.add_argument("--tx-type", choices=ALL_ADDR_TYPES, default="mixed", help="Transaction address profile")
    parser.add_argument("--clock-gate-ms", type=float, default=2.5, help="Max clock offset/dispersion in ms")
    parser.add_argument("--address", default=DEFAULT_ADDR, help="Regtest mining address (defaults to per-node miner wallets)")
    args = parser.parse_args()

    inventory = yaml.safe_load(INVENTORY.read_text())["nodes"]
    active = {k: v for k, v in inventory.items() if v["status"] == "active"}
    eff_origin = "all" if args.compete else args.origin
    if eff_origin != "all" and eff_origin not in active:
        parser.error(f"--origin must be 'all' or one of: {', '.join(active)}")

    print(f"=== Pre-flight checks for {args.run_id} (origin={eff_origin}, compete={args.compete}) ===", flush=True)
    check_mesh()
    clocks_before = check_clocks(active, args.clock_gate_ms)
    print(f"Clocks before: {clocks_before}", flush=True)

    tx_gen = None
    if args.tx_rate > 0:
        tx_gen = TxGenerator(active, args.tx_rate, addr_type=args.tx_type, seed=args.seed + 2000)

    local_proc, remote_pids = start_probes(active)
    block_origins = {}
    fork_rows = []
    tx_summary = None
    try:
        if tx_gen:
            tx_gen.start()
        if args.compete:
            block_origins, fork_rows = mine_compete(
                active, args.blocks, args.seed, args.mean_interval, args.address
            )
        else:
            block_origins, fork_rows = mine_batch(
                eff_origin, active, args.blocks, args.seed, args.mean_interval, args.address
            )
    finally:
        if tx_gen:
            tx_summary = tx_gen.stop()
            print(f"TxGenerator summary: {tx_summary}", flush=True)
        stop_probes(active, local_proc, remote_pids)

    print("=== Post-flight checks ===", flush=True)
    clocks_after = check_clocks(active, args.clock_gate_ms)
    print(f"Clocks after: {clocks_after}", flush=True)
    check_mesh()

    agg_cmd = [
        sys.executable,
        str(ROOT / "deploy/aggregate.py"),
        args.run_id,
        "--origin",
        eff_origin,
        "--seed",
        str(args.seed),
        "--mean-interval",
        str(args.mean_interval),
    ]
    tmp_origins = None
    tmp_forks = None
    tmp_meta = None
    try:
        if eff_origin == "all":
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tf:
                json.dump(block_origins, tf)
                tmp_origins = tf.name
            agg_cmd.extend(["--block-origins-json", tmp_origins])
        if fork_rows:
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as ff:
                json.dump(fork_rows, ff)
                tmp_forks = ff.name
            agg_cmd.extend(["--forks-json", tmp_forks])
        run_meta = {
            "tx_type": args.tx_type,
            "tx_rate": args.tx_rate,
            "compete": bool(args.compete),
            "clock_gate_ms": args.clock_gate_ms,
            "tx_summary": tx_summary,
        }
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as mf:
            json.dump(run_meta, mf)
            tmp_meta = mf.name
        agg_cmd.extend(["--meta-json", tmp_meta])
        subprocess.run(agg_cmd, check=True)
    finally:
        if tmp_origins:
            Path(tmp_origins).unlink(missing_ok=True)
        if tmp_forks:
            Path(tmp_forks).unlink(missing_ok=True)
        if tmp_meta:
            Path(tmp_meta).unlink(missing_ok=True)

    subprocess.run([sys.executable, str(ROOT / "deploy/analyze_baseline.py"), args.run_id], check=True)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
        print(f"Telemetry run failed: {exc}", file=sys.stderr)
        sys.exit(1)
