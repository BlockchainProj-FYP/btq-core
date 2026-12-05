#!/usr/bin/env python3
"""Orchestrate a gated, seeded 4-VM live ZMQ telemetry run."""

from concurrent.futures import ThreadPoolExecutor
import argparse
from datetime import datetime, timezone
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

from tx_workload import ALL_ADDR_TYPES, TxGenerator, detect_active_wsf, ensure_miner_addresses, unload_role_wallets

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
            text=True, stderr=subprocess.PIPE, timeout=60,
        )
        bhash = json.loads(out)[0]
        height = None
        try:
            hdr = json.loads(subprocess.check_output(
                [cli, "-regtest", "getblockheader", bhash], text=True, timeout=15
            ))
            height = hdr.get("height")
        except Exception:
            height = None
        print(json.dumps({"node": node, "hash": bhash, "height": height}), flush=True)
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


def mine_batch(origin, active, blocks, seed, mean_interval, address, duration_s=None):
    interval_rng = random.Random(seed)
    miner_rng = random.Random(seed + 1000)
    node_names = list(active.keys())
    use_local_miners = not address or address == DEFAULT_ADDR
    miner_addrs = ensure_miner_addresses(active) if use_local_miners else {}
    block_origins = {}
    if duration_s:
        print(f"Mining for {duration_s:.0f}s (origin={origin}, seed={seed}, mean={mean_interval}s)...", flush=True)
        deadline = time.monotonic() + duration_s
        idx = 0
        while time.monotonic() < deadline:
            wait_s = interval_rng.expovariate(1.0 / mean_interval)
            rem = deadline - time.monotonic()
            if wait_s >= rem:
                break
            time.sleep(wait_s)
            miner = miner_rng.choice(node_names) if origin == "all" else origin
            payout = miner_addrs.get(miner, address) if use_local_miners else address
            wallet_flag = "-rpcwallet=miner " if (use_local_miners or miner == "node1") else ""
            mine_cmd = f"{CLI_PATH} -regtest {wallet_flag}generatetoaddress 1 {shlex.quote(payout)}"
            block_hash = json.loads(run_node(miner, active[miner], mine_cmd))[0]
            block_origins[block_hash] = miner
            idx += 1
            if idx % 10 == 0:
                print(f"  [{idx:02d}] mined (last={miner})", flush=True)
    else:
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


SNAP_REMOTE_SCRIPT = r"""
import base64, http.client, json, os, re, subprocess, time, urllib.parse
kv = {}
with open(os.path.expanduser("~/.btq/btq.conf")) as f:
    for line in f:
        s = line.strip()
        if s and not s.startswith(("#", ";", "[")) and "=" in s:
            k, v = s.split("=", 1)
            kv[k.strip()] = v.strip()
port = int(kv.get("rpcport", 18443))
auth = base64.b64encode(f"{kv['rpcuser']}:{kv['rpcpassword']}".encode()).decode()
conn = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
def rpc(m):
    conn.request("POST", "/", json.dumps({"jsonrpc": "1.0", "id": "s", "method": m, "params": []}),
                 {"Content-Type": "application/json", "Authorization": f"Basic {auth}"})
    r = json.loads(conn.getresponse().read())
    return r["result"]
chain = rpc("getblockchaininfo")
mp = rpc("getmempoolinfo")
peers = rpc("getpeerinfo")
pings = [float(p["minping"]) * 1000.0 for p in peers if p.get("minping") is not None]
chk = subprocess.check_output(["chronyc", "tracking"], text=True, timeout=3)
m = re.search(r"^System time\s*:\s*([\d.]+) seconds\s+(fast|slow)", chk, re.M)
off = float(m.group(1)) * 1000.0 * (1 if m.group(2) == "fast" else -1) if m else None
print(json.dumps({
    "ts_ns": time.time_ns(),
    "height": chain.get("blocks"),
    "mempool_txs": mp.get("size"),
    "mempool_bytes": mp.get("bytes"),
    "mempool_minfee": mp.get("mempoolminfee"),
    "peers": len(peers),
    "avg_ping_ms": round(sum(pings) / len(pings), 3) if pings else None,
    "chrony_offset_ms": round(off, 4) if off is not None else None,
}))
"""


