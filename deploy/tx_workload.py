#!/usr/bin/env python3
"""UTXO fan-out setup and multi-node Poisson transaction generator."""

import argparse
import json
from pathlib import Path
import queue
import random
import shlex
import subprocess
import sys
import threading
import time

import yaml

INVENTORY = Path(__file__).with_name("addressing.yaml")
CLI_PATH = "/home/ubuntu/btq-core/src/btq-cli"
WALLET_NAME = "txbench"

REMOTE_WORKER_SCRIPT = r"""
import json, subprocess, sys
CLI = "/home/ubuntu/btq-core/src/btq-cli"
WALLET = "txbench"
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    req = json.loads(line)
    try:
        raw = subprocess.check_output(
            [CLI, "-regtest", f"-rpcwallet={WALLET}", "createrawtransaction",
             json.dumps([{"txid": req["txid"], "vout": req["vout"]}]),
             json.dumps({req["dest"]: req["amount"]})],
            stderr=subprocess.STDOUT, text=True
        ).strip()
        signed_json = subprocess.check_output(
            [CLI, "-regtest", f"-rpcwallet={WALLET}", "signrawtransactionwithwallet", raw],
            stderr=subprocess.STDOUT, text=True
        )
        signed = json.loads(signed_json)
        if not signed.get("complete"):
            raise RuntimeError(f"incomplete signature: {signed.get('errors')}")
        txid = subprocess.check_output(
            [CLI, "-regtest", f"-rpcwallet={WALLET}", "sendrawtransaction", signed["hex"]],
            stderr=subprocess.STDOUT, text=True
        ).strip()
        print("OK " + txid, flush=True)
    except subprocess.CalledProcessError as e:
        print("ERR " + (e.output or str(e)).strip().replace("\n", " "), flush=True)
    except Exception as e:
        print("ERR " + str(e).replace("\n", " "), flush=True)
"""


def active_nodes():
    inventory = yaml.safe_load(INVENTORY.read_text())["nodes"]
    return {k: v for k, v in inventory.items() if v["status"] == "active"}


def run_node(name, node, cmd, timeout=30):
    argv = ["bash", "-lc", cmd] if name == "node1" else [
        "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", node["ssh_host"], cmd
    ]
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    if proc.returncode:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}")
    return proc.stdout.strip()


def cli_node(name, node, wallet, *args, timeout=30):
    wallet_arg = f"-rpcwallet={wallet}" if wallet else ""
    parts = [CLI_PATH, "-regtest"]
    if wallet_arg:
        parts.append(wallet_arg)
    parts.extend(str(a) for a in args)
    cmd = " ".join(shlex.quote(p) for p in parts)
    return run_node(name, node, cmd, timeout=timeout)


def ensure_wallet(name, node, wallet=WALLET_NAME):
    loaded = json.loads(cli_node(name, node, None, "listwallets"))
    if wallet in loaded:
        return
    try:
        cli_node(name, node, None, "loadwallet", wallet)
    except RuntimeError:
        cli_node(name, node, None, "createwallet", wallet)


def new_address(name, node, addr_type):
    if addr_type == "p2mr":
        res = json.loads(cli_node(name, node, WALLET_NAME, "getnewdilithiumaddress"))
        return res["address"]
    return cli_node(name, node, WALLET_NAME, "getnewaddress", "", addr_type)


def matches_addr_type(utxo, addr_type):
    spk = utxo.get("scriptPubKey", "")
    if addr_type == "bech32":
        return spk.startswith("0014") and len(spk) == 44
    if addr_type == "p2mr":
        return spk.startswith("5220") and len(spk) == 68
    return True


def default_fee(addr_type):
    return 0.0005 if addr_type == "p2mr" else 0.00005


def setup_pool(utxos_per_node, amount, addr_type):
    nodes = active_nodes()
    for name, node in nodes.items():
        ensure_wallet(name, node, WALLET_NAME)
    ensure_wallet("node1", nodes["node1"], "miner")

    total_needed = round(len(nodes) * utxos_per_node * amount, 8)
    bal = float(cli_node("node1", nodes["node1"], "miner", "getbalance"))
    print(f"node1 miner spendable balance: {bal:.8f} BTQ (need ~{total_needed:.8f} BTQ)")
    if bal < total_needed + 0.5:
        miner_addr = cli_node("node1", nodes["node1"], "miner", "getnewaddress", "", "bech32")
        while float(cli_node("node1", nodes["node1"], "miner", "getbalance")) < total_needed + 0.5:
            cli_node("node1", nodes["node1"], "miner", "generatetoaddress", "10", miner_addr)
        new_bal = float(cli_node("node1", nodes["node1"], "miner", "getbalance"))
        print(f"Mined maturation blocks; new spendable balance: {new_bal:.8f} BTQ")

    all_targets = []
    for name, node in nodes.items():
        existing = json.loads(cli_node(name, node, WALLET_NAME, "listunspent", "1", "9999999"))
        matching = [u for u in existing if matches_addr_type(u, addr_type) and float(u["amount"]) >= amount * 0.5]
        need = max(0, utxos_per_node - len(matching))
        print(f"{name}: {len(matching)} existing {addr_type} UTXOs, creating {need}")
        for _ in range(need):
            all_targets.append((new_address(name, node, addr_type), amount))

    chunk_size = 100
    for i in range(0, len(all_targets), chunk_size):
        chunk = dict(all_targets[i:i + chunk_size])
        txid = cli_node("node1", nodes["node1"], "miner", "sendmany", "", json.dumps(chunk), timeout=60)
        print(f"Funded chunk {i // chunk_size + 1} ({len(chunk)} outputs): txid={txid}")

    if all_targets:
        miner_addr = cli_node("node1", nodes["node1"], "miner", "getnewaddress", "", "bech32")
        blk = json.loads(cli_node("node1", nodes["node1"], "miner", "generatetoaddress", "1", miner_addr))[0]
        print(f"Confirmed fan-out in block {blk}")
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if all(cli_node(n, nd, None, "getbestblockhash") == blk for n, nd in nodes.items()):
                break
            time.sleep(0.2)

    print_status(addr_type)


