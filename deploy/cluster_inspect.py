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


def cmd_wallet_map():
    import textwrap
    nodes = active_nodes()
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
    print(json.dumps({"addresses": addr_map, "count": len(addr_map)}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("peers")
    p_blk = sub.add_parser("block-check")
    p_blk.add_argument("--target", default="", help="Block height or hash (default: tip)")
    sub.add_parser("mempool")
    sub.add_parser("wallet-map")
    p_mine = sub.add_parser("mine")
    p_mine.add_argument("--node", default="node1", help="node1..4 or all")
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
    elif args.cmd == "mine":
        cmd_mine(args.node, args.blocks, args.seed, args.address)


if __name__ == "__main__":
    main()