class SnapshotSampler:
    """Polls mempool, chain tip, ping, and chrony offset across all active nodes."""

    def __init__(self, active, interval_s=3.0):
        self.active = active
        self.interval_s = max(1.5, float(interval_s))
        self.stop_ev = threading.Event()
        self.rows = []
        self.thread = None

    def _poll_one(self, name, node):
        try:
            cmd = f"python3 -c {shlex.quote(SNAP_REMOTE_SCRIPT)}"
            out = run_node(name, node, cmd, timeout=8)
            row = json.loads(out)
            row["node_id"] = name
            return row
        except Exception:
            return None

    def _sample_once(self):
        with ThreadPoolExecutor(max_workers=max(1, len(self.active))) as pool:
            futs = [pool.submit(self._poll_one, n, nd) for n, nd in self.active.items()]
            for fut in futs:
                res = fut.result()
                if res:
                    self.rows.append(res)

    def _loop(self):
        while not self.stop_ev.is_set():
            t0 = time.monotonic()
            self._sample_once()
            rem = self.interval_s - (time.monotonic() - t0)
            if self.stop_ev.wait(max(0.2, rem)):
                break
        self._sample_once()

    def start(self):
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_ev.set()
        if self.thread:
            self.thread.join(timeout=8)
        return self.rows


BENCH_PARSE_SCRIPT = r"""
import json, os, re, sys
start_utc, end_utc = sys.argv[1], sys.argv[2]
path = os.path.expanduser("~/.btq/regtest/debug.log")
re_ver = re.compile(r"^(\d{4}-\d{2}-\d{2}T[\d:.]+Z)\s+\[bench\]\s+-\s+Verify\s+(\d+)\s+txins:\s+([\d.]+)ms\s+\(([\d.]+)ms/txin\)")
re_con = re.compile(r"^(\d{4}-\d{2}-\d{2}T[\d:.]+Z)\s+\[bench\]\s+-\s+Connect block:\s+([\d.]+)ms")
ver_txins, ver_ms, con_ms = [], [], []
if os.path.exists(path):
    with open(path, "r", errors="replace") as f:
        lines = f.readlines()[-12000:]
    for ln in lines:
        mv = re_ver.match(ln)
        if mv and start_utc <= mv.group(1) <= end_utc:
            n_in = int(mv.group(2))
            if n_in > 0:
                ver_txins.append(n_in)
                ver_ms.append(float(mv.group(3)))
            continue
        mc = re_con.match(ln)
        if mc and start_utc <= mc.group(1) <= end_utc:
            con_ms.append(float(mc.group(2)))
print(json.dumps({"ver_txins": ver_txins, "ver_ms": ver_ms, "con_ms": con_ms}))
"""


def collect_bench_verify(active, start_utc, end_utc):
    if not start_utc or not end_utc:
        return None
    all_txins, all_ver_ms, all_con_ms = [], [], []

    def fetch_one(pair):
        name, node = pair
        try:
            cmd = f"python3 -c {shlex.quote(BENCH_PARSE_SCRIPT)} {shlex.quote(start_utc)} {shlex.quote(end_utc)}"
            return json.loads(run_node(name, node, cmd, timeout=10))
        except Exception:
            return None

    with ThreadPoolExecutor(max_workers=max(1, len(active))) as pool:
        for res in pool.map(fetch_one, active.items()):
            if res:
                all_txins.extend(res.get("ver_txins") or [])
                all_ver_ms.extend(res.get("ver_ms") or [])
                all_con_ms.extend(res.get("con_ms") or [])

    if not all_con_ms and not all_ver_ms:
        return None

    def pct(vals, p):
        if not vals:
            return None
        s = sorted(vals)
        return round(s[min(len(s) - 1, int(p * (len(s) - 1)))], 3)

    tot_in = sum(all_txins)
    tot_ver = sum(all_ver_ms)
    return {
        "block_connects": len(all_con_ms),
        "verify_samples": len(all_ver_ms),
        "total_txins": tot_in,
        "verify_p50_ms": pct(all_ver_ms, 0.50),
        "verify_p95_ms": pct(all_ver_ms, 0.95),
        "verify_max_ms": round(max(all_ver_ms), 3) if all_ver_ms else None,
        "verify_ms_per_txin": round(tot_ver / tot_in, 4) if tot_in else None,
        "connect_p50_ms": pct(all_con_ms, 0.50),
        "connect_p95_ms": pct(all_con_ms, 0.95),
        "connect_max_ms": round(max(all_con_ms), 3) if all_con_ms else None,
        "connect_mean_ms": round(sum(all_con_ms) / len(all_con_ms), 3) if all_con_ms else None,
    }


