#!/usr/bin/env python3
"""Role-based UTXO fan-out and multi-node Poisson transaction generator."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import random
import shlex
import subprocess
import sys
import threading
import time

import yaml

INVENTORY = Path(__file__).with_name("addressing.yaml")
PROFILE_PATH = Path(__file__).with_name("workload_profile.yaml")
CLI_PATH = "/home/ubuntu/btq-core/src/btq-cli"

CLASSICAL_TYPES = ("bech32", "bech32m", "p2sh-segwit", "legacy")
MODERN_TYPES = ("bech32", "bech32m")
LEGACY_TYPES = ("p2sh-segwit", "legacy")
ALL_ADDR_TYPES = ("mixed", "bech32", "bech32m", "p2sh-segwit", "legacy", "p2mr")

# Unequal role placement across the multi-tenancy mesh:
# - retail_modern runs on every active VM
# - exchange_hot concentrates batching & consolidation on node1, node3, node5
# - legacy_svc sits on node2, node4, node6
ROLE_HOSTS = {
    "retail_modern": ("node1", "node2", "node3", "node4", "node5", "node6"),
    "exchange_hot": ("node1", "node3", "node5"),
    "legacy_svc": ("node2", "node4", "node6"),
}

# Heavy-tailed UTXO denominations (BTQ) kept above Dilithium5 fee floors.
TIER_AMOUNTS = {
    "micro_lt_0.001": 0.004,
    "small_0.001_0.01": 0.010,
    "medium_0.01_0.1": 0.050,
    "large_0.1_1.0": 0.250,
    "whale_ge_1.0": 1.000,
}

ROLE_DEFAULT_COUNTS = {
    "retail_modern": 80,
    "exchange_hot": 70,
    "legacy_svc": 30,
}

REMOTE_WORKER_SCRIPT = r"""
import base64, http.client, json, os, sys, time, urllib.parse

def load_rpc_conf():
    kv = {}
    with open(os.path.expanduser("~/.btq/btq.conf")) as f:
        for line in f:
            s = line.strip()
            if s and not s.startswith(("#", ";", "[")) and "=" in s:
                k, v = s.split("=", 1)
                kv[k.strip()] = v.strip()
    port = int(kv.get("rpcport", 18443))
    auth = base64.b64encode(f"{kv['rpcuser']}:{kv['rpcpassword']}".encode()).decode()
    return port, auth

RPC_PORT, RPC_AUTH = load_rpc_conf()
CONN = [None]

def rpc(wallet, method, params):
    path = f"/wallet/{urllib.parse.quote(wallet)}" if wallet else "/"
    body = json.dumps({"jsonrpc": "1.0", "id": "w", "method": method, "params": params})
    headers = {"Content-Type": "application/json", "Authorization": f"Basic {RPC_AUTH}", "Connection": "keep-alive"}
    for attempt in range(2):
        try:
            if CONN[0] is None:
                CONN[0] = http.client.HTTPConnection("127.0.0.1", RPC_PORT, timeout=20)
            CONN[0].request("POST", path, body=body, headers=headers)
            resp = CONN[0].getresponse()
            raw = resp.read().decode()
            data = json.loads(raw)
            if data.get("error"):
                raise RuntimeError(data["error"].get("message") or str(data["error"]))
            return data["result"]
        except Exception:
            if CONN[0] is not None:
                try:
                    CONN[0].close()
                except Exception:
                    pass
                CONN[0] = None
            if attempt == 1:
                raise

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    req = json.loads(line)
    wallet = req["wallet"]
    try:
        raw = rpc(wallet, "createrawtransaction", [req["inputs"], req["outputs"]])
        t0 = time.perf_counter()
        signed = rpc(wallet, "signrawtransactionwithwallet", [raw])
        sign_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        if not signed.get("complete"):
            raise RuntimeError(f"incomplete signature: {signed.get('errors')}")
        txid = rpc(wallet, "sendrawtransaction", [signed["hex"]])
        dec = rpc(None, "decoderawtransaction", [signed["hex"]])
        outs = [
            {"n": o["n"], "value": o["value"], "addr": (o.get("scriptPubKey") or {}).get("address")}
            for o in dec.get("vout", [])
        ]
        print("OK " + json.dumps({"txid": txid, "sign_ms": sign_ms, "n_in": len(req["inputs"]), "outs": outs}), flush=True)
    except Exception as e:
        print("ERR " + str(e).replace("\n", " "), flush=True)
"""

PRESIGN_WORKER_SCRIPT = r"""
import base64, http.client, json, os, sys, threading, time, urllib.parse
from concurrent.futures import ThreadPoolExecutor

def load_rpc_conf():
    kv = {}
    with open(os.path.expanduser("~/.btq/btq.conf")) as f:
        for line in f:
            s = line.strip()
            if s and not s.startswith(("#", ";", "[")) and "=" in s:
                k, v = s.split("=", 1)
                kv[k.strip()] = v.strip()
    port = int(kv.get("rpcport", 18443))
    auth = base64.b64encode(f"{kv['rpcuser']}:{kv['rpcpassword']}".encode()).decode()
    return port, auth

RPC_PORT, RPC_AUTH = load_rpc_conf()
LOCAL = threading.local()

def rpc(wallet, method, params):
    path = f"/wallet/{urllib.parse.quote(wallet)}" if wallet else "/"
    body = json.dumps({"jsonrpc": "1.0", "id": "p", "method": method, "params": params})
    headers = {"Content-Type": "application/json", "Authorization": f"Basic {RPC_AUTH}", "Connection": "keep-alive"}
    for attempt in range(2):
        conn = getattr(LOCAL, "conn", None)
        try:
            if conn is None:
                conn = http.client.HTTPConnection("127.0.0.1", RPC_PORT, timeout=30)
                LOCAL.conn = conn
            conn.request("POST", path, body=body, headers=headers)
            data = json.loads(conn.getresponse().read().decode())
            if data.get("error"):
                raise RuntimeError(data["error"].get("message") or str(data["error"]))
            return data["result"]
        except Exception:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
                LOCAL.conn = None
            if attempt == 1:
                raise

def sign_one(req):
    wallet = req["wallet"]
    try:
        raw = rpc(wallet, "createrawtransaction", [req["inputs"], req["outputs"]])
        t0 = time.perf_counter()
        signed = rpc(wallet, "signrawtransactionwithwallet", [raw])
        sign_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        if not signed.get("complete"):
            raise RuntimeError(f"incomplete signature: {signed.get('errors')}")
        return {"idx": req["idx"], "hex": signed["hex"], "sign_ms": sign_ms, "n_in": len(req["inputs"])}
    except Exception as e:
        return {"idx": req["idx"], "err": str(e).replace("\n", " ")}

