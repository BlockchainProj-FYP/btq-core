#!/usr/bin/env python3
"""Switch the 6-node cluster cleanly between Bitcoin-parity (WSF=4) and BTQ (WSF=16) regimes."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex
import subprocess
import sys
import time

import yaml

ROOT = Path(__file__).resolve().parent.parent
INVENTORY = Path(__file__).with_name("addressing.yaml")
PROFILES_DIR = Path("/home/ubuntu/btq-profiles")

PROFILE_MAP = {
    "btq": "wsf16",
    "wsf16": "wsf16",
    "btc": "wsf4",
    "wsf4": "wsf4",
}

REMOTE_SWITCH_SCRIPT = r"""
import json, os, pathlib, shlex, shutil, subprocess, sys, time

target_wsf = sys.argv[1]
target_name = "btc" if target_wsf == "wsf4" else "btq"
block_max_weight = sys.argv[2] if len(sys.argv) > 2 and sys.argv[2] else ""

profiles_dir = pathlib.Path("/home/ubuntu/btq-profiles")
bin_dir = profiles_dir / target_wsf
for name in ("btqd", "btq-cli"):
    p = bin_dir / name
    if not p.is_file():
        raise RuntimeError(f"Missing profile binary: {p}")

subprocess.run(["sudo", "-n", "systemctl", "stop", "btqd"], check=True, timeout=60)
deadline = time.monotonic() + 20
while time.monotonic() < deadline:
    res = subprocess.run(["systemctl", "is-active", "btqd"], capture_output=True, text=True)
    if res.stdout.strip() != "active":
        break
    time.sleep(0.25)

btq_dir = pathlib.Path.home() / ".btq"
btq_dir.mkdir(parents=True, exist_ok=True)
regtest_link = btq_dir / "regtest"
wsf16_dir = btq_dir / "regtest_wsf16"
wsf4_dir = btq_dir / "regtest_wsf4"

if regtest_link.exists() and not regtest_link.is_symlink():
    if wsf16_dir.exists():
        raise RuntimeError(f"Refusing overwrite: both real {regtest_link} and {wsf16_dir} exist")
    shutil.move(str(regtest_link), str(wsf16_dir))

wsf16_dir.mkdir(parents=True, exist_ok=True)
wsf4_dir.mkdir(parents=True, exist_ok=True)
os.chmod(wsf16_dir, 0o700)
os.chmod(wsf4_dir, 0o700)

target_data = btq_dir / f"regtest_{target_wsf}"
tmp_link = btq_dir / "regtest.tmp"
tmp_link.unlink(missing_ok=True)
tmp_link.symlink_to(target_data)
os.replace(tmp_link, regtest_link)

conf_path = btq_dir / "btq.conf"
if conf_path.exists():
    lines = conf_path.read_text().splitlines()
    desired = {
        "rpcworkqueue": "256",
        "rpcthreads": "16",
        "zmqpubhashtxhwm": "100000",
        "zmqpubhashblockhwm": "10000",
        "checkmempool": "0",
        "checkblockindex": "0",
    }
    if block_max_weight:
        desired["blockmaxweight"] = str(int(block_max_weight))
    found = set()
    out_lines = []
    for line in lines:
        s = line.strip()
        replaced = False
        if s and not s.startswith(("#", ";", "[")) and "=" in s:
            k = s.split("=", 1)[0].strip()
            if k in desired:
                out_lines.append(f"{k}={desired[k]}")
                found.add(k)
                replaced = True
        if not replaced:
            out_lines.append(line)
    missing = [f"{k}={v}" for k, v in desired.items() if k not in found]
    if missing:
        inserted = False
        new_lines = []
        for line in out_lines:
            new_lines.append(line)
            if not inserted and line.strip() == "[regtest]":
                new_lines.extend(missing)
                inserted = True
        if not inserted:
            new_lines.extend(missing)
        out_lines = new_lines
    fd = os.open(str(conf_path) + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(out_lines) + "\n")
    os.replace(str(conf_path) + ".tmp", conf_path)

src_dir = pathlib.Path("/home/ubuntu/btq-core/src")
for name in ("btqd", "btq-cli"):
    dst = src_dir / name
    tmp_bin = src_dir / f"{name}.tmp"
    tmp_bin.unlink(missing_ok=True)
    tmp_bin.symlink_to(bin_dir / name)
    os.replace(tmp_bin, dst)

(profiles_dir / "active_profile").write_text(f"{target_name}\n")
subprocess.run(["sudo", "-n", "systemctl", "start", "btqd"], check=True, timeout=30)
print(json.dumps({
    "profile": target_name,
    "wsf": target_wsf,
    "datadir": str(regtest_link.resolve()),
    "btqd": str((src_dir / "btqd").resolve()),
}))
"""

REMOTE_STATUS_SCRIPT = r"""
import json, pathlib, subprocess