def resolve_block_origin_from_coinbase(active, bhash, candidate_nodes, addr_to_node):
    """Identify which node mined a block by reading its coinbase payout address."""
    coinbase_addr = None
    for holder in candidate_nodes:
        try:
            blk = json.loads(run_node(holder, active[holder], f"{CLI_PATH} -regtest getblock {bhash} 2", timeout=15))
            vouts = (blk.get("tx") or [{}])[0].get("vout") or []
            for v in vouts:
                addr = (v.get("scriptPubKey") or {}).get("address")
                if addr:
                    coinbase_addr = addr
                    break
            if coinbase_addr:
                break
        except Exception:
            continue
    if not coinbase_addr:
        return None
    if coinbase_addr in addr_to_node:
        return addr_to_node[coinbase_addr]

    def check_ismine(item):
        name, node = item
        try:
            info = json.loads(run_node(name, node, f"{CLI_PATH} -regtest -rpcwallet=miner getaddressinfo {shlex.quote(coinbase_addr)}", timeout=10))
            if info.get("ismine"):
                return name
        except Exception:
            pass
        return None

    with ThreadPoolExecutor(max_workers=max(1, len(active))) as pool:
        for res in pool.map(check_ismine, active.items()):
            if res:
                addr_to_node[coinbase_addr] = res
                return res
    return None


def collect_fork_report(active, start_height, block_origins, mined_records, miner_addrs=None):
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

    # Backfill any block missed by a compete worker (e.g., RPC delay/shutdown race)
    addr_to_node = {addr: n for n, addr in (miner_addrs or {}).items()}
    missing_hashes = list(dict.fromkeys(
        [bh for bh in canonical if bh not in block_origins]
        + [
            bh for bh, info in tips_by_hash.items()
            if bh not in block_origins and (info.get("height") or 0) > start_height
        ]
    ))
    backfilled = {}
    for bh in missing_hashes:
        cands = ["node1"] + [n for n in active if n != "node1"] if bh in canonical else (
            tips_by_hash.get(bh, {}).get("seen_on") or list(active.keys())
        )
        owner = resolve_block_origin_from_coinbase(active, bh, cands, addr_to_node)
        if owner:
            block_origins[bh] = owner
            backfilled[bh[:12]] = owner
    if backfilled:
        print(f"Backfilled origin for {len(backfilled)} block(s) via coinbase ownership: {backfilled}", flush=True)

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
            "seen_on_nodes": tip_info.get("seen_on") or ([origin_node] if origin_node else []),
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


