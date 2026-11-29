#!/usr/bin/env python3
"""Inspect cluster mesh, clocks, peer matrix, blocks, mempool, and mining via SSH/CLI."""

import argparse
from collections import Counter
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


def cmd_status():
    nodes = active_nodes()
    mesh_report = json.loads(
        subprocess.run(
            [sys.executable, str(ROOT / "deploy/mesh_check.py"), "--json"],
            capture_output=True, text=True, timeout=60, check=False,
        ).stdout or "{}"
    )
    node_map = {r["node"]: r for r in mesh_report.get("nodes", [])}
    out = []
    for name, node in nodes.items():
        entry = {
            "node": name,
            "owner": node["owner"],
            "public_ip": node["public_ip"],
            "mesh": node_map.get(name),
            "error": mesh_report.get("errors", {}).get(name),
            "clock": None,
            "mempool": None,
        }
        try:
            entry["clock"] = parse_chrony(run_node(name, node, "chronyc tracking"))
        except Exception as exc:
            entry["clock_error"] = str(exc)
        try:
            entry["mempool"] = json.loads(cli_node(name, node, "getmempoolinfo"))
        except Exception as exc:
            entry["mempool_error"] = str(exc)
        out.append(entry)
    print(json.dumps({
        "pass": mesh_report.get("pass", False),
        "failures": mesh_report.get("failures", []),
        "nodes": out,
    }))


def cmd_peers():
    nodes = active_nodes()
    ip_to_node = {v["public_ip"]: k for k, v in nodes.items()}
    per_node = {}
    matrix = []
    for name, node in nodes.items():
        try:
            peers = json.loads(cli_node(name, node, "getpeerinfo"))
            added = json.loads(cli_node(name, node, "getaddednodeinfo"))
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
            per_node[name] = {"peers": formatted, "added": added, "error": None}
            for target_name, target in nodes.items():
                if target_name == name:
                    continue
                matches = [p for p in formatted if p["ip"] == target["public_ip"]]
                matrix.append({
                    "from": name,
                    "to": target_name,
                    "to_ip": target["public_ip"],
                    "connected": len(matches) > 0,
                    "inbound_count": sum(1 for p in matches if p["inbound"]),
                    "outbound_count": sum(1 for p in matches if not p["inbound"]),
                    "min_ping_ms": min((p["pingtime_ms"] for p in matches if p["pingtime_ms"] is not None), default=None),
                    "transports": sorted({p["transport"] for p in matches if p["transport"]}),
                })
        except Exception as exc:
            per_node[name] = {"peers": [], "added": [], "error": str(exc)}
    print(json.dumps({"nodes": per_node, "matrix": matrix}))


def cmd_block_check(target):
    nodes = active_nodes()
    results = {}
    first_block = None
    for name, node in nodes.items():
        try:
            if target is None or target == "":
                bhash = cli_node(name, node, "getbestblockhash")
            elif target.isdigit():
                bhash = cli_node(name, node, "getblockhash", int(target))
            else:
                bhash = target
            blk = json.loads(cli_node(name, node, "getblock", bhash, "2"))
            results[name] = {
                "hash": blk["hash"],
                "height": blk["height"],
                "time": blk["time"],
                "nTx": blk["nTx"],
                "size": blk["size"],
                "strippedsize": blk["strippedsize"],
                "weight": blk["weight"],
                "confirmations": blk["confirmations"],
                "previousblockhash": blk.get("previousblockhash"),
            }
            if first_block is None:
                first_block = blk
        except Exception as exc:
            results[name] = {"error": str(exc)}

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
    per_node = {}
    tx_presence = {}
    for name, node in nodes.items():
        try:
            info = json.loads(cli_node(name, node, "getmempoolinfo"))
            raw = json.loads(cli_node(name, node, "getrawmempool", "true"))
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
        except Exception as exc:
            per_node[name] = {"error": str(exc), "count": 0}
    tx_list = sorted(tx_presence.values(), key=lambda x: x.get("time") or 0, reverse=True)
    print(json.dumps({"nodes": per_node, "txs": tx_list}))


def cmd_mine(origin, blocks, seed, address):
    nodes = active_nodes()
    if origin != "all" and origin not in nodes:
        raise RuntimeError(f"Unknown node: {origin}")
    rng = random.Random(seed)
    names = list(nodes.keys())
    mined = []
    for _ in range(blocks):
        miner = rng.choice(names) if origin == "all" else origin
        args = [f"-rpcwallet=miner", "generatetoaddress", 1, address] if miner == "node1" else [
            "generatetoaddress", 1, address
        ]
        bhash = json.loads(cli_node(miner, nodes[miner], *args))[0]
        mined.append({"miner": miner, "hash": bhash})
    print(json.dumps({"blocks": mined, "count": len(mined)}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("peers")
    p_blk = sub.add_parser("block-check")
    p_blk.add_argument("--target", default="", help="Block height or hash (default: tip)")
    sub.add_parser("mempool")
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
    elif args.cmd == "mine":
        cmd_mine(args.node, args.blocks, args.seed, args.address)


if __name__ == "__main__":
    main()