reqs = [json.loads(line) for line in sys.stdin if line.strip() and line.strip() != "DONE"]
with ThreadPoolExecutor(max_workers=4) as pool:
    for res in pool.map(sign_one, reqs):
        print(json.dumps(res), flush=True)
"""

SENDRAW_WORKER_SCRIPT = r"""
import base64, http.client, json, os, queue, sys, threading

def load_rpc_conf():
    kv = {}
    with open(os.path.expanduser("~/.btq/btq.conf")) as f:
        for line in f:
            s = line.strip()
            if s and not s.startswith(("#", ";", "[")) and "=" in s:
                k, v = s.split("=", 1)
                kv[k.strip()] = v.strip()
    port = int(kv.get("rpcport", 18443))
    auth = base64.b64encode(f"{kv['rpcuser']}:{kv['rpcpassword']}".encode()).decode()
    return port, auth

RPC_PORT, RPC_AUTH = load_rpc_conf()
Q = queue.Queue()
OUT_LOCK = threading.Lock()
LOCAL = threading.local()

def send_raw(hex_str):
    body = json.dumps({"jsonrpc": "1.0", "id": "s", "method": "sendrawtransaction", "params": [hex_str]})
    headers = {"Content-Type": "application/json", "Authorization": f"Basic {RPC_AUTH}", "Connection": "keep-alive"}
    for attempt in range(2):
        conn = getattr(LOCAL, "conn", None)
        try:
            if conn is None:
                conn = http.client.HTTPConnection("127.0.0.1", RPC_PORT, timeout=30)
                LOCAL.conn = conn
            conn.request("POST", "/", body=body, headers=headers)
            data = json.loads(conn.getresponse().read().decode())
            if data.get("error"):
                raise RuntimeError(data["error"].get("message") or str(data["error"]))
            return data["result"]
        except Exception:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
                LOCAL.conn = None
            if attempt == 1:
                raise

def worker():
    while True:
        item = Q.get()
        if item is None:
            Q.task_done()
            break
        idx = item["id"]
        try:
            txid = send_raw(item["hex"])
            with OUT_LOCK:
                print(f"OK {idx} {txid}", flush=True)
        except Exception as e:
            err = str(e).replace("\n", " ")
            with OUT_LOCK:
                print(f"ERR {idx} {err}", flush=True)
        finally:
            Q.task_done()

threads = [threading.Thread(target=worker, daemon=True) for _ in range(4)]
for t in threads:
    t.start()

print("READY", flush=True)
for line in sys.stdin:
    s = line.strip()
    if not s:
        continue
    if s == "DONE":
        break
    Q.put(json.loads(s))

for _ in threads:
    Q.put(None)
for t in threads:
    t.join()
"""

BATCH_ADDR_SCRIPT = r"""
import base64, http.client, json, os, sys, urllib.parse
kv = {}
with open(os.path.expanduser("~/.btq/btq.conf")) as f:
    for line in f:
        s = line.strip()
        if s and not s.startswith(("#", ";", "[")) and "=" in s:
            k, v = s.split("=", 1)
            kv[k.strip()] = v.strip()
port = int(kv.get("rpcport", 18443))
auth = base64.b64encode(f"{kv['rpcuser']}:{kv['rpcpassword']}".encode()).decode()
conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
def rpc(wallet, method, params):
    path = f"/wallet/{urllib.parse.quote(wallet)}"
    body = json.dumps({"jsonrpc": "1.0", "id": "a", "method": method, "params": params})
    conn.request("POST", path, body=body, headers={"Content-Type": "application/json", "Authorization": f"Basic {auth}", "Connection": "keep-alive"})
    data = json.loads(conn.getresponse().read().decode())
    if data.get("error"):
        raise RuntimeError(data["error"].get("message") or str(data["error"]))
    return data["result"]
reqs = json.loads(sys.stdin.read())
out = []
for wallet, kind, count in reqs:
    addrs = []
    for _ in range(count):
        if kind == "p2mr":
            addrs.append(rpc(wallet, "getnewdilithiumaddress", [])["address"])
        else:
            addrs.append(rpc(wallet, "getnewaddress", ["", kind]))
    out.append(addrs)