btq_dir = pathlib.Path.home() / ".btq"
src_btqd = pathlib.Path("/home/ubuntu/btq-core/src/btqd")
src_cli = pathlib.Path("/home/ubuntu/btq-core/src/btq-cli")
regtest = btq_dir / "regtest"
prof_file = pathlib.Path("/home/ubuntu/btq-profiles/active_profile")

bmw = None
conf_path = btq_dir / "btq.conf"
if conf_path.exists():
    for line in conf_path.read_text().splitlines():
        s = line.strip()
        if s.startswith("blockmaxweight="):
            bmw = int(s.split("=", 1)[1].strip())

height = None
tip = None
peers = None
try:
    info = json.loads(subprocess.check_output([str(src_cli), "-regtest", "getblockchaininfo"], text=True, timeout=5))
    height = info.get("blocks")
    tip = info.get("bestblockhash")
    peers = len(json.loads(subprocess.check_output([str(src_cli), "-regtest", "getpeerinfo"], text=True, timeout=5)))
except Exception as e:
    tip = f"rpc_err: {e}"

print(json.dumps({
    "active_profile": prof_file.read_text().strip() if prof_file.exists() else "legacy-wsf16",
    "btqd_target": str(src_btqd.resolve()) if src_btqd.exists() else None,
    "regtest_target": str(regtest.resolve()) if regtest.exists() else None,
    "blockmaxweight": bmw,
    "height": height,
    "tip": tip,
    "raw_peers": peers,
}))
"""


def active_nodes():
    inv = yaml.safe_load(INVENTORY.read_text())["nodes"]
    return {k: v for k, v in inv.items() if v.get("status") == "active"}


def run_node(name, node, cmd, timeout=45):
    argv = ["bash", "-lc", cmd] if name == "node1" else [
        "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", node["ssh_host"], cmd
    ]
    res = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"{name}: {res.stderr.strip() or res.stdout.strip() or f'exit {res.returncode}'}")
    return res.stdout.strip()


def cmd_status(nodes):
    def one(item):
        n, nd = item
        return n, json.loads(run_node(n, nd, f"python3 -c {shlex.quote(REMOTE_STATUS_SCRIPT)}", timeout=15))

    with ThreadPoolExecutor(max_workers=max(1, len(nodes))) as pool:
        results = dict(pool.map(one, nodes.items()))
    print(json.dumps(results, indent=2))


def cmd_switch(nodes, target_arg, blockmaxweight=None):
    target_wsf = PROFILE_MAP[target_arg]
    print(f"Switching 6-node cluster to profile '{target_arg}' ({target_wsf})...", flush=True)

    def one(item):
        n, nd = item
        bmw_arg = str(blockmaxweight) if blockmaxweight else ""
        cmd = f"python3 -c {shlex.quote(REMOTE_SWITCH_SCRIPT)} {shlex.quote(target_wsf)} {shlex.quote(bmw_arg)}"
        return n, json.loads(run_node(n, nd, cmd, timeout=90))

    with ThreadPoolExecutor(max_workers=max(1, len(nodes))) as pool:
        switched = dict(pool.map(one, nodes.items()))

    for n, res in sorted(switched.items()):
        print(f"  {n}: profile={res['profile']} ({res['wsf']}) -> {res['datadir']}", flush=True)

    # Wait for RPC readiness on every node
    cli = "/home/ubuntu/btq-core/src/btq-cli"
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        ready = True
        for n, nd in nodes.items():
            try:
                run_node(n, nd, f"{cli} -regtest getblockcount", timeout=5)
            except Exception:
                ready = False
                break
        if ready:
            break
        time.sleep(0.5)

    # Nudge addnode onetry across pairs in case inbound/outbound timing missed initial connect
    for n, nd in nodes.items():
        try:
            peers = json.loads(run_node(n, nd, f"{cli} -regtest getpeerinfo", timeout=8))
            unique_ips = {p.get("addr", "").split(":")[0] for p in peers if p.get("addr")}
            if len(unique_ips) < len(nodes) - 1:
                for pn, pnd in nodes.items():
                    if pn != n:
                        run_node(n, nd, f"{cli} -regtest addnode {pnd['public_ip']}:{int(pnd['p2p_port'])} onetry || true", timeout=8)
        except Exception:
            pass

    time.sleep(2.0)
    mesh = subprocess.run([sys.executable, str(ROOT / "deploy/mesh_check.py")], capture_output=True, text=True)
    print(mesh.stdout.strip(), flush=True)
    if mesh.returncode != 0:
        print(mesh.stderr.strip(), file=sys.stderr, flush=True)
        raise SystemExit(mesh.returncode)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="Show active binary/regtest profile across all nodes")
    for name in ("btc", "btq"):
        p = sub.add_parser(name, help=f"Switch all active nodes to {name} ({PROFILE_MAP[name]})")
        p.add_argument("--blockmaxweight", type=int, help="Optional blockmaxweight override in btq.conf")
    args = parser.parse_args()

    nodes = active_nodes()
    if args.cmd == "status":
        cmd_status(nodes)
    else:
        cmd_switch(nodes, args.cmd, blockmaxweight=args.blockmaxweight)


if __name__ == "__main__":
    main()