def print_status(addr_type=None):
    nodes = active_nodes()
    for name, node in nodes.items():
        ensure_wallet(name, node, WALLET_NAME)
        utxos = json.loads(cli_node(name, node, WALLET_NAME, "listunspent", "1", "9999999"))
        bech32_n = sum(1 for u in utxos if matches_addr_type(u, "bech32"))
        p2mr_n = sum(1 for u in utxos if matches_addr_type(u, "p2mr"))
        total_bal = sum(float(u["amount"]) for u in utxos)
        print(
            f"{name}: total_utxos={len(utxos)} (bech32={bech32_n}, p2mr={p2mr_n}) "
            f"confirmed_balance={total_bal:.8f} BTQ"
        )


class TxGenerator:
    """Broadcasts deterministic 1-in/1-out transactions across all active nodes."""

    def __init__(self, nodes, tx_rate, addr_type="bech32", seed=7, fee=None):
        self.nodes = nodes
        self.tx_rate = tx_rate
        self.addr_type = addr_type
        self.rng = random.Random(seed)
        self.fee = fee if fee is not None else default_fee(addr_type)
        self.stop_event = threading.Event()
        self.thread = None
        self.workers = {}
        self.utxo_pools = {}
        self.dest_addrs = {}
        self.sent = 0
        self.errors = 0
        self.error_samples = []

    def start(self):
        for name, node in self.nodes.items():
            ensure_wallet(name, node, WALLET_NAME)
            utxos = json.loads(cli_node(name, node, WALLET_NAME, "listunspent", "1", "9999999"))
            eligible = [
                u for u in utxos
                if matches_addr_type(u, self.addr_type) and float(u["amount"]) > self.fee * 2
            ]
            self.rng.shuffle(eligible)
            self.utxo_pools[name] = queue.Queue()
            for u in eligible:
                self.utxo_pools[name].put(u)
            self.dest_addrs[name] = new_address(name, node, self.addr_type)

            cmd = [sys.executable, "-u", "-c", REMOTE_WORKER_SCRIPT]
            if name != "node1":
                cmd = [
                    "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
                    node["ssh_host"],
                    f"python3 -u -c {shlex.quote(REMOTE_WORKER_SCRIPT)}",
                ]
            self.workers[name] = subprocess.Popen(
                cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
            )

        counts = {n: q.qsize() for n, q in self.utxo_pools.items()}
        print(f"TxGenerator ready ({self.addr_type}, {self.tx_rate} tx/s): UTXOs={counts}", flush=True)
        if sum(counts.values()) == 0:
            raise RuntimeError(f"No confirmed {self.addr_type} UTXOs in {WALLET_NAME}; run tx_workload.py setup")

        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        node_names = list(self.nodes.keys())
        while not self.stop_event.is_set():
            available = [n for n in node_names if not self.utxo_pools[n].empty()]
            if not available:
                break
            sender = self.rng.choice(available)
            utxo = self.utxo_pools[sender].get()
            peers = [n for n in node_names if n != sender]
            receiver = self.rng.choice(peers) if peers else sender
            out_amt = round(float(utxo["amount"]) - self.fee, 8)
            req = {
                "txid": utxo["txid"],
                "vout": utxo["vout"],
                "dest": self.dest_addrs[receiver],
                "amount": out_amt,
            }
            proc = self.workers[sender]
            try:
                proc.stdin.write(json.dumps(req) + "\n")
                proc.stdin.flush()
                reply = proc.stdout.readline().strip()
                if reply.startswith("OK "):
                    self.sent += 1
                else:
                    self.errors += 1
                    if len(self.error_samples) < 5:
                        self.error_samples.append(f"{sender}: {reply}")
            except OSError as exc:
                self.errors += 1
                if len(self.error_samples) < 5:
                    self.error_samples.append(f"{sender}: {exc}")

            wait_s = self.rng.expovariate(self.tx_rate)
            if self.stop_event.wait(wait_s):
                break

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=10)
        for proc in self.workers.values():
            try:
                if proc.stdin:
                    proc.stdin.close()
                proc.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                proc.kill()
                proc.wait()
        return {"sent": self.sent, "errors": self.errors, "error_samples": self.error_samples}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_setup = sub.add_parser("setup", help="Create txbench wallets and fan out confirmed UTXOs")
    p_setup.add_argument("--utxos-per-node", type=int, default=100)
    p_setup.add_argument("--amount", type=float, default=0.02)
    p_setup.add_argument("--addr-type", choices=["bech32", "p2mr"], default="bech32")

    sub.add_parser("status", help="Show confirmed txbench UTXOs across active nodes")

    args = parser.parse_args()
    if args.cmd == "setup":
        setup_pool(args.utxos_per_node, args.amount, args.addr_type)
    elif args.cmd == "status":
        print_status()


if __name__ == "__main__":
    main()
