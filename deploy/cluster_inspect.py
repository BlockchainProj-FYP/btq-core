#!/usr/bin/env python3
"""Inspect cluster mesh, clocks, peer matrix, blocks, mempool, and mining via SSH/CLI."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import ipaddress
import json
from pathlib import Path
import random
import re
import shlex
import sqlite3
import subprocess
import sys

import yaml

ROOT = Path(__file__).resolve().parent.parent
INVENTORY = Path(__file__).with_name("addressing.yaml")
CLI_PATH = "/home/ubuntu/btq-core/src/btq-cli"
DB_PATH = ROOT / "metrics.sqlite"
DEFAULT_ADDR = "mvPv5KhwPGk8sTP97VgBhCSHkcwcbGW5BK"


def active_nodes():
    nodes = yaml.safe_load(INVENTORY.read_text())["nodes"]
    return {k: v for k, v in nodes.items() if v["status"] == "active"}


def run_node(name, node, cmd, timeout=25):
    argv = ["bash", "-lc", cmd] if name == "node1" else [
        "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", node["ssh_host"], cmd
    ]
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    if proc.returncode:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}")
    return proc.stdout.strip()


def cli_node(name, node, *args, timeout=25):
    cmd = " ".join(shlex.quote(p) for p in [CLI_PATH, "-regtest", *map(str, args)])
    return run_node(name, node, cmd, timeout=timeout)


def parse_chrony(tracking):
    sys_m = re.search(r"^System time\s*:\s*([\d.]+) seconds", tracking, re.M)
    rms_m = re.search(r"^RMS offset\s*:\s*([\d.]+) seconds", tracking, re.M)
    disp_m = re.search(r"^Root dispersion\s*:\s*([\d.]+) seconds", tracking, re.M)
    leap_m = re.search(r"^Leap status\s*:\s*(\w+)", tracking, re.M)
    ref_m = re.search(r"^Reference ID\s*:\s*(.+)$", tracking, re.M)
    return {
        "ref_id": ref_m.group(1).strip() if ref_m else None,
        "sys_ms": round(float(sys_m.group(1)) * 1000.0, 4) if sys_m else None,
        "rms_ms": round(float(rms_m.group(1)) * 1000.0, 4) if rms_m else None,
        "disp_ms": round(float(disp_m.group(1)) * 1000.0, 4) if disp_m else None,
        "leap_status": leap_m.group(1) if leap_m else None,
    }


def extract_ip(addr):
    try:
        return str(ipaddress.ip_address(addr.rsplit(":", 1)[0].strip("[]")))
    except ValueError:
        return addr


SEP = "__BTQ_SEP__"


def collect_node_status(item, all_ips_by_node):
    name, node = item
    cmd = (
        f"echo 0 >/dev/null; "
        f"{CLI_PATH} -regtest getblockchaininfo && echo {SEP} && "
        f"{CLI_PATH} -regtest getpeerinfo && echo {SEP} && "
        f"git -C ~/btq-core rev-parse HEAD && echo {SEP} && "
        f"git -C ~/btq-core rev-parse HEAD:src && echo {SEP} && "
        f"~/btq-core/src/btqd --version | head -n 1 && echo {SEP} && "
        f"chronyc tracking && echo {SEP} && "
        f"{CLI_PATH} -regtest getmempoolinfo"
    )
    entry = {
        "node": name,
        "owner": node["owner"],
        "public_ip": node["public_ip"],
        "mesh": None,
        "error": None,
        "clock": None,
        "mempool": None,
    }
    try:
        parts = run_node(name, node, cmd).split(SEP)
        if len(parts) < 7:
            raise RuntimeError("Incomplete remote status output")
        info = json.loads(parts[0].strip())
        peers = json.loads(parts[1].strip())
        revision = parts[2].strip()
        source_tree = parts[3].strip()
        binary_version = parts[4].strip()
        clock = parse_chrony(parts[5].strip())
        mempool = json.loads(parts[6].strip())
        peer_ips = sorted({
            extract_ip(p.get("addr", "")) for p in peers if p.get("addr")
        })
        entry["mesh"] = {
            "node": name,
            "ip": node["public_ip"],
            "height": info["blocks"],
            "hash": info["bestblockhash"],
            "revision": revision,
            "source_tree": source_tree,
            "binary_version": binary_version,
            "peer_ips": peer_ips,
            "connections": len(peers),
        }
        entry["clock"] = clock
        entry["mempool"] = mempool
    except Exception as exc:
        entry["error"] = str(exc)
    return entry


def cmd_status():
    nodes = active_nodes()
    with ThreadPoolExecutor(max_workers=len(nodes) or 1) as pool:
        entries = list(pool.map(lambda item: collect_node_status(item, nodes), nodes.items()))

    meshes = [e["mesh"] for e in entries if e["mesh"]]
    errors = [e["node"] for e in entries if e["error"]]
    failures = []
    if errors:
        failures.append("unreachable or invalid nodes: " + ", ".join(errors))
    if len({(m["height"], m["hash"]) for m in meshes}) > 1:
        failures.append("best chain tips differ")
    if len({m["source_tree"] for m in meshes}) > 1:
        failures.append("core source trees differ")
    if len({m["binary_version"] for m in meshes}) > 1:
        failures.append("binary version strings differ")
    active_names = set(nodes.keys())
    for m in meshes:
        missing = {nodes[n]["public_ip"] for n in active_names if n != m["node"]} - set(m["peer_ips"])
        if missing:
            failures.append(f'{m["node"]} lacks direct peers: {", ".join(sorted(missing))}')

    print(json.dumps({
        "pass": not failures,
        "failures": failures,
        "nodes": entries,
    }))


def cmd_peers():
    nodes = active_nodes()
    ip_to_node = {v["public_ip"]: k for k, v in nodes.items()}

    def fetch_one(item):
        name, node = item
        cmd = f"{CLI_PATH} -regtest getpeerinfo && echo {SEP} && {CLI_PATH} -regtest getaddednodeinfo"
        try:
            parts = run_node(name, node, cmd).split(SEP)
            peers = json.loads(parts[0].strip())
            added = json.loads(parts[1].strip())
            formatted = []
            for p in peers:
                ip = extract_ip(p.get("addr", ""))
                formatted.append({
                    "id": p.get("id"),
                    "addr": p.get("addr"),
                    "ip": ip,
                    "peer_node": ip_to_node.get(ip),
                    "inbound": p.get("inbound"),
                    "subver": p.get("subver"),
                    "transport": p.get("transport_protocol_type"),
                    "pingtime_ms": round(p["pingtime"] * 1000, 3) if p.get("pingtime") is not None else None,
                    "bytessent": p.get("bytessent"),
                    "bytesrecv": p.get("bytesrecv"),
                    "conntime": p.get("conntime"),
                })
            node_matrix = []
            for target_name, target in nodes.items():
                if target_name == name:
                    continue
                matches = [p for p in formatted if p["ip"] == target["public_ip"]]
                node_matrix.append({
                    "from": name,
                    "to": target_name,
                    "to_ip": target["public_ip"],
                    "connected": len(matches) > 0,
                    "inbound_count": sum(1 for p in matches if p["inbound"]),
                    "outbound_count": sum(1 for p in matches if not p["inbound"]),
                    "min_ping_ms": min((p["pingtime_ms"] for p in matches if p["pingtime_ms"] is not None), default=None),
                    "transports": sorted({p["transport"] for p in matches if p["transport"]}),
                })
            return name, {"peers": formatted, "added": added, "error": None}, node_matrix
        except Exception as exc:
            return name, {"peers": [], "added": [], "error": str(exc)}, []

    with ThreadPoolExecutor(max_workers=len(nodes) or 1) as pool:
        fetched = list(pool.map(fetch_one, nodes.items()))

    per_node = {name: info for name, info, _ in fetched}
    matrix = [row for _, _, rows in fetched for row in rows]
    print(json.dumps({"nodes": per_node, "matrix": matrix}))


def cmd_block_check(target):
    nodes = active_nodes()

    def fetch_blk(item):
        name, node = item
        try:
            if target is None or target == "":
                cmd = f"{CLI_PATH} -regtest getblock $({CLI_PATH} -regtest getbestblockhash) 2"
            elif target.isdigit():
                cmd = f"{CLI_PATH} -regtest getblock $({CLI_PATH} -regtest getblockhash {int(target)}) 2"
            else:
                cmd = f"{CLI_PATH} -regtest getblock {shlex.quote(target)} 2"
            blk = json.loads(run_node(name, node, cmd))
            return name, {
                "hash": blk["hash"],
                "height": blk["height"],
                "time": blk["time"],
                "nTx": blk["nTx"],
                "size": blk["size"],
                "strippedsize": blk["strippedsize"],
                "weight": blk["weight"],
                "confirmations": blk["confirmations"],
                "previousblockhash": blk.get("previousblockhash"),
            }, blk
        except Exception as exc:
            return name, {"error": str(exc)}, None

    with ThreadPoolExecutor(max_workers=len(nodes) or 1) as pool:
        fetched = list(pool.map(fetch_blk, nodes.items()))

    results = {}
    first_block = None
    for name, info, blk in fetched:
        results[name] = info
        if first_block is None and blk is not None:
            first_block = blk

    hashes = {v["hash"] for v in results.values() if "hash" in v}
    errors = [k for k, v in results.items() if "error" in v]
    script_counts = Counter()
    tx_summaries = []
    if first_block:
        for tx in first_block.get("tx", []):
            out_types = [o.get("scriptPubKey", {}).get("type", "unknown") for o in tx.get("vout", [])]
            for t in out_types:
                script_counts[t] += 1
            tx_summaries.append({
                "txid": tx["txid"],
                "vin_count": len(tx.get("vin", [])),
                "vout_count": len(tx.get("vout", [])),
                "size": tx.get("size"),
                "vsize": tx.get("vsize"),
                "weight": tx.get("weight"),
                "out_types": out_types,
            })

    telemetry = []
    if first_block and DB_PATH.exists():
        conn = sqlite3.connect(DB_PATH)
        telemetry = [
            {"run_id": r[0], "node_id": r[1], "t_ns": r[2], "seq": r[3], "gap": bool(r[4])}
            for r in conn.execute(
                "SELECT run_id, node_id, t_ns, seq, gap FROM block_events WHERE block_id = ? ORDER BY run_id, t_ns",
                (first_block["hash"],),
            ).fetchall()
        ]
        conn.close()

    print(json.dumps({
        "consistent": len(hashes) == 1 and len(errors) == 0,
        "nodes": results,
        "script_counts": dict(script_counts),
        "txs": tx_summaries,
        "telemetry": telemetry,
    }))


def cmd_mempool():
    nodes = active_nodes()

    def fetch_mp(item):
        name, node = item
        cmd = f"{CLI_PATH} -regtest getmempoolinfo && echo {SEP} && {CLI_PATH} -regtest getrawmempool true"
        try:
            parts = run_node(name, node, cmd).split(SEP)
            info = json.loads(parts[0].strip())
            raw = json.loads(parts[1].strip())
            return name, info, raw, None
        except Exception as exc:
            return name, None, {}, str(exc)

    with ThreadPoolExecutor(max_workers=len(nodes) or 1) as pool:
        fetched = list(pool.map(fetch_mp, nodes.items()))

    per_node = {}
    tx_presence = {}
    for name, info, raw, err in fetched:
        if err:
            per_node[name] = {"error": err, "count": 0}
            continue
        per_node[name] = {"info": info, "count": len(raw)}
        for txid, meta in raw.items():
            entry = tx_presence.setdefault(txid, {
                "txid": txid,
                "vsize": meta.get("vsize"),
                "weight": meta.get("weight"),
                "fee_btq": meta.get("fees", {}).get("base"),
                "time": meta.get("time"),
                "nodes": [],
            })
            entry["nodes"].append(name)
    tx_list = sorted(tx_presence.values(), key=lambda x: x.get("time") or 0, reverse=True)
    print(json.dumps({"nodes": per_node, "txs": tx_list}))


def cmd_mine(origin, blocks, seed, address):
    nodes = active_nodes()
    if origin != "all" and origin not in nodes:
        raise RuntimeError(f"Unknown node: {origin}")
    rng = random.Random(seed)
    names = list(nodes.keys()) if origin == "all" else [origin]
    node_addrs = {}
    if not address or address == DEFAULT_ADDR:
        for n in set(names):
            try:
                loaded = json.loads(cli_node(n, nodes[n], "listwallets"))
                if "miner" not in loaded:
                    try:
                        cli_node(n, nodes[n], "loadwallet", "miner")
                    except RuntimeError:
                        cli_node(n, nodes[n], "createwallet", "miner")
                node_addrs[n] = cli_node(n, nodes[n], "-rpcwallet=miner", "getnewaddress", "mining", "bech32")
            except Exception:
                node_addrs[n] = DEFAULT_ADDR

    mined = []
    for _ in range(blocks):
        miner = rng.choice(names)
        payout = address if (address and address != DEFAULT_ADDR) else node_addrs.get(miner, DEFAULT_ADDR)
        args = ["-rpcwallet=miner", "generatetoaddress", 1, payout]
        try:
            bhash = json.loads(cli_node(miner, nodes[miner], *args))[0]
        except RuntimeError:
            bhash = json.loads(cli_node(miner, nodes[miner], "generatetoaddress", 1, payout))[0]
        mined.append({"miner": miner, "hash": bhash, "payout": payout})
    print(json.dumps({"blocks": mined, "count": len(mined)}))


def collect_wallet_map(nodes=None):
    import textwrap
    nodes = nodes or active_nodes()
    script = textwrap.dedent(f"""\
        import json, subprocess
        cli = {CLI_PATH!r}
        wallets = json.loads(subprocess.check_output([cli, '-regtest', 'listwallets'], text=True))
        out = {{}}
        for w in wallets:
            addrs = set()
            for call in (['listreceivedbyaddress', '0', 'true'], ['listunspent', '0', '9999999']):
                try:
                    for row in json.loads(subprocess.check_output([cli, '-regtest', f'-rpcwallet={{w}}', *call], text=True)):
                        if row.get('address'):
                            addrs.add(row['address'])
                except Exception:
                    pass
            try:
                for grp in json.loads(subprocess.check_output([cli, '-regtest', f'-rpcwallet={{w}}', 'listaddressgroupings'], text=True)):
                    for entry in grp:
                        if isinstance(entry, list) and entry:
                            addrs.add(entry[0])
            except Exception:
                pass
            out[w] = sorted(addrs)
        print(json.dumps(out))
    """)

    def fetch_node_addrs(item):
        name, node = item
        argv = ["python3", "-"] if name == "node1" else [
            "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", node["ssh_host"], "python3 -"
        ]
        try:
            proc = subprocess.run(argv, input=script, capture_output=True, text=True, timeout=25, check=False)
            if proc.returncode:
                return name, {}
            return name, json.loads(proc.stdout)
        except Exception:
            return name, {}

    with ThreadPoolExecutor(max_workers=len(nodes) or 1) as pool:
        fetched = list(pool.map(fetch_node_addrs, nodes.items()))

    addr_map = {}
    for node_name, wdict in fetched:
        for wallet_name, addrs in wdict.items():
            for a in addrs:
                addr_map[a] = {"node": node_name, "wallet": wallet_name}
    return addr_map


def cmd_wallet_map():
    addr_map = collect_wallet_map()
    print(json.dumps({"addresses": addr_map, "count": len(addr_map)}))


def make_local_rpc():
    import base64, http.client, os
    kv = {}
    with open(os.path.expanduser("~/.btq/btq.conf")) as f:
        for line in f:
            s = line.strip()
            if s and not s.startswith(("#", ";", "[")) and "=" in s:
                k, v = s.split("=", 1)
                kv[k.strip()] = v.strip()
    port = int(kv.get("rpcport", 18443))
    auth = base64.b64encode(f"{kv['rpcuser']}:{kv['rpcpassword']}".encode()).decode()
    conn = [None]

    def call(method, params):
        body = json.dumps({"jsonrpc": "1.0", "id": "replay", "method": method, "params": params})
        headers = {"Content-Type": "application/json", "Authorization": f"Basic {auth}", "Connection": "keep-alive"}
        for attempt in range(2):
            try:
                if conn[0] is None:
                    conn[0] = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
                conn[0].request("POST", "/", body=body, headers=headers)
                resp = conn[0].getresponse()
                data = json.loads(resp.read().decode())
                if data.get("error"):
                    raise RuntimeError(data["error"].get("message") or str(data["error"]))
                return data["result"]
            except Exception:
                if conn[0] is not None:
                    try:
                        conn[0].close()
                    except Exception:
                        pass
                    conn[0] = None
                if attempt == 1:
                    raise
    return call


def cmd_run_replay(run_id):
    if not DB_PATH.exists():
        raise RuntimeError(f"Missing {DB_PATH}")
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    def tbl_exists(name):
        return cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None

    meta_row = None
    if tbl_exists("runs"):
        cols = {r[1] for r in cur.execute("PRAGMA table_info(runs)").fetchall()}
        if "meta_json" in cols:
            r = cur.execute("SELECT origin_node, seed, mean_interval_s, git_revision, meta_json FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if r:
                meta_row = {"origin_node": r[0], "seed": r[1], "mean_interval_s": r[2], "git_revision": r[3], "extra": json.loads(r[4]) if r[4] else None}
        else:
            r = cur.execute("SELECT origin_node, seed, mean_interval_s, git_revision FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if r:
                meta_row = {"origin_node": r[0], "seed": r[1], "mean_interval_s": r[2], "git_revision": r[3], "extra": None}

    events = cur.execute("SELECT block_id, node_id, t_ns FROM block_events WHERE run_id = ?", (run_id,)).fetchall()
    origins = dict(cur.execute("SELECT block_id, origin_node FROM block_origins WHERE run_id = ?", (run_id,)).fetchall()) if tbl_exists("block_origins") else {}
    stats = {}
    if tbl_exists("block_stats"):
        for bid, h, ntx, sz, stsz, wt in cur.execute("SELECT block_id, height, tx_count, size, strippedsize, weight FROM block_stats WHERE run_id = ?", (run_id,)).fetchall():
            stats[bid] = {"height": h, "tx_count": ntx, "size": sz, "strippedsize": stsz, "weight": wt}
    forks = {}
    if tbl_exists("fork_blocks"):
        for bid, h, blen, st, orig, seen in cur.execute("SELECT block_id, height, branchlen, status, origin_node, seen_on_nodes FROM fork_blocks WHERE run_id = ?", (run_id,)).fetchall():
            forks[bid] = {"height": h, "branchlen": blen, "status": st, "origin_node": orig, "seen_on": json.loads(seen) if seen else []}
    tx_cnt_db = cur.execute("SELECT COUNT(DISTINCT tx_id) FROM tx_events WHERE run_id = ?", (run_id,)).fetchone()[0] if tbl_exists("tx_events") else 0
    conn.close()

    by_block_times = {}
    for bid, node_id, t_ns in events:
        by_block_times.setdefault(bid, {})[node_id] = t_ns

    all_bids = list(dict.fromkeys([*by_block_times.keys(), *forks.keys()]))
    addr_map = collect_wallet_map()
    local_rpc = make_local_rpc()

    blocks_out = []
    node_flows = {}
    role_stats = {}
    miner_stats = {}
    script_counts = Counter()
    total_moved = 0.0
    total_fees = 0.0
    total_coinbase = 0.0
    total_txs = 0

    for bid in all_bids:
        fk = forks.get(bid)
        bs = stats.get(bid, {})
        meta_origin = meta_row.get("origin_node") if meta_row else None
        if meta_origin in (None, "", "all"):
            meta_origin = None
        origin_node = (fk.get("origin_node") if fk else None) or origins.get(bid) or meta_origin
        times = by_block_times.get(bid, {})
        anchor_t = times.get(origin_node) if origin_node and origin_node in times else (min(times.values()) if times else None)
        arrivals = {n: round((t - anchor_t) / 1e6, 3) for n, t in times.items()} if anchor_t is not None else {}

        blk_json = None
        try:
            blk_json = local_rpc("getblock", [bid, 3])
        except Exception:
            blk_json = None

        status = fk["status"] if fk else "active"
        height = bs.get("height") or (fk.get("height") if fk else None) or (blk_json.get("height") if blk_json else None)
        coinbase_info = None

        if blk_json:
            txs = blk_json.get("tx", [])
            cb = txs[0] if txs else None
            if cb:
                cb_outs = [o for o in cb.get("vout", []) if (o.get("scriptPubKey") or {}).get("type") != "nulldata"]
                cb_amt = round(sum(float(o.get("value") or 0) for o in cb_outs), 8)
                cb_addr = (cb_outs[0].get("scriptPubKey") or {}).get("address") if cb_outs else None
                cb_owner = addr_map.get(cb_addr) if cb_addr else None
                coinbase_info = {"amount_btq": cb_amt, "address": cb_addr, "owner": cb_owner}

            m_key = origin_node or (cb_owner["node"] if cb_owner else "unknown")
            mst = miner_stats.setdefault(m_key, {"accepted": 0, "unaccepted": 0, "coinbase_btq": 0.0})
            if status == "active":
                mst["accepted"] += 1
                if coinbase_info:
                    mst["coinbase_btq"] = round(mst["coinbase_btq"] + coinbase_info["amount_btq"], 8)
                    total_coinbase += coinbase_info["amount_btq"]
            else:
                mst["unaccepted"] += 1

            if status == "active":
                for tx in txs[1:]:
                    total_txs += 1
                    vin_vals = []
                    from_owners = []
                    for v in tx.get("vin", []):
                        po = v.get("prevout") or {}
                        val = float(po.get("value") or 0)
                        addr = (po.get("scriptPubKey") or {}).get("address")
                        own = addr_map.get(addr) if addr else None
                        vin_vals.append(val)
                        if own:
                            from_owners.append(own)
                    sum_in = sum(vin_vals)
                    sum_all_out = 0.0
                    from_wallets_set = {(o["node"], o["wallet"]) for o in from_owners}
                    src_owner = from_owners[0] if from_owners else None
                    if src_owner:
                        rs = role_stats.setdefault(src_owner["wallet"], {"sent_btq": 0.0, "received_btq": 0.0, "tx_out": 0, "tx_in": 0})
                        rs["tx_out"] += 1
                    for o in tx.get("vout", []):
                        sp = o.get("scriptPubKey") or {}
                        tp = sp.get("type", "unknown")
                        if tp == "nulldata":
                            continue
                        script_counts[tp] += 1
                        val = float(o.get("value") or 0)
                        sum_all_out += val
                        oaddr = sp.get("address")
                        oown = addr_map.get(oaddr) if oaddr else None
                        is_change = bool(oown and (oown["node"], oown["wallet"]) in from_wallets_set)
                        if not is_change:
                            total_moved += val
                            if src_owner:
                                role_stats.setdefault(src_owner["wallet"], {"sent_btq": 0.0, "received_btq": 0.0, "tx_out": 0, "tx_in": 0})["sent_btq"] += val
                            if oown:
                                rcv = role_stats.setdefault(oown["wallet"], {"sent_btq": 0.0, "received_btq": 0.0, "tx_out": 0, "tx_in": 0})
                                rcv["received_btq"] += val
                                rcv["tx_in"] += 1
                            fn = src_owner["node"] if src_owner else "external"
                            tn = oown["node"] if oown else "external"
                            pair_k = f"{fn}->{tn}"
                            nf = node_flows.setdefault(pair_k, {"from": fn, "to": tn, "btq": 0.0, "outputs": 0})
                            nf["btq"] += val
                            nf["outputs"] += 1
                    if sum_in > 0:
                        total_fees += max(0.0, sum_in - sum_all_out)

        blocks_out.append({
            "block_id": bid,
            "height": height,
            "origin_node": origin_node,
            "status": status,
            "tx_count": bs.get("tx_count") or (len(blk_json.get("tx", [])) if blk_json else None),
            "size": bs.get("size") or (blk_json.get("size") if blk_json else None),
            "weight": bs.get("weight") or (blk_json.get("weight") if blk_json else None),
            "time": blk_json.get("time") if blk_json else None,
            "coinbase": coinbase_info,
            "arrivals": arrivals,
        })

    blocks_out.sort(key=lambda b: (b.get("height") is None, b.get("height") or 0, b.get("status") != "active"))
    for nf in node_flows.values():
        nf["btq"] = round(nf["btq"], 4)
    for rs in role_stats.values():
        rs["sent_btq"] = round(rs["sent_btq"], 4)
        rs["received_btq"] = round(rs["received_btq"], 4)

    print(json.dumps({
        "run_id": run_id,
        "meta": meta_row,
        "blocks": blocks_out,
        "money_flow": {
            "total_btq_moved": round(total_moved, 4),
            "total_fees_btq": round(total_fees, 6),
            "total_coinbase_btq": round(total_coinbase, 4),
            "non_coinbase_txs": total_txs,
            "unique_tx_events_db": tx_cnt_db,
            "node_flows": sorted(node_flows.values(), key=lambda x: x["btq"], reverse=True),
            "role_stats": role_stats,
            "miner_stats": dict(sorted(miner_stats.items())),
            "script_counts": dict(script_counts),
        },
    }))


def _pct(vals, p):
    if not vals:
        return None
    s = sorted(vals)
    k = (len(s) - 1) * p
    f = int(k)
    c = min(f + 1, len(s) - 1)
    val = s[f] if f == c else s[f] * (c - k) + s[c] * (k - f)
    return round(val, 3)


def cmd_run_timeseries(run_id):
    if not DB_PATH.exists():
        raise RuntimeError(f"Missing {DB_PATH}")
    inv = active_nodes()
    tenancy = {n: str(v.get("owner") or n).lower() for n, v in inv.items()}

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    def tbl_exists(name):
        return cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None

    meta_row = None
    if tbl_exists("runs"):
        cols = {r[1] for r in cur.execute("PRAGMA table_info(runs)").fetchall()}
        if "meta_json" in cols:
            r = cur.execute("SELECT origin_node, seed, mean_interval_s, git_revision, meta_json FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if r:
                meta_row = {"origin_node": r[0], "seed": r[1], "mean_interval_s": r[2], "git_revision": r[3], "extra": json.loads(r[4]) if r[4] else None}
        else:
            r = cur.execute("SELECT origin_node, seed, mean_interval_s, git_revision FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if r:
                meta_row = {"origin_node": r[0], "seed": r[1], "mean_interval_s": r[2], "git_revision": r[3], "extra": None}

    blk_events = cur.execute("SELECT block_id, node_id, t_ns FROM block_events WHERE run_id = ?", (run_id,)).fetchall()
    tx_events = cur.execute("SELECT tx_id, node_id, t_ns FROM tx_events WHERE run_id = ?", (run_id,)).fetchall() if tbl_exists("tx_events") else []
    origins = dict(cur.execute("SELECT block_id, origin_node FROM block_origins WHERE run_id = ?", (run_id,)).fetchall()) if tbl_exists("block_origins") else {}
    stats = {}
    if tbl_exists("block_stats"):
        for bid, h, ntx, sz, wt in cur.execute("SELECT block_id, height, tx_count, size, weight FROM block_stats WHERE run_id = ?", (run_id,)).fetchall():
            stats[bid] = {"height": h, "tx_count": ntx, "size": sz, "weight": wt}
    forks = {}
    if tbl_exists("fork_blocks"):
        for bid, h, st, orig in cur.execute("SELECT block_id, height, status, origin_node FROM fork_blocks WHERE run_id = ?", (run_id,)).fetchall():
            forks[bid] = {"height": h, "status": st, "origin_node": orig}
    snaps = []
    if tbl_exists("node_snapshots"):
        snaps = cur.execute(
            "SELECT ts_ns, node_id, height, mempool_txs, mempool_bytes, mempool_minfee, peers, avg_ping_ms, chrony_offset_ms "
            "FROM node_snapshots WHERE run_id = ? ORDER BY ts_ns ASC",
            (run_id,),
        ).fetchall()
    conn.close()

    all_ts = [r[2] for r in blk_events] + [r[2] for r in tx_events] + [r[0] for r in snaps]
    if not all_ts:
        print(json.dumps({"run_id": run_id, "meta": meta_row, "duration_s": 0, "bucket_s": 5, "snapshots": [], "blocks": [], "buckets": []}))
        return
    t_min_ns = min(all_ts)
    t_max_ns = max(all_ts)
    duration_s = round(max(1.0, (t_max_ns - t_min_ns) / 1e9), 2)
    bucket_s = max(2, int(round(duration_s / 30)))

    # Group periodic snapshots polled in parallel within +/-1.2s
    snap_groups = []
    for ts_ns, nid, h, m_txs, m_bytes, m_fee, peers, ping, chk in snaps:
        t_s = (ts_ns - t_min_ns) / 1e9
        if not snap_groups or (t_s - snap_groups[-1]["_t_raw"]) > 1.25:
            snap_groups.append({"_t_raw": t_s, "ts": [], "rows": []})
        snap_groups[-1]["ts"].append(t_s)
        snap_groups[-1]["rows"].append({
            "node_id": nid, "height": h, "mempool_txs": m_txs, "mempool_bytes": m_bytes,
            "mempool_minfee": m_fee, "peers": peers, "avg_ping_ms": ping, "chrony_offset_ms": chk,
        })

    seen_snap_nodes = {nid for _, nid, *_ in snaps}
    min_snap_quorum = min(len(seen_snap_nodes), max(2, len(seen_snap_nodes) // 2)) if seen_snap_nodes else 1

    snapshot_series = []
    for g in snap_groups:
        rows = g["rows"]
        if len(rows) < min_snap_quorum:
            continue
        txs_vals = [r["mempool_txs"] for r in rows if r["mempool_txs"] is not None]
        kb_vals = [r["mempool_bytes"] / 1000.0 for r in rows if r["mempool_bytes"] is not None]
        chk_vals = [abs(r["chrony_offset_ms"]) for r in rows if r["chrony_offset_ms"] is not None]
        ping_vals = [r["avg_ping_ms"] for r in rows if r["avg_ping_ms"] is not None]
        peer_vals = [r["peers"] for r in rows if r["peers"] is not None]
        snapshot_series.append({
            "t_s": round(sum(g["ts"]) / len(g["ts"]), 2),
            "avg_mempool_txs": round(sum(txs_vals) / len(txs_vals), 1) if txs_vals else 0,
            "max_mempool_txs": max(txs_vals) if txs_vals else 0,
            "avg_mempool_kb": round(sum(kb_vals) / len(kb_vals), 2) if kb_vals else 0,
            "max_mempool_kb": round(max(kb_vals), 2) if kb_vals else 0,
            "max_chrony_ms": round(max(chk_vals), 4) if chk_vals else None,
            "avg_ping_ms": round(sum(ping_vals) / len(ping_vals), 2) if ping_vals else None,
            "min_peers": min(peer_vals) if peer_vals else None,
        })

    # Per-block time series + WAN/LAN latencies
    by_block = {}
    for bid, nid, t_ns in blk_events:
        by_block.setdefault(bid, {})[nid] = t_ns

    meta_origin = meta_row.get("origin_node") if meta_row else None
    if meta_origin in (None, "", "all"):
        meta_origin = None

    block_pts = []
    all_bids = list(dict.fromkeys([*by_block.keys(), *forks.keys()]))
    for bid in all_bids:
        times = by_block.get(bid, {})
        fk = forks.get(bid)
        bs = stats.get(bid, {})
        orig = (fk.get("origin_node") if fk else None) or origins.get(bid) or meta_origin
        if meta_origin and meta_origin in times:
            anchor_node, anchor_t = meta_origin, times[meta_origin]
        elif times:
            anchor_node, anchor_t = min(times.items(), key=lambda kv: (kv[1], kv[0]))
        else:
            continue
        t_s = round((anchor_t - t_min_ns) / 1e9, 2)
        wan_d, lan_d = [], []
        for nid, t_ns in times.items():
            if nid == anchor_node:
                continue
            d_ms = (t_ns - anchor_t) / 1e6
            if anchor_node in tenancy and nid in tenancy:
                (lan_d if tenancy[nid] == tenancy[anchor_node] else wan_d).append(d_ms)
            else:
                wan_d.append(d_ms)
        block_pts.append({
            "t_s": t_s,
            "block_id": bid,
            "height": bs.get("height") or (fk.get("height") if fk else None),
            "origin_node": orig,
            "status": fk["status"] if fk else "active",
            "tx_count": bs.get("tx_count"),
            "size": bs.get("size"),
            "weight": bs.get("weight"),
            "wan_d": wan_d,
            "lan_d": lan_d,
            "wan_p50_ms": _pct(wan_d, 0.50),
            "wan_p95_ms": _pct(wan_d, 0.95),
        })
    block_pts.sort(key=lambda b: b["t_s"])

    # Per-tx propagation series (MIN t_ns across nodes)
    by_tx = {}
    for tid, _nid, t_ns in tx_events:
        by_tx.setdefault(tid, []).append(t_ns)

    n_buckets = max(1, int(duration_s // bucket_s) + 1)
    buckets = [
        {"idx": i, "t_start_s": i * bucket_s, "t_end_s": (i + 1) * bucket_s, "t_mid_s": round((i + 0.5) * bucket_s, 1),
         "txs_seen": 0, "blocks_won": 0, "blocks_stale": 0, "_weights": [], "_wan": [], "_lan": [], "_tx_lat": []}
        for i in range(n_buckets)
    ]

    for b in block_pts:
        idx = min(n_buckets - 1, max(0, int(b["t_s"] // bucket_s)))
        bk = buckets[idx]
        if b["status"] == "active":
            bk["blocks_won"] += 1
        else:
            bk["blocks_stale"] += 1
        if b["weight"] is not None:
            bk["_weights"].append(b["weight"])
        bk["_wan"].extend(b["wan_d"])
        bk["_lan"].extend(b["lan_d"])

    for _tid, t_list in by_tx.items():
        t_min_tx = min(t_list)
        t_s = (t_min_tx - t_min_ns) / 1e9
        idx = min(n_buckets - 1, max(0, int(t_s // bucket_s)))
        buckets[idx]["txs_seen"] += 1
        for t_ns in t_list:
            if t_ns != t_min_tx:
                buckets[idx]["_tx_lat"].append((t_ns - t_min_tx) / 1e6)

    buckets_out = []
    for bk in buckets:
        wts = bk.pop("_weights")
        wan = bk.pop("_wan")
        lan = bk.pop("_lan")
        txl = bk.pop("_tx_lat")
        bk["tx_rate_s"] = round(bk["txs_seen"] / bucket_s, 2)
        bk["avg_weight"] = round(sum(wts) / len(wts), 1) if wts else None
        bk["max_weight"] = max(wts) if wts else None
        bk["wan_p50_ms"] = _pct(wan, 0.50)
        bk["wan_p95_ms"] = _pct(wan, 0.95)
        bk["lan_p50_ms"] = _pct(lan, 0.50)
        bk["hashtx_p50_ms"] = _pct(txl, 0.50)
        buckets_out.append(bk)

    clean_blocks = [{k: v for k, v in b.items() if k not in ("wan_d", "lan_d")} for b in block_pts]
    print(json.dumps({
        "run_id": run_id,
        "meta": meta_row,
        "duration_s": duration_s,
        "bucket_s": bucket_s,
        "snapshots": snapshot_series,
        "blocks": clean_blocks,
        "buckets": buckets_out,
    }))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("peers")
    p_blk = sub.add_parser("block-check")
    p_blk.add_argument("--target", default="", help="Block height or hash (default: tip)")
    sub.add_parser("mempool")
    sub.add_parser("wallet-map")
    p_rep = sub.add_parser("run-replay")
    p_rep.add_argument("run_id")
    p_ts = sub.add_parser("run-timeseries")
    p_ts.add_argument("run_id")
    p_mine = sub.add_parser("mine")
    p_mine.add_argument("--node", default="node1", help="node1..6 or all")
    p_mine.add_argument("--blocks", type=int, default=1)
    p_mine.add_argument("--seed", type=int, default=7)
    p_mine.add_argument("--address", default=DEFAULT_ADDR)

    args = parser.parse_args()
    if args.cmd == "status":
        cmd_status()
    elif args.cmd == "peers":
        cmd_peers()
    elif args.cmd == "block-check":
        cmd_block_check(args.target)
    elif args.cmd == "mempool":
        cmd_mempool()
    elif args.cmd == "wallet-map":
        cmd_wallet_map()
    elif args.cmd == "run-replay":
        cmd_run_replay(args.run_id)
    elif args.cmd == "run-timeseries":
        cmd_run_timeseries(args.run_id)
    elif args.cmd == "mine":
        cmd_mine(args.node, args.blocks, args.seed, args.address)


if __name__ == "__main__":
    main()
