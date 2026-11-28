#!/usr/bin/env python3
"""UTXO fan-out setup and multi-node Poisson transaction generator."""

import argparse
from collections import Counter
import json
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
WALLET_NAME = "txbench"

CLASSICAL_TYPES = ("bech32", "bech32m", "p2sh-segwit", "legacy")
ALL_ADDR_TYPES = ("mixed", "bech32", "bech32m", "p2sh-segwit", "legacy", "p2mr")

SHAPE_IO = {
    "1in_2out": (1, 2),
    "1in_1out": (1, 1),
    "2in_2out": (2, 2),
    "2in_1out": (2, 1),
    "consolidation": (3, 1),
    "batch_payout": (1, 3),
    "multi_in_out": (3, 3),
}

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
             json.dumps(req["inputs"]), json.dumps(req["outputs"])],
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


def load_profile():
    if not PROFILE_PATH.exists():
        raise RuntimeError(f"Missing {PROFILE_PATH}; run deploy/sample_mainnet.py first")
    return yaml.safe_load(PROFILE_PATH.read_text())


def run_node(name, node, cmd, timeout=30):
    argv = ["bash", "-lc", cmd] if name == "node1" else [
        "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", node["ssh_host"], cmd
    ]
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    if proc.returncode:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}")
    return proc.stdout.strip()


def cli_node(name, node, wallet, *args, timeout=30):
    parts = [CLI_PATH, "-regtest"]
    if wallet:
        parts.append(f"-rpcwallet={wallet}")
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


def fee_for_tx(addr_type, n_in, n_out):
    per_in = 0.0005 if addr_type == "p2mr" else 0.00004
    return round(per_in * n_in + 0.00002 * n_out, 8)


def allocate_counts(total, weights):
    raw = {k: total * w for k, w in weights.items()}
    counts = {k: int(v) for k, v in raw.items()}
    remainder = total - sum(counts.values())
    for k in sorted(weights, key=lambda x: raw[x] - counts[x], reverse=True)[:remainder]:
        counts[k] += 1
    return counts


def setup_pool(utxos_per_node, amount, addr_type):
    nodes = active_nodes()
    for name, node in nodes.items():
        ensure_wallet(name, node, WALLET_NAME)
    ensure_wallet("node1", nodes["node1"], "miner")

    profile = load_profile() if addr_type == "mixed" else None
    per_node_targets = {}
    total_new = 0

    for name, node in nodes.items():
        existing = json.loads(cli_node(name, node, WALLET_NAME, "listunspent", "1", "9999999"))
        eligible = [u for u in existing if float(u["amount"]) >= amount * 0.5]
        by_kind = Counter(classify_utxo(u) for u in eligible)
        if addr_type == "mixed":
            desired = allocate_counts(utxos_per_node, profile["address_weights"])
        else:
            desired = {addr_type: utxos_per_node}
        needed = {k: max(0, target - by_kind[k]) for k, target in desired.items()}
        per_node_targets[name] = needed
        total_new += sum(needed.values())
        print(f"{name}: existing={dict(by_kind)} creating={needed}")

    total_needed_btq = round(total_new * amount, 8)
    bal = float(cli_node("node1", nodes["node1"], "miner", "getbalance"))
    print(f"node1 miner spendable balance: {bal:.8f} BTQ (need ~{total_needed_btq:.8f} BTQ)")
    if total_new > 0 and bal < total_needed_btq + 0.5:
        miner_addr = cli_node("node1", nodes["node1"], "miner", "getnewaddress", "", "bech32")
        while float(cli_node("node1", nodes["node1"], "miner", "getbalance")) < total_needed_btq + 0.5:
            cli_node("node1", nodes["node1"], "miner", "generatetoaddress", "10", miner_addr)
        new_bal = float(cli_node("node1", nodes["node1"], "miner", "getbalance"))
        print(f"Mined maturation blocks; new spendable balance: {new_bal:.8f} BTQ")

    all_targets = []
    for name, node in nodes.items():
        for kind, count in per_node_targets[name].items():
            for _ in range(count):
                all_targets.append((new_address(name, node, kind), amount))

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

    print_status()


def print_status():
    nodes = active_nodes()
    for name, node in nodes.items():
        ensure_wallet(name, node, WALLET_NAME)
        utxos = json.loads(cli_node(name, node, WALLET_NAME, "listunspent", "1", "9999999"))
        counts = Counter(classify_utxo(u) for u in utxos)
        total_bal = sum(float(u["amount"]) for u in utxos)
        summary = ", ".join(f"{k}={counts[k]}" for k in (*CLASSICAL_TYPES, "p2mr"))
        print(f"{name}: total_utxos={len(utxos)} ({summary}) confirmed_balance={total_bal:.8f} BTQ")