def mine_compete(active, blocks, seed, mean_interval, address, duration_s=None, stop_tx_fn=None):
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
                print(f"Warning: compete worker ({rec.get('node')}) error: {rec['error']}", flush=True)
                continue
            with lock:
                records.append(rec)
                block_origins[rec["hash"]] = rec["node"]
                cnt = len(records)
                if duration_s:
                    if cnt % 10 == 0:
                        print(f"  [{cnt:02d}] mined (node={rec['node']} h={rec.get('height')})", flush=True)
                else:
                    if cnt % 10 == 0 or cnt == blocks:
                        print(f"  [{cnt:02d}/{blocks}] mined (node={rec['node']} h={rec.get('height')})", flush=True)
                    if cnt >= blocks:
                        done_ev.set()

    threads = [threading.Thread(target=reader, args=(n, p), daemon=True) for n, p in procs.items()]
    for t in threads:
        t.start()

    target_desc = f"duration={duration_s:.0f}s" if duration_s else f"target={blocks} blocks"
    print(
        f"Competing {len(active)}-node race started ({target_desc}, combined mean={mean_interval}s, "
        f"per-node rate={rate_per_node:.3f}/s)...",
        flush=True,
    )
    for proc in procs.values():
        proc.stdin.write("GO\n")
        proc.stdin.flush()

    wait_limit = duration_s if duration_s else max(60, blocks * mean_interval * 4)
    done_ev.wait(timeout=wait_limit)
    for proc in procs.values():
        try:
            proc.stdin.write("STOP\n")
            proc.stdin.flush()
            proc.stdin.close()
        except OSError:
            pass
    for proc in procs.values():
        try:
            proc.wait(timeout=25)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    for t in threads:
        t.join(timeout=2)

    if stop_tx_fn:
        stop_tx_fn()

    def _heights_tips():
        def one(item):
            n, nd = item
            info = json.loads(run_node(n, nd, f"{CLI_PATH} -regtest getblockchaininfo", timeout=30))
            return n, int(info.get("blocks") or 0), info.get("bestblockhash")

        with ThreadPoolExecutor(max_workers=max(1, len(active))) as pool:
            return list(pool.map(one, active.items()))

    def _safe_heights_tips():
        try:
            return _heights_tips()
        except Exception as exc:
            print(f"Warning: transient tip-poll failure during settle ({exc}); retrying...", flush=True)
            return None

    # Wait for lagging peers to finish syncing in-flight blocks before checking for a tie split
    settle_dl = time.monotonic() + 90.0
    while time.monotonic() < settle_dl:
        rows = _safe_heights_tips()
        if rows and len({(h, b) for _, h, b in rows}) <= 1:
            break
        time.sleep(1.5)

    # Only mine a tie-breaker when >=2 distinct block hashes actually tie at the maximum height
    for _ in range(3):
        rows = _safe_heights_tips()
        if rows is None:
            time.sleep(2.0)
            continue
        if len({(h, b) for _, h, b in rows}) <= 1:
            break
        max_h = max(h for _, h, _ in rows)
        top_hashes = {b for _, h, b in rows if h == max_h}
        if len(top_hashes) <= 1:
            # No hash conflict at max_h; wait longer for trailing nodes to catch up
            catch_dl = time.monotonic() + 60.0
            while time.monotonic() < catch_dl:
                c_rows = _safe_heights_tips()
                if c_rows and len({(h, b) for _, h, b in c_rows}) <= 1:
                    break
                time.sleep(1.5)
            break
        leader_name, leader_h, _ = max(rows, key=lambda r: (r[1], r[0]))
        tie_hash = json.loads(
            run_node(leader_name, active[leader_name], f"{CLI_PATH} -regtest -rpcwallet=miner generatetoaddress 1 {shlex.quote(miner_addrs[leader_name])}", timeout=120)
        )[0]
        block_origins[tie_hash] = leader_name
        records.append({"node": leader_name, "hash": tie_hash, "height": leader_h + 1})
        conv_dl = time.monotonic() + 90.0
        while time.monotonic() < conv_dl:
            c_rows = _safe_heights_tips()
            if c_rows and len({(h, b) for _, h, b in c_rows}) <= 1:
                break
            time.sleep(1.5)

    fork_rows = collect_fork_report(active, start_height, block_origins, records, miner_addrs=miner_addrs)
    accepted = sum(1 for r in fork_rows if r["status"] == "active")
    unaccepted = sum(1 for r in fork_rows if r["status"] != "active")
    print(f"Competition complete: mined={len(fork_rows)}, accepted={accepted}, unaccepted(fork)={unaccepted}", flush=True)
    return block_origins, fork_rows