print(json.dumps(out))
"""


def active_nodes():
    inventory = yaml.safe_load(INVENTORY.read_text())["nodes"]
    return {k: v for k, v in inventory.items() if v["status"] == "active"}


def load_profile():
    if not PROFILE_PATH.exists():
        raise RuntimeError(f"Missing {PROFILE_PATH}; run deploy/sample_mainnet.py first")
    return yaml.safe_load(PROFILE_PATH.read_text())


def run_node(name, node, cmd, stdin_data=None, timeout=60):
    argv = ["bash", "-lc", cmd] if name == "node1" else [
        "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", node["ssh_host"], cmd
    ]
    proc = subprocess.run(
        argv, input=stdin_data, capture_output=True, text=True, timeout=timeout, check=False
    )
    if proc.returncode:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}")
    return proc.stdout.strip()


def cli_node(name, node, wallet, *args, timeout=30):
    parts = [CLI_PATH, "-regtest"]
    if wallet:
        parts.append(f"-rpcwallet={wallet}")
    parts.extend(str(a) for a in args)
    return run_node(name, node, " ".join(shlex.quote(p) for p in parts), timeout=timeout)


def ensure_wallet(name, node, wallet):
    loaded = json.loads(cli_node(name, node, None, "listwallets", timeout=30))
    if wallet in loaded:
        return
    try:
        cli_node(name, node, None, "loadwallet", wallet, "true", timeout=180)
    except RuntimeError:
        loaded_now = json.loads(cli_node(name, node, None, "listwallets", timeout=30))
        if wallet in loaded_now:
            return
        try:
            cli_node(name, node, None, "createwallet", wallet, timeout=60)
        except RuntimeError:
            loaded_after = json.loads(cli_node(name, node, None, "listwallets", timeout=30))
            if wallet not in loaded_after:
                raise


def unload_role_wallets(nodes):
    """Unload high-UTXO role wallets before live traffic to avoid SQLite fdatasync stalls."""
    role_names = set(ROLE_HOSTS.keys())

    def _unload_one(name, node):
        loaded = json.loads(cli_node(name, node, None, "listwallets", timeout=30))
        unloaded = []
        for wallet in loaded:
            if wallet in role_names:
                cli_node(name, node, None, "unloadwallet", wallet, "false", timeout=120)
                unloaded.append(wallet)
        return unloaded

    with ThreadPoolExecutor(max_workers=len(nodes)) as pool:
        futs = {name: pool.submit(_unload_one, name, node) for name, node in nodes.items()}
        summary = {name: fut.result() for name, fut in futs.items()}
    total = sum(len(v) for v in summary.values())
    if total:
        print(
            f"Unloaded {total} role wallet(s) before live run: "
            f"{ {k: v for k, v in summary.items() if v} }",
            flush=True,
        )
    return summary


def batch_new_addresses(name, node, requests):
    """requests: list of (wallet, addr_kind, count) -> list of address lists."""
    cmd = f"python3 -c {shlex.quote(BATCH_ADDR_SCRIPT)}"
    raw = run_node(name, node, cmd, stdin_data=json.dumps(requests), timeout=120)
    return json.loads(raw)


def classify_utxo(utxo):
    spk = utxo.get("scriptPubKey", "")
    if spk.startswith("0014") and len(spk) == 44:
        return "bech32"
    if spk.startswith("5120") and len(spk) == 68:
        return "bech32m"
    if spk.startswith("a914") and spk.endswith("87") and len(spk) == 46:
        return "p2sh-segwit"
    if spk.startswith("76a914") and spk.endswith("88ac") and len(spk) == 50:
        return "legacy"
    if spk.startswith("5220") and len(spk) == 68:
        return "p2mr"
    return "other"


def matches_addr_type(utxo, addr_type):
    kind = classify_utxo(utxo)
    if addr_type == "mixed":
        return kind in CLASSICAL_TYPES
    return kind == addr_type


def detect_active_wsf():
    """Return active cluster WITNESS_SCALE_FACTOR (4 for BTC parity, 16 for BTQ default)."""
    prof = Path("/home/ubuntu/btq-profiles/active_profile")
    try:
        if prof.is_file():
            val = prof.read_text().strip().lower()
            if val in ("btc", "wsf4"):
                return 4
            if val in ("btq", "wsf16"):
                return 16
        btqd_path = Path("/home/ubuntu/btq-core/src/btqd")
        if btqd_path.is_symlink() and "wsf4" in str(btqd_path.resolve()):
            return 4
    except OSError:
        pass
    return 16


def estimate_vbytes(addr_type, n_in, n_out, wsf=None):
    eff_wsf = detect_active_wsf() if wsf is None else int(wsf)
    if addr_type == "p2mr":
        per_in = 1900 if eff_wsf == 4 else 1250
        per_out = 40 if eff_wsf == 4 else 36
    elif addr_type in ("mixed", "legacy", "p2sh-segwit"):
        per_in = 115
        per_out = 42
    else:
        per_in = 74
        per_out = 36
    return 12 + per_in * max(1, n_in) + per_out * max(1, n_out)


def pick_fee_rate(rng, profile):
    tiers = profile.get("fee_rate_tiers") or {
        "economy": {"weight": 0.30, "sat_vb_range": [1.5, 4.0]},
        "standard": {"weight": 0.50, "sat_vb_range": [8.0, 18.0]},
        "urgent": {"weight": 0.20, "sat_vb_range": [25.0, 75.0]},
    }
    names = list(tiers.keys())
    weights = [tiers[k]["weight"] for k in names]
    tier = rng.choices(names, weights=weights, k=1)[0]
    lo, hi = tiers[tier]["sat_vb_range"]
    return tier, round(rng.uniform(lo, hi), 2)


def fee_for_tx(addr_type, n_in, n_out, fee_rate_sat_vb=None):
    if fee_rate_sat_vb is not None:
        vbytes = estimate_vbytes(addr_type, n_in, n_out)
        sats = max(int(round(vbytes * fee_rate_sat_vb)), int(round(vbytes * 1.25)))
        return round(sats / 100_000_000, 8)
    per_in = 0.0005 if addr_type == "p2mr" else 0.00004
    return round(per_in * n_in + 0.00002 * n_out, 8)


def ensure_miner_addresses(nodes):
    from concurrent.futures import ThreadPoolExecutor

    def init_one(item):
        host, nd = item
        ensure_wallet(host, nd, "miner")
        addr = cli_node(host, nd, "miner", "getnewaddress", "mining", "bech32")
        return host, addr

    with ThreadPoolExecutor(max_workers=len(nodes) or 1) as pool:
        return dict(pool.map(init_one, nodes.items()))


def allocate_counts(total, weights):
    w_sum = sum(weights.values())
    norm = {k: v / w_sum for k, v in weights.items()} if w_sum > 0 else {}
    raw = {k: total * w for k, w in norm.items()}
    counts = {k: int(v) for k, v in raw.items()}
    remainder = total - sum(counts.values())
    for k in sorted(norm, key=lambda x: raw[x] - counts[x], reverse=True)[:remainder]:
        counts[k] += 1
    return counts


def role_script_weights(role, addr_type, profile):
    if addr_type != "mixed":
        return {addr_type: 1.0}
    aw = profile["address_weights"]
    if role == "legacy_svc":
        return {k: aw[k] for k in LEGACY_TYPES}
    return {k: aw[k] for k in MODERN_TYPES}


def role_tier_weights(role, profile):
    tw = profile["value_tier_weights"]
    if role == "retail_modern":
        return {
            "micro_lt_0.001": tw["micro_lt_0.001"],
            "small_0.001_0.01": tw["small_0.001_0.01"],
            "medium_0.01_0.1": tw["medium_0.01_0.1"],
        }
    if role == "exchange_hot":
        return {
            "small_0.001_0.01": 0.25,
            "medium_0.01_0.1": 0.30,
            "large_0.1_1.0": 0.25,
            "whale_ge_1.0": 0.20,
        }
    return {
        "small_0.001_0.01": 0.45,
        "medium_0.01_0.1": 0.35,
        "large_0.1_1.0": 0.20,
    }


def setup_pool(addr_type="mixed", scale=1.0, seed=7):
    nodes = active_nodes()
    profile = load_profile()
    rng = random.Random(seed)
    ensure_miner_addresses(nodes)

    per_node_reqs = {n: [] for n in nodes}
    per_node_full_cnt = {n: [] for n in nodes}
    per_node_amounts = {n: [] for n in nodes}
    total_new_btq = 0.0

    for role, hosts in ROLE_HOSTS.items():
        target_count = max(1, int(round(ROLE_DEFAULT_COUNTS[role] * scale)))
        s_weights = role_script_weights(role, addr_type, profile)
        t_weights = role_tier_weights(role, profile)
        t_keys = list(t_weights.keys())
        t_probs = list(t_weights.values())

        for host in hosts:
            if host not in nodes:
                continue
            ensure_wallet(host, nodes[host], role)
            existing = json.loads(cli_node(host, nodes[host], role, "listunspent", "1", "9999999"))
            eligible = [u for u in existing if matches_addr_type(u, addr_type) and float(u["amount"]) >= 0.002]
            by_kind = Counter(classify_utxo(u) for u in eligible)
            desired = allocate_counts(target_count, s_weights)
            needed = {k: max(0, tgt - by_kind[k]) for k, tgt in desired.items()}
            print(f"{host}/{role}: existing={dict(by_kind)} creating={needed}")
            for kind, cnt in needed.items():
                if cnt <= 0:
                    continue
                per_node_reqs[host].append((role, kind, min(cnt, 200)))
                per_node_full_cnt[host].append(cnt)
                amts = [TIER_AMOUNTS[rng.choices(t_keys, weights=t_probs, k=1)[0]] for _ in range(cnt)]
                per_node_amounts[host].extend(amts)
                total_new_btq += sum(amts)

    total_new_btq = round(total_new_btq, 8)
    bal = float(cli_node("node1", nodes["node1"], "miner", "getbalance"))
    print(f"node1/miner spendable balance: {bal:.8f} BTQ (need ~{total_new_btq:.8f} BTQ)")
    if total_new_btq > 0 and bal < total_new_btq + 1.0:
        miner_addr = cli_node("node1", nodes["node1"], "miner", "getnewaddress", "", "bech32")
        # Mine in chunks until matured balance covers the fan-out (100-block maturity on regtest).
        for _ in range(25):
            cli_node("node1", nodes["node1"], "miner", "generatetoaddress", "15", miner_addr)
            if float(cli_node("node1", nodes["node1"], "miner", "getbalance")) >= total_new_btq + 1.0:
                break
        bal = float(cli_node("node1", nodes["node1"], "miner", "getbalance"))
        print(f"After maturation mining, node1/miner spendable balance: {bal:.8f} BTQ")
        if bal < total_new_btq + 0.5:
            raise RuntimeError(f"Insufficient spendable balance ({bal:.4f} < {total_new_btq:.4f})")

    def fetch_host_addrs(host):
        reqs = per_node_reqs[host]
        return host, batch_new_addresses(host, nodes[host], reqs) if reqs else []

    all_targets = []
    with ThreadPoolExecutor(max_workers=max(1, len(nodes))) as pool:
        for host, addr_lists in pool.map(fetch_host_addrs, per_node_reqs.keys()):
            if not addr_lists:
                continue
            flat_addrs = []
            for addrs, full_cnt in zip(addr_lists, per_node_full_cnt[host]):
                flat_addrs.extend(addrs[j % len(addrs)] for j in range(full_cnt))
            all_targets.extend(zip(flat_addrs, per_node_amounts[host]))

    chunks = []
    cur_chunk = {}
    for addr, amt in all_targets:
        if addr in cur_chunk or len(cur_chunk) >= 200:
            chunks.append(cur_chunk)
            cur_chunk = {}
        cur_chunk[addr] = amt
    if cur_chunk:
        chunks.append(cur_chunk)

    total_chunks = len(chunks)
    unmined = 0
    miner_addr = cli_node("node1", nodes["node1"], "miner", "getnewaddress", "", "bech32") if chunks else None
    for c_idx, chunk in enumerate(chunks, 1):
        txid = cli_node("node1", nodes["node1"], "miner", "sendmany", "", json.dumps(chunk), timeout=60)
        unmined += 1
        print(f"Funded chunk {c_idx}/{total_chunks} ({len(chunk)} outputs): txid={txid}", flush=True)
        if unmined >= 10 and c_idx < total_chunks:
            cli_node("node1", nodes["node1"], "miner", "generatetoaddress", "1", miner_addr)
            unmined = 0

    if all_targets:
        blk = json.loads(cli_node("node1", nodes["node1"], "miner", "generatetoaddress", "1", miner_addr))[0]
        print(f"Confirmed role fan-out in block {blk}", flush=True)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if all(cli_node(n, nd, None, "getbestblockhash") == blk for n, nd in nodes.items()):
                break
            time.sleep(0.2)

    print_status()


def classify_tier_amount(amt):
    if amt < 0.005:
        return "micro_lt_0.005"
    if amt < 0.02:
        return "small_0.005_0.02"
    if amt < 0.1:
        return "medium_0.02_0.1"
    if amt < 0.5:
        return "large_0.1_0.5"
    return "whale_ge_0.5"


def collect_status():
    from concurrent.futures import ThreadPoolExecutor

    nodes = active_nodes()
    loaded_by_host = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = {
            h: pool.submit(cli_node, h, nd, None, "listwallets")
            for h, nd in nodes.items()
        }
        for h, fut in futs.items():
            try:
                loaded_by_host[h] = set(json.loads(fut.result()))
            except Exception:
                loaded_by_host[h] = set()

    seen = set()
    wallet_candidates = [(h, r) for r, hosts in ROLE_HOSTS.items() for h in hosts]
    for h in nodes:
        wallet_candidates.append((h, "txbench"))
        wallet_candidates.append((h, "testbed_miner" if h == "node3" else "miner"))

    tasks = []
    for host, wallet in wallet_candidates:
        if host in nodes and (host, wallet) not in seen:
            seen.add((host, wallet))
            tasks.append((host, wallet))

    def inspect_one(pair):
        host, wallet = pair
        node = nodes[host]
        try:
            if wallet not in loaded_by_host.get(host, set()):
                try:
                    cli_node(host, node, None, "loadwallet", wallet, "true", timeout=180)
                except RuntimeError:
                    now_loaded = set(json.loads(cli_node(host, node, None, "listwallets", timeout=30)))
                    if wallet not in now_loaded:
                        return None
            winfo = json.loads(cli_node(host, node, wallet, "getwalletinfo", timeout=120))
            utxos = json.loads(cli_node(host, node, wallet, "listunspent", "1", "9999999", timeout=180))
            by_kind = Counter(classify_utxo(u) for u in utxos)
            by_tier = Counter(classify_tier_amount(float(u["amount"])) for u in utxos)
            confirmed_btq = round(sum(float(u["amount"]) for u in utxos), 8)
            return {
                "host": host,
                "wallet": wallet,
                "role": wallet if wallet in ROLE_HOSTS else ("miner" if "miner" in wallet else "legacy_pool"),
                "utxos": len(utxos),
                "by_kind": {k: by_kind[k] for k in (*CLASSICAL_TYPES, "p2mr") if by_kind[k]},
                "by_tier": dict(by_tier),
                "confirmed_btq": confirmed_btq,
                "balance": winfo.get("balance"),
                "unconfirmed_balance": winfo.get("unconfirmed_balance"),
                "immature_balance": winfo.get("immature_balance"),
                "txcount": winfo.get("txcount"),
            }
        except Exception as exc:
            return {"host": host, "wallet": wallet, "error": str(exc)}

    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(inspect_one, tasks))
    return [r for r in results if r is not None]


def print_status(as_json=False):
    entries = collect_status()
    if as_json:
        print(json.dumps({"wallets": entries}))
        return
    for e in entries:
        if e.get("error"):
            print(f"{e['host']}/{e['wallet']}: ERROR {e['error']}")
            continue
        if e["role"] not in ROLE_HOSTS and e["utxos"] == 0 and (e.get("balance") or 0) == 0:
            continue
        summary = ", ".join(f"{k}={v}" for k, v in e["by_kind"].items())
        print(
            f"{e['host']}/{e['wallet']}: utxos={e['utxos']} ({summary or 'empty'}) "
            f"balance={e['confirmed_btq']:.8f} BTQ"
        )


def send_custom_tx(from_node, from_wallet, to_node, to_wallet, to_address, addr_type, n_in, n_out, dry_run=False):
    nodes = active_nodes()
    if from_node not in nodes:
        raise RuntimeError(f"Unknown from_node: {from_node}")
    node = nodes[from_node]
    ensure_wallet(from_node, node, from_wallet)
    utxos = json.loads(cli_node(from_node, node, from_wallet, "listunspent", "1", "9999999"))
    eligible = [u for u in utxos if matches_addr_type(u, addr_type) and float(u["amount"]) >= 0.001]
    if not eligible:
        eligible = [u for u in utxos if float(u["amount"]) >= 0.001]
    if len(eligible) < n_in:
        raise RuntimeError(f"{from_node}/{from_wallet} has only {len(eligible)} eligible UTXOs (need {n_in})")

    eligible.sort(key=lambda u: float(u["amount"]), reverse=True)
    inputs = eligible[:n_in]
    total_in = sum(float(u["amount"]) for u in inputs)
    eff_type = "p2mr" if (addr_type == "p2mr" or any(classify_utxo(u) == "p2mr" for u in inputs)) else addr_type
    fee = fee_for_tx(eff_type, n_in, n_out)
    spendable = round(total_in - fee, 8)
    if spendable < 0.0001 * n_out:
        raise RuntimeError(f"Input sum {total_in:.8f} BTQ too small for {n_out} outputs + {fee:.8f} fee")

    dest_kind = "bech32" if addr_type == "mixed" else addr_type
    dests = []
    if to_address:
        dests.append(to_address)
    else:
        tgt_node = to_node if to_node in nodes else from_node
        ensure_wallet(tgt_node, nodes[tgt_node], to_wallet)
        dests.extend(batch_new_addresses(tgt_node, nodes[tgt_node], [(to_wallet, dest_kind, 1)])[0])
    while len(dests) < n_out:
        addr = batch_new_addresses(from_node, node, [(from_wallet, dest_kind, 1)])[0][0]
        if addr not in dests:
            dests.append(addr)

    total_sats = int(round(spendable * 100_000_000))
    per_out = total_sats // n_out
    outputs = {}
    for i, addr in enumerate(dests):
        sats = per_out if i < n_out - 1 else total_sats - per_out * (n_out - 1)
        outputs[addr] = round(sats / 100_000_000, 8)

    raw = cli_node(
        from_node, node, from_wallet, "createrawtransaction",
        json.dumps([{"txid": u["txid"], "vout": u["vout"]} for u in inputs]),
        json.dumps(outputs),
    )
    signed = json.loads(cli_node(from_node, node, from_wallet, "signrawtransactionwithwallet", raw))
    if not signed.get("complete"):
        raise RuntimeError(f"Signing incomplete: {signed.get('errors')}")
    decoded = json.loads(cli_node(from_node, node, None, "decoderawtransaction", signed["hex"]))
    txid = decoded["txid"]
    if not dry_run:
        txid = cli_node(from_node, node, from_wallet, "sendrawtransaction", signed["hex"])

    return {
        "txid": txid,
        "broadcast": not dry_run,
        "from": f"{from_node}/{from_wallet}",
        "fee_btq": fee,
        "total_in_btq": round(total_in, 8),
        "size": decoded.get("size"),
        "vsize": decoded.get("vsize"),
        "weight": decoded.get("weight"),
        "inputs": [{"txid": u["txid"], "vout": u["vout"], "amount": u["amount"], "kind": classify_utxo(u)} for u in inputs],
        "outputs": outputs,
        "hex": signed["hex"],
        "decoded": decoded,
    }


class TxGenerator:
    """Broadcasts realistic role-driven, heavy-tailed transactions across all active nodes."""

    def __init__(self, nodes, tx_rate, addr_type="mixed", seed=7, schedule="steady", duration_s=None, presign=False):
        self.nodes = nodes
        self.tx_rate = tx_rate
        self.addr_type = addr_type
        self.seed = seed
        self.schedule = schedule or "steady"
        self.duration_s = float(duration_s) if duration_s else None
        self.presign = bool(presign)
        self.start_mono = None
        self.rng = random.Random(seed)
        self.profile = load_profile()
        self.stop_event = threading.Event()
        self.threads = []
        self.ack_threads = []
        self.workers = {}
        self.worker_locks = {}
        self.pool_lock = threading.Lock()
        self.stats_lock = threading.Lock()
        self.utxo_pools = {}
        self.dest_pools = {}
        self.addr_owner = {}
        self.presigned_queues = {}
        self.presign_meta = {}
        self._shares = None
        self._prepared = False
        self.sent = 0
        self.chained_used = 0
        self.errors = 0
        self.error_samples = []
        self.shape_counts = Counter()
        self.role_counts = Counter()
        self.fee_tier_counts = Counter()
        self.fee_rates = []
        self.sign_times_ms = []
        self.sign_inputs = []

    def _compute_host_shares(self):
        rw = self.profile["wallet_role_weights"]
        host_shares = {}
        for h in self.nodes:
            host_shares[h] = sum(rw[r] / len(ROLE_HOSTS[r]) for r, hosts in ROLE_HOSTS.items() if h in hosts)
        total_share = sum(host_shares.values()) or 1.0
        return {h: host_shares[h] / total_share for h in self.nodes}

    def _spawn_ssh_proc(self, host, node, script):
        cmd = [sys.executable, "-u", "-c", script]
        if host != "node1":
            cmd = [
                "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
                node["ssh_host"],
                f"python3 -u -c {shlex.quote(script)}",
            ]
        return subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
        )

    def _build_tx_spec(self, host, role, pool, rng, now_mono):
        shape, n_in, n_out = self._pick_shape_for_role(role, pool, rng)
        inputs = self._pop_inputs(pool, shape, n_in, now_mono)
        if not inputs:
            return None
        total_in = sum(float(u["amount"]) for u in inputs)
        fee_tier, sat_vb = pick_fee_rate(rng, self.profile)
        fee = fee_for_tx(self.addr_type, len(inputs), n_out, fee_rate_sat_vb=sat_vb)
        max_fee = round(total_in * 0.25, 8)
        if fee > max_fee:
            fee = max(fee_for_tx(self.addr_type, len(inputs), n_out, fee_rate_sat_vb=1.5), min(fee, max_fee))
        spendable = round(total_in - fee, 8)
        while spendable < 0.0001 * n_out and n_out > 1:
            n_out -= 1
            fee = fee_for_tx(self.addr_type, len(inputs), n_out, fee_rate_sat_vb=sat_vb)
            if fee > max_fee:
                fee = fee_for_tx(self.addr_type, len(inputs), n_out, fee_rate_sat_vb=1.5)
            spendable = round(total_in - fee, 8)
        if spendable < 0.0001:
            return None
        req = {
            "wallet": role,
            "inputs": [{"txid": u["txid"], "vout": u["vout"]} for u in inputs],
            "outputs": self._build_outputs(host, role, n_out, spendable, rng),
        }
        return {
            "role": role,
            "shape": shape,
            "fee_tier": fee_tier,
            "sat_vb": sat_vb,
            "inputs": inputs,
            "n_in": len(inputs),
            "req": req,
        }

    def _presign_host(self, host, target_n, seed):
        rng = random.Random(seed)
        rw = self.profile["wallet_role_weights"]
        host_roles = [r for r, hosts in ROLE_HOSTS.items() if host in hosts]
        specs = []
        for idx in range(target_n):
            avail = [r for r in host_roles if self.utxo_pools.get((host, r))]
            if not avail:
                break
            r_weights = [rw[r] / len(ROLE_HOSTS[r]) for r in avail]
            role = rng.choices(avail, weights=r_weights, k=1)[0]
            spec = self._build_tx_spec(host, role, self.utxo_pools[(host, role)], rng, 0.0)
            if not spec:
                continue
            spec["idx"] = len(specs)
            specs.append(spec)
        if not specs:
            return host, []

        proc = self._spawn_ssh_proc(host, self.nodes[host], PRESIGN_WORKER_SCRIPT)
        payload = "".join(
            json.dumps({"idx": s["idx"], "wallet": s["req"]["wallet"], "inputs": s["req"]["inputs"], "outputs": s["req"]["outputs"]}) + "\n"
            for s in specs
        ) + "DONE\n"
        out, err = proc.communicate(payload, timeout=180)
        if proc.returncode != 0:
            raise RuntimeError(f"Presign worker {host} failed: {err.strip()}")
        signed_items = []
        sign_errs = 0
        for line in out.splitlines():
            s = line.strip()
            if not s:
                continue
            res = json.loads(s)
            if res.get("hex"):
                spec = specs[res["idx"]]
                signed_items.append({
                    "hex": res["hex"],
                    "shape": spec["shape"],
                    "role": spec["role"],
                    "fee_tier": spec["fee_tier"],
                    "sat_vb": spec["sat_vb"],
                    "sign_ms": res.get("sign_ms"),
                    "n_in": res.get("n_in", spec["n_in"]),
                })
            else:
                sign_errs += 1
        if sign_errs:
            print(f"Warning: {host} presign skipped {sign_errs} specs", flush=True)
        return host, signed_items

    def prepare(self):
        """Scan UTXOs, allocate fresh destination pools, pre-sign txs, and warm remote SSH workers."""
        if self._prepared:
            return
        out_weights = self.profile["output_address_weights"] if self.addr_type == "mixed" else {self.addr_type: 1.0}
        out_types = list(out_weights.keys())
        out_probs = list(out_weights.values())

        for host, node in self.nodes.items():
            reqs = []
            dest_roles = [r for r, hosts in ROLE_HOSTS.items() if host in hosts]
            for role in dest_roles:
                ensure_wallet(host, node, role)
                utxos = json.loads(cli_node(host, node, role, "listunspent", "1", "9999999", timeout=180))
                min_amt = 0.003 if self.addr_type == "p2mr" else 0.001
                eligible = [
                    u for u in utxos
                    if matches_addr_type(u, self.addr_type) and float(u["amount"]) >= min_amt
                ]
                self.rng.shuffle(eligible)
                self.utxo_pools[(host, role)] = eligible
                for _ in range(16):
                    if role == "legacy_svc" and self.addr_type == "mixed":
                        kind = self.rng.choices(LEGACY_TYPES, weights=[0.58, 0.42], k=1)[0]
                    else:
                        kind = self.rng.choices(out_types, weights=out_probs, k=1)[0]
                    reqs.append((role, kind, 1))

            if reqs:
                addr_lists = batch_new_addresses(host, node, reqs)
                idx = 0
                for role in dest_roles:
                    addrs = [addr_lists[idx + j][0] for j in range(16)]
                    self.dest_pools[(host, role)] = addrs
                    for a in addrs:
                        self.addr_owner[a] = (host, role)
                    idx += 16

        counts = {f"{h}/{r}": len(q) for (h, r), q in sorted(self.utxo_pools.items())}
        if sum(counts.values()) == 0:
            raise RuntimeError(f"No confirmed {self.addr_type} UTXOs; run tx_workload.py setup")

        shares = self._compute_host_shares()
        self._shares = shares
        if self.presign:
            t_ps0 = time.monotonic()
            expected_s = self.duration_s or 60.0
            avg_mult = 0.98 if self.schedule == "wave" else 1.0
            target_total = int(math.ceil(self.tx_rate * expected_s * avg_mult * 1.35)) + 60
            with ThreadPoolExecutor(max_workers=len(self.nodes) or 1) as pool:
                futs = [
                    pool.submit(
                        self._presign_host, h, max(10, int(math.ceil(target_total * shares[h]))), self.seed + 700 + i * 37
                    )
                    for i, h in enumerate(self.nodes)
                ]
                for fut in futs:
                    h, items = fut.result()
                    self.presigned_queues[h] = items
                    for it in items:
                        if it.get("sign_ms") is not None:
                            self.sign_times_ms.append(float(it["sign_ms"]))
                            self.sign_inputs.append(int(it.get("n_in") or 1))
            total_ps = sum(len(q) for q in self.presigned_queues.values())
            ps_elapsed = time.monotonic() - t_ps0
            s_sorted = sorted(self.sign_times_ms)
            p50_s = s_sorted[len(s_sorted) // 2] if s_sorted else 0.0
            print(
                f"TxGenerator pre-signed {total_ps}/{target_total} txs in {ps_elapsed:.1f}s "
                f"(sign p50={p50_s:.2f}ms, mode=presign, {self.tx_rate} tx/s, schedule={self.schedule}): "
                f"queues={{ {', '.join(f'{k}:{len(v)}' for k, v in sorted(self.presigned_queues.items()))} }}",
                flush=True,
            )
            for h, node in self.nodes.items():
                proc = self._spawn_ssh_proc(h, node, SENDRAW_WORKER_SCRIPT)
                ready = proc.stdout.readline().strip()
                if ready != "READY":
                    raise RuntimeError(f"Sendraw worker {h} failed handshake: {ready}")
                self.workers[h] = proc
                self.worker_locks[h] = threading.Lock()
                t_ack = threading.Thread(target=self._ack_reader, args=(h, proc), daemon=True)
                t_ack.start()
                self.ack_threads.append(t_ack)
        else:
            for h, node in self.nodes.items():
                self.workers[h] = self._spawn_ssh_proc(h, node, REMOTE_WORKER_SCRIPT)
                self.worker_locks[h] = threading.Lock()
            print(
                f"TxGenerator ready ({self.addr_type}, {self.tx_rate} tx/s, schedule={self.schedule}, "
                f"{len(self.nodes)} workers): pools={counts}",
                flush=True,
            )
        self._prepared = True

    def start(self):
        if not self._prepared:
            self.prepare()

        shares = self._shares or self._compute_host_shares()
        self.start_mono = time.monotonic()
        target_fn = self._run_host_presigned if self.presign else self._run_host
        for idx, h in enumerate(self.nodes):
            h_rate = self.tx_rate * shares[h]
            if h_rate <= 0:
                continue
            t = threading.Thread(target=target_fn, args=(h, h_rate, self.seed + 300 + idx * 41), daemon=True)
            t.start()
            self.threads.append(t)

    def _pick_shape_for_role(self, role, pool, rng):
        sw = self.profile["tx_shape_weights"]
        if role == "exchange_hot":
            choices = ["batch_payout", "consolidation", "multi_in_out"]
            weights = [sw["batch_payout"], sw["consolidation"], sw["multi_in_out"]]
            shape = rng.choices(choices, weights=weights, k=1)[0]
            if shape == "batch_payout":
                n_out = rng.choices([3, 4, 5, 6, 7], weights=[0.25, 0.30, 0.20, 0.15, 0.10], k=1)[0]
                return shape, 1, n_out
            if shape == "consolidation":
                n_in = min(len(pool), rng.choices([3, 4, 5, 6, 8], weights=[0.35, 0.25, 0.15, 0.15, 0.10], k=1)[0])
                return shape, n_in, 1
            n_in = min(len(pool), 3)
            return shape, n_in, 3

        choices = ["1in_2out", "1in_1out", "2in_2out", "2in_1out"]
        weights = [sw["1in_2out"], sw["1in_1out"], sw["2in_2out"], sw["2in_1out"]]
        shape = rng.choices(choices, weights=weights, k=1)[0]
        io_map = {"1in_2out": (1, 2), "1in_1out": (1, 1), "2in_2out": (2, 2), "2in_1out": (2, 1)}
        n_in, n_out = io_map[shape]
        return shape, min(len(pool), n_in), n_out

    def _pop_inputs(self, pool, shape, n_in, now_mono):
        ready_idxs = [i for i, u in enumerate(pool) if u.get("_ready_at", 0.0) <= now_mono]
        if not ready_idxs:
            return []
        if shape == "batch_payout":
            best_idx = max(ready_idxs, key=lambda i: float(pool[i]["amount"]))
            return [pool.pop(best_idx)]
        take = min(n_in, len(ready_idxs))
        if shape == "consolidation":
            ready_idxs.sort(key=lambda i: float(pool[i]["amount"]))
            chosen = sorted(ready_idxs[:take], reverse=True)
            return [pool.pop(i) for i in chosen]
        chosen = sorted(ready_idxs[:take], reverse=True)
        return [pool.pop(i) for i in chosen]

    def _build_outputs(self, sender_host, sender_role, n_out, spendable, rng):
        all_keys = list(self.dest_pools.keys())
        peer_keys = [k for k in all_keys if k[0] != sender_host] or all_keys
        chosen = [rng.choice(self.dest_pools[rng.choice(peer_keys)])]
        if n_out >= 2 and sender_role != "exchange_hot":
            for addr in rng.sample(self.dest_pools[(sender_host, sender_role)], len(self.dest_pools[(sender_host, sender_role)])):
                if addr not in chosen:
                    chosen.append(addr)
                    break
        while len(chosen) < n_out:
            k = rng.choice(peer_keys)
            addr = rng.choice(self.dest_pools[k])
            if addr not in chosen:
                chosen.append(addr)

        if n_out == 1:
            return {chosen[0]: spendable}

        weights = [rng.uniform(0.2, 0.8) for _ in range(n_out)]
        total_w = sum(weights)
        total_sats = int(round(spendable * 100_000_000))
        amounts_sats = [max(1000, int(total_sats * w / total_w)) for w in weights[:-1]]
        last_sats = total_sats - sum(amounts_sats)
        if last_sats < 1000:
            amounts_sats = [total_sats // n_out] * (n_out - 1)
            last_sats = total_sats - sum(amounts_sats)
        amounts_sats.append(last_sats)
        return {addr: round(sats / 100_000_000, 8) for addr, sats in zip(chosen, amounts_sats)}

    def _rate_multiplier(self, now_mono):
        if self.schedule != "wave" or not self.duration_s or not self.start_mono:
            return 1.0
        frac = (now_mono - self.start_mono) / max(1.0, self.duration_s)
        if frac < 0.20:
            return 0.25
        if frac < 0.75:
            return 1.60
        return 0.20

    def _ack_reader(self, host, proc):
        for line in proc.stdout:
            s = line.strip()
            if not s:
                continue
            parts = s.split(" ", 2)
            tag = parts[0]
            try:
                idx = int(parts[1])
            except (IndexError, ValueError):
                continue
            meta = self.presign_meta.get((host, idx))
            if tag == "OK" and meta:
                with self.stats_lock:
                    self.sent += 1
                    self.shape_counts[meta["shape"]] += 1
                    self.role_counts[meta["role"]] += 1
                    self.fee_tier_counts[meta["fee_tier"]] += 1
                    self.fee_rates.append(meta["sat_vb"])
            elif tag == "ERR":
                err_msg = parts[2] if len(parts) > 2 else "unknown"
                role = meta["role"] if meta else "presign"
                with self.stats_lock:
                    self.errors += 1
                    if len(self.error_samples) < 5:
                        self.error_samples.append(f"{host}/{role}: {err_msg}")

    def _run_host_presigned(self, host, host_rate, seed):
        rng = random.Random(seed)
        q = self.presigned_queues.get(host, [])
        proc = self.workers[host]
        for idx, item in enumerate(q):
            if self.stop_event.is_set():
                break
            self.presign_meta[(host, idx)] = item
            try:
                with self.worker_locks[host]:
                    proc.stdin.write(json.dumps({"id": idx, "hex": item["hex"]}) + "\n")
                    proc.stdin.flush()
            except OSError as exc:
                with self.stats_lock:
                    self.errors += 1
                    if len(self.error_samples) < 5:
                        self.error_samples.append(f"{host}/{item['role']}: {exc}")
                break
            mult = self._rate_multiplier(time.monotonic())
            wait_s = rng.expovariate(max(0.05, host_rate * mult))
            if self.stop_event.wait(wait_s):
                break

    def _run_host(self, host, host_rate, seed):
        rng = random.Random(seed)
        rw = self.profile["wallet_role_weights"]
        host_roles = [r for r, hosts in ROLE_HOSTS.items() if host in hosts]
        min_amt = 0.003 if self.addr_type == "p2mr" else 0.002

        while not self.stop_event.is_set():
            now_mono = time.monotonic()
            spec = None
            with self.pool_lock:
                avail = [
                    r for r in host_roles
                    if any(u.get("_ready_at", 0.0) <= now_mono for u in self.utxo_pools.get((host, r), []))
                ]
                if avail:
                    r_weights = [rw[r] / len(ROLE_HOSTS[r]) for r in avail]
                    role = rng.choices(avail, weights=r_weights, k=1)[0]
                    spec = self._build_tx_spec(host, role, self.utxo_pools[(host, role)], rng, now_mono)

            if not spec:
                if self.stop_event.wait(0.05):
                    break
                continue

            role = spec["role"]
            shape = spec["shape"]
            fee_tier = spec["fee_tier"]
            sat_vb = spec["sat_vb"]
            inputs = spec["inputs"]
            req = spec["req"]
            proc = self.workers[host]
            try:
                with self.worker_locks[host]:
                    proc.stdin.write(json.dumps(req) + "\n")
                    proc.stdin.flush()
                    reply = proc.stdout.readline().strip()
                if reply.startswith("OK "):
                    info = json.loads(reply[3:])
                    txid = info["txid"]
                    outs = info.get("outs") or []
                    sign_ms = info.get("sign_ms")
                    n_in_tx = info.get("n_in", len(inputs))
                    next_depth = max((u.get("_depth", 0) for u in inputs), default=0) + 1
                    used_chain = any(u.get("_depth", 0) > 0 for u in inputs)
                    if next_depth < 12 and outs:
                        with self.pool_lock:
                            for o in outs:
                                val = float(o.get("value") or 0)
                                owner = self.addr_owner.get(o.get("addr"))
                                if owner and owner[0] == host and val >= min_amt:
                                    dh, dr = owner
                                    self.utxo_pools.setdefault((dh, dr), []).append({
                                        "txid": txid,
                                        "vout": o["n"],
                                        "amount": val,
                                        "_depth": next_depth,
                                        "_ready_at": 0.0,
                                    })
                    with self.stats_lock:
                        self.sent += 1
                        if used_chain:
                            self.chained_used += 1
                        self.shape_counts[shape] += 1
                        self.role_counts[role] += 1
                        self.fee_tier_counts[fee_tier] += 1
                        self.fee_rates.append(sat_vb)
                        if sign_ms is not None:
                            self.sign_times_ms.append(float(sign_ms))
                            self.sign_inputs.append(int(n_in_tx))
                else:
                    with self.stats_lock:
                        self.errors += 1
                        if len(self.error_samples) < 5:
                            self.error_samples.append(f"{host}/{role}: {reply}")
            except OSError as exc:
                with self.stats_lock:
                    self.errors += 1
                    if len(self.error_samples) < 5:
                        self.error_samples.append(f"{host}/{role}: {exc}")

            mult = self._rate_multiplier(time.monotonic())
            wait_s = rng.expovariate(max(0.05, host_rate * mult))
            if self.stop_event.wait(wait_s):
                break

    def stop(self):
        self.stop_event.set()
        for t in self.threads:
            t.join(timeout=10)
        for proc in self.workers.values():
            try:
                if proc.stdin:
                    if self.presign:
                        proc.stdin.write("DONE\n")
                        proc.stdin.flush()
                    proc.stdin.close()
            except OSError:
                pass
        for t in self.ack_threads:
            t.join(timeout=12)
        for proc in self.workers.values():
            try:
                proc.wait(timeout=8)
            except (OSError, subprocess.TimeoutExpired):
                proc.kill()
                proc.wait()
        rates_sorted = sorted(self.fee_rates)
        sign_sorted = sorted(self.sign_times_ms)
        total_sig_in = sum(self.sign_inputs)
        sign_summary = None
        if sign_sorted:
            p95_idx = min(len(sign_sorted) - 1, int(0.95 * (len(sign_sorted) - 1)))
            sign_summary = {
                "n": len(sign_sorted),
                "total_inputs": total_sig_in,
                "mode": "presign" if self.presign else "live",
                "p50_ms": round(sign_sorted[len(sign_sorted) // 2], 3),
                "p95_ms": round(sign_sorted[p95_idx], 3),
                "max_ms": round(sign_sorted[-1], 3),
                "mean_per_tx_ms": round(sum(sign_sorted) / len(sign_sorted), 3),
                "mean_per_txin_ms": round(sum(sign_sorted) / total_sig_in, 3) if total_sig_in else None,
            }
        return {
            "sent": self.sent,
            "chained_spent": self.chained_used,
            "errors": self.errors,
            "presigned": self.presign,
            "roles": dict(self.role_counts),
            "shapes": dict(self.shape_counts),
            "fee_tiers": dict(self.fee_tier_counts),
            "fee_sat_vb": {
                "min": rates_sorted[0],
                "p50": rates_sorted[len(rates_sorted) // 2],
                "max": rates_sorted[-1],
            } if rates_sorted else None,
            "sign_ms": sign_summary,
            "error_samples": self.error_samples,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_setup = sub.add_parser("setup", help="Create role wallets and fan out heavy-tailed confirmed UTXOs")
    p_setup.add_argument("--addr-type", choices=ALL_ADDR_TYPES, default="mixed")
    p_setup.add_argument("--scale", type=float, default=1.0, help="Scale factor on default UTXO counts per role")
    p_setup.add_argument("--seed", type=int, default=7)

    p_status = sub.add_parser("status", help="Show confirmed role-wallet UTXOs across active nodes")
    p_status.add_argument("--json", action="store_true", help="Emit JSON inventory")

    p_custom = sub.add_parser("send-custom", help="Build, sign, and optionally broadcast one custom tx")
    p_custom.add_argument("--from-node", default="node1")
    p_custom.add_argument("--from-wallet", default="retail_modern")
    p_custom.add_argument("--to-node", default="node3")
    p_custom.add_argument("--to-wallet", default="retail_modern")
    p_custom.add_argument("--to-address", default="")
    p_custom.add_argument("--addr-type", choices=ALL_ADDR_TYPES, default="bech32")
    p_custom.add_argument("--n-in", type=int, default=1)
    p_custom.add_argument("--n-out", type=int, default=2)
    p_custom.add_argument("--dry-run", action="store_true")

    args = parser.parse_args()
    if args.cmd == "setup":
        setup_pool(addr_type=args.addr_type, scale=args.scale, seed=args.seed)
    elif args.cmd == "status":
        print_status(as_json=args.json)
    elif args.cmd == "send-custom":
        print(json.dumps(send_custom_tx(
            args.from_node, args.from_wallet, args.to_node, args.to_wallet,
            args.to_address or None, args.addr_type, args.n_in, args.n_out, dry_run=args.dry_run
        )))


if __name__ == "__main__":
    main()