class TxGenerator:
    """Broadcasts realistic multi-shape transactions across all active nodes."""

    def __init__(self, nodes, tx_rate, addr_type="mixed", seed=7, use_profile_shapes=True):
        self.nodes = nodes
        self.tx_rate = tx_rate
        self.addr_type = addr_type
        self.rng = random.Random(seed)
        self.use_profile_shapes = use_profile_shapes
        self.profile = load_profile() if (addr_type == "mixed" or use_profile_shapes) else None
        self.stop_event = threading.Event()
        self.thread = None
        self.workers = {}
        self.utxo_pools = {}
        self.dest_pools = {}
        self.sent = 0
        self.errors = 0
        self.error_samples = []
        self.shape_counts = Counter()

    def start(self):
        out_weights = self.profile["output_address_weights"] if self.addr_type == "mixed" else {self.addr_type: 1.0}
        out_types = list(out_weights.keys())
        out_probs = list(out_weights.values())

        for name, node in self.nodes.items():
            ensure_wallet(name, node, WALLET_NAME)
            utxos = json.loads(cli_node(name, node, WALLET_NAME, "listunspent", "1", "9999999"))
            min_amt = 0.002 if self.addr_type == "p2mr" else 0.0005
            eligible = [
                u for u in utxos
                if matches_addr_type(u, self.addr_type) and float(u["amount"]) >= min_amt
            ]
            self.rng.shuffle(eligible)
            self.utxo_pools[name] = eligible

            # Pre-generate a pool of distinct destination addresses per node.
            self.dest_pools[name] = [
                new_address(name, node, self.rng.choices(out_types, weights=out_probs, k=1)[0])
                for _ in range(16)
            ]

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

        counts = {n: len(q) for n, q in self.utxo_pools.items()}
        print(f"TxGenerator ready ({self.addr_type}, {self.tx_rate} tx/s): UTXOs={counts}", flush=True)
        if sum(counts.values()) == 0:
            raise RuntimeError(f"No confirmed {self.addr_type} UTXOs in {WALLET_NAME}; run tx_workload.py setup")

        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _pick_shape(self, avail_count):
        if not self.use_profile_shapes:
            return "1in_1out", 1, 1
        shapes = list(self.profile["tx_shape_weights"].keys())
        probs = list(self.profile["tx_shape_weights"].values())
        shape = self.rng.choices(shapes, weights=probs, k=1)[0]
        n_in, n_out = SHAPE_IO.get(shape, (1, 2))
        n_in = min(n_in, avail_count)
        return shape, n_in, n_out

    def _build_outputs(self, sender, n_out, spendable):
        node_names = list(self.nodes.keys())
        peers = [n for n in node_names if n != sender] or [sender]
        chosen_addrs = []
        primary_peer = self.rng.choice(peers)
        chosen_addrs.append(self.rng.choice(self.dest_pools[primary_peer]))
        if n_out >= 2:
            # 2nd output acts as change back to sender (matching 1in_2out / 2in_2out).
            for addr in self.rng.sample(self.dest_pools[sender], len(self.dest_pools[sender])):
                if addr not in chosen_addrs:
                    chosen_addrs.append(addr)
                    break
        while len(chosen_addrs) < n_out:
            peer = self.rng.choice(node_names)
            addr = self.rng.choice(self.dest_pools[peer])
            if addr not in chosen_addrs:
                chosen_addrs.append(addr)

        if n_out == 1:
            return {chosen_addrs[0]: spendable}

        # Split spendable across payment + change/batch outputs above dust.
        weights = [self.rng.uniform(0.2, 0.8) for _ in range(n_out)]
        total_w = sum(weights)
        total_sats = int(round(spendable * 100_000_000))
        amounts_sats = [max(1000, int(total_sats * w / total_w)) for w in weights[:-1]]
        last_sats = total_sats - sum(amounts_sats)
        if last_sats < 1000:
            amounts_sats = [total_sats // n_out] * (n_out - 1)
            last_sats = total_sats - sum(amounts_sats)
        amounts_sats.append(last_sats)
        return {addr: round(sats / 100_000_000, 8) for addr, sats in zip(chosen_addrs, amounts_sats)}

    def _run(self):
        node_names = list(self.nodes.keys())
        while not self.stop_event.is_set():
            available = [n for n in node_names if len(self.utxo_pools[n]) > 0]
            if not available:
                break
            sender = self.rng.choice(available)
            pool = self.utxo_pools[sender]
            shape, n_in, n_out = self._pick_shape(len(pool))
            inputs = [pool.pop() for _ in range(n_in)]
            total_in = sum(float(u["amount"]) for u in inputs)
            fee = fee_for_tx(self.addr_type, n_in, n_out)
            spendable = round(total_in - fee, 8)
            if spendable <= 0.0001 * n_out:
                continue

            req = {
                "inputs": [{"txid": u["txid"], "vout": u["vout"]} for u in inputs],
                "outputs": self._build_outputs(sender, n_out, spendable),
            }
            proc = self.workers[sender]
            try:
                proc.stdin.write(json.dumps(req) + "\n")
                proc.stdin.flush()
                reply = proc.stdout.readline().strip()
                if reply.startswith("OK "):
                    self.sent += 1
                    self.shape_counts[shape] += 1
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
        return {
            "sent": self.sent,
            "errors": self.errors,
            "shapes": dict(self.shape_counts),
            "error_samples": self.error_samples,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_setup = sub.add_parser("setup", help="Create txbench wallets and fan out confirmed UTXOs")
    p_setup.add_argument("--utxos-per-node", type=int, default=150)
    p_setup.add_argument("--amount", type=float, default=0.02)
    p_setup.add_argument("--addr-type", choices=ALL_ADDR_TYPES, default="mixed")

    sub.add_parser("status", help="Show confirmed txbench UTXOs across active nodes")

    args = parser.parse_args()
    if args.cmd == "setup":
        setup_pool(args.utxos_per_node, args.amount, args.addr_type)
    elif args.cmd == "status":
        print_status()


if __name__ == "__main__":
    main()