def clear_cluster_mempool(active, address, max_blocks=16):
    """Mine clearing blocks until every active node reports an empty mempool and matching tip."""
    def _mp_sizes():
        def one(item):
            n, nd = item
            info = json.loads(run_node(n, nd, f"{CLI_PATH} -regtest getmempoolinfo", timeout=25))
            return n, int(info.get("size") or 0)

        with ThreadPoolExecutor(max_workers=max(1, len(active))) as pool:
            return dict(pool.map(one, active.items()))

    def _tips_match(expected_tip):
        def one(item):
            n, nd = item
            return run_node(n, nd, f"{CLI_PATH} -regtest getbestblockhash", timeout=10)

        with ThreadPoolExecutor(max_workers=max(1, len(active))) as pool:
            return all(t == expected_tip for t in pool.map(one, active.items()))

    cleared = 0
    for _ in range(max_blocks):
        sizes = _mp_sizes()
        nonzero = {n: s for n, s in sorted(sizes.items()) if s > 0}
        if not nonzero:
            if cleared > 0:
                # Let async ZMQ CScheduler queues flush clearing blocks before starting probes.
                time.sleep(2.5)
                sizes = _mp_sizes()
                nonzero = {n: s for n, s in sorted(sizes.items()) if s > 0}
                if nonzero:
                    continue
            print(f"Pre-flight cluster mempools verified empty (0 txs across {len(active)} nodes; cleared_blocks={cleared}).", flush=True)
            return cleared

        target = max(nonzero, key=nonzero.get)
        cleared += 1
        print(f"Clearing leftover mempool across cluster {nonzero} via {target} (block {cleared})...", flush=True)
        tip = json.loads(run_node(target, active[target], f"{CLI_PATH} -regtest generatetoaddress 1 {shlex.quote(address)}", timeout=120))[0]
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if _tips_match(tip):
                break
            time.sleep(0.25)

    final_sizes = _mp_sizes()
    remaining = {n: s for n, s in sorted(final_sizes.items()) if s > 0}
    if remaining:
        raise RuntimeError(f"Cluster mempools non-empty after {max_blocks} clearing blocks: {remaining}")
    return cleared


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id", help="Unique run identifier for metrics.sqlite")
    parser.add_argument("--origin", default="node1", help="Mining origin node or 'all' (default: node1)")
    parser.add_argument("--compete", action="store_true", help="Run 4 independent competing miner loops (allows stale forks)")
    parser.add_argument("--blocks", type=int, default=50, help="Number of blocks to mine when --duration is 0 (default: 50)")
    parser.add_argument("--duration", type=float, default=0.0, help="Wall-clock run duration in seconds (overrides --blocks when > 0)")
    parser.add_argument("--seed", type=int, default=7, help="RNG seed for block and tx schedules")
    parser.add_argument("--mean-interval", type=float, default=1.0, help="Mean block interval in seconds")
    parser.add_argument("--tx-rate", type=float, default=0.0, help="Mean transactions/sec across all nodes (0=empty)")
    parser.add_argument("--tx-type", choices=ALL_ADDR_TYPES, default="mixed", help="Transaction address profile")
    parser.add_argument("--tx-schedule", choices=("steady", "wave"), default="steady", help="Tx load profile across run time")
    parser.add_argument("--presign", action="store_true", help="Pre-sign txs from confirmed UTXOs before t=0 for high-rate sendrawtransaction injection")
    parser.add_argument("--clock-gate-ms", type=float, default=2.5, help="Max clock offset/dispersion in ms")
    parser.add_argument("--address", default=DEFAULT_ADDR, help="Regtest mining address (defaults to per-node miner wallets)")
    args = parser.parse_args()

    inventory = yaml.safe_load(INVENTORY.read_text())["nodes"]
    active = {k: v for k, v in inventory.items() if v["status"] == "active"}
    eff_origin = "all" if args.compete else args.origin
    if eff_origin != "all" and eff_origin not in active:
        parser.error(f"--origin must be 'all' or one of: {', '.join(active)}")

    duration_s = float(args.duration) if args.duration and args.duration > 0 else None
    expected_s = duration_s if duration_s else (args.blocks * args.mean_interval)
    sample_interval_s = max(2.0, min(10.0, round(expected_s / 50.0, 1)))

    mode_desc = f"duration={duration_s:.0f}s" if duration_s else f"blocks={args.blocks}"
    print(f"=== Pre-flight checks for {args.run_id} (origin={eff_origin}, compete={args.compete}, {mode_desc}, schedule={args.tx_schedule}) ===", flush=True)
    check_mesh()
    clocks_before = check_clocks(active, args.clock_gate_ms)
    print(f"Clocks before: {clocks_before}", flush=True)

    unload_role_wallets(active)
    clear_cluster_mempool(active, args.address)

    tx_gen = None
    if args.tx_rate > 0:
        tx_gen = TxGenerator(
            active, args.tx_rate, addr_type=args.tx_type, seed=args.seed + 2000,
            schedule=args.tx_schedule, duration_s=expected_s, presign=args.presign,
        )
        tx_gen.prepare()

    if args.tx_rate == 0 or args.presign:
        unload_role_wallets(active)

    sampler = SnapshotSampler(active, interval_s=sample_interval_s)
    local_proc, remote_pids = start_probes(active)
    block_origins = {}
    fork_rows = []
    tx_summary = None
    snapshot_rows = []
    run_start_utc = None
    run_end_utc = None

    def _stop_tx_once():
        nonlocal tx_summary
        if tx_gen and tx_summary is None:
            tx_summary = tx_gen.stop()
            print(f"TxGenerator summary: {tx_summary}", flush=True)

    try:
        run_start_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        sampler.start()
        if tx_gen:
            tx_gen.start()
        if args.compete:
            block_origins, fork_rows = mine_compete(
                active, args.blocks, args.seed, args.mean_interval, args.address,
                duration_s=duration_s, stop_tx_fn=_stop_tx_once,
            )
        else:
            block_origins, fork_rows = mine_batch(
                eff_origin, active, args.blocks, args.seed, args.mean_interval, args.address, duration_s=duration_s
            )
    finally:
        run_end_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        _stop_tx_once()
        if tx_gen:
            time.sleep(0.5)
        snapshot_rows = sampler.stop()
        print(f"Captured {len(snapshot_rows)} live node snapshots (every {sample_interval_s}s)", flush=True)
        stop_probes(active, local_proc, remote_pids)

    bench_verify = collect_bench_verify(active, run_start_utc, run_end_utc)
    if bench_verify:
        print(f"Bench verify summary: {bench_verify}", flush=True)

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
    tmp_snaps = None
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
        if snapshot_rows:
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as sf:
                json.dump(snapshot_rows, sf)
                tmp_snaps = sf.name
            agg_cmd.extend(["--snapshots-json", tmp_snaps])
        active_wsf = detect_active_wsf()
        bmw = 3996000 if active_wsf == 4 else 7600000
        conf_p = Path.home() / ".btq/btq.conf"
        if conf_p.is_file():
            for raw in conf_p.read_text().splitlines():
                s = raw.strip()
                if s.startswith("blockmaxweight="):
                    try:
                        bmw = int(s.split("=", 1)[1].strip())
                    except ValueError:
                        pass
                    break
        run_meta = {
            "regime": "btc_wsf4" if active_wsf == 4 else "btq_wsf16",
            "wsf": active_wsf,
            "blockmaxweight": bmw,
            "duration_s": duration_s,
            "tx_type": args.tx_type,
            "tx_rate": args.tx_rate,
            "tx_schedule": args.tx_schedule,
            "presigned": bool(args.presign),
            "sample_interval_s": sample_interval_s,
            "compete": bool(args.compete),
            "clock_gate_ms": args.clock_gate_ms,
            "tx_summary": tx_summary,
            "bench_verify": bench_verify,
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
        if tmp_snaps:
            Path(tmp_snaps).unlink(missing_ok=True)
        if tmp_meta:
            Path(tmp_meta).unlink(missing_ok=True)

    subprocess.run([sys.executable, str(ROOT / "deploy/analyze_baseline.py"), args.run_id], check=True)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
        print(f"Telemetry run failed: {exc}", file=sys.stderr)
        sys.exit(1)
