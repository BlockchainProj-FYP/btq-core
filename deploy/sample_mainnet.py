#!/usr/bin/env python3
"""Sample Bitcoin mainnet blocks via mempool.space to derive deploy/workload_profile.yaml."""

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import time
import urllib.error
import urllib.request

import yaml

OUT_PATH = Path(__file__).with_name("workload_profile.yaml")
BASE_URL = "https://mempool.space/api"

SCRIPT_MAP = {
    "v0_p2wpkh": "bech32",
    "v1_p2tr": "bech32m",
    "p2sh": "p2sh-segwit",
    "p2pkh": "legacy",
}


def fetch_json(url, retries=3):
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "btq-testbed-sampler/1.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt == retries - 1:
                raise RuntimeError(f"Failed fetching {url}: {exc}") from exc
            time.sleep(1.0 + attempt)


def percentile(sorted_vals, pct):
    if not sorted_vals:
        return 0
    k = (len(sorted_vals) - 1) * pct
    f, c = math.floor(k), math.ceil(k)
    if f == c:
        return sorted_vals[int(k)]
    return sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f)


def classify_shape(n_in, n_out):
    if n_in == 1 and n_out == 2:
        return "1in_2out"
    if n_in == 1 and n_out == 1:
        return "1in_1out"
    if n_in == 2 and n_out == 2:
        return "2in_2out"
    if n_in == 2 and n_out == 1:
        return "2in_1out"
    if n_in >= 3 and n_out <= 2:
        return "consolidation"
    if n_in <= 2 and n_out >= 3:
        return "batch_payout"
    return "multi_in_out"


def classify_value_tier(sats):
    if sats < 100_000:  # < 0.001 BTC
        return "micro_lt_0.001"
    if sats < 1_000_000:  # 0.001 - 0.01 BTC
        return "small_0.001_0.01"
    if sats < 10_000_000:  # 0.01 - 0.1 BTC
        return "medium_0.01_0.1"
    if sats < 100_000_000:  # 0.1 - 1.0 BTC
        return "large_0.1_1.0"
    return "whale_ge_1.0"


def normalize(counts):
    total = sum(counts.values())
    if total == 0:
        return {}
    return {k: round(v / total, 4) for k, v in sorted(counts.items(), key=lambda x: -x[1])}


def sample_mainnet(num_blocks, pages_per_block):
    blocks = []
    next_height = None
    while len(blocks) < num_blocks:
        url = f"{BASE_URL}/blocks" if next_height is None else f"{BASE_URL}/blocks/{next_height}"
        batch = fetch_json(url)
        if not batch:
            break
        blocks.extend(batch)
        next_height = batch[-1]["height"] - 1
    blocks = blocks[:num_blocks]

    raw_in_types = Counter()
    raw_out_types = Counter()
    mapped_in_types = Counter()
    mapped_out_types = Counter()
    shape_counts = Counter()
    value_tiers = Counter()
    output_sats = []
    batch_n_outs = []
    consolidation_n_ins = []
    role_tx_counts = Counter()
    sampled_txs = 0

    for blk in blocks:
        tx_count = blk["tx_count"]
        if tx_count <= 1:
            continue
        max_start = max(0, ((tx_count - 1) // 25) * 25)
        if pages_per_block == 1 or max_start == 0:
            offsets = [0]
        else:
            offsets = sorted({
                int(round(i * max_start / (pages_per_block - 1) / 25.0)) * 25
                for i in range(pages_per_block)
            })

        for off in offsets:
            txs = fetch_json(f"{BASE_URL}/block/{blk['id']}/txs/{off}")
            for tx in txs:
                vins = tx.get("vin", [])
                vouts = tx.get("vout", [])
                if not vins or vins[0].get("is_coinbase"):
                    continue
                sampled_txs += 1
                shape = classify_shape(len(vins), len(vouts))
                shape_counts[shape] += 1
                if shape == "batch_payout":
                    batch_n_outs.append(len(vouts))
                elif shape == "consolidation":
                    consolidation_n_ins.append(len(vins))

                in_stypes = []
                for vin in vins:
                    prev = vin.get("prevout") or {}
                    stype = prev.get("scriptpubkey_type", "unknown")
                    in_stypes.append(stype)
                    raw_in_types[stype] += 1
                    if stype in SCRIPT_MAP:
                        mapped_in_types[SCRIPT_MAP[stype]] += 1

                if shape in ("batch_payout", "consolidation", "multi_in_out"):
                    role_tx_counts["exchange_hot"] += 1
                elif any(s in ("p2pkh", "p2sh") for s in in_stypes):
                    role_tx_counts["legacy_svc"] += 1
                else:
                    role_tx_counts["retail_modern"] += 1

                for vout in vouts:
                    stype = vout.get("scriptpubkey_type", "unknown")
                    raw_out_types[stype] += 1
                    if stype in SCRIPT_MAP:
                        mapped_out_types[SCRIPT_MAP[stype]] += 1
                    val = vout.get("value", 0)
                    if stype != "op_return" and val > 0:
                        output_sats.append(val)
                        value_tiers[classify_value_tier(val)] += 1
            time.sleep(0.15)

    output_sats.sort()
    batch_n_outs.sort()
    consolidation_n_ins.sort()
    heights = [b["height"] for b in blocks]

    return {
        "source": {
            "provider": "mempool.space API",
            "block_height_min": min(heights),
            "block_height_max": max(heights),
            "blocks_sampled": len(blocks),
            "pages_per_block": pages_per_block,
            "transactions_sampled": sampled_txs,
            "spendable_outputs_sampled": len(output_sats),
        },
        "raw_counts": {
            "input_scripts": dict(raw_in_types),
            "output_scripts": dict(raw_out_types),
            "tx_shapes": dict(shape_counts),
            "value_tiers": dict(value_tiers),
            "wallet_roles": dict(role_tx_counts),
        },
        "address_weights": normalize(mapped_in_types),
        "output_address_weights": normalize(mapped_out_types),
        "tx_shape_weights": normalize(shape_counts),
        "wallet_role_weights": normalize(role_tx_counts),
        "value_tier_weights": normalize(value_tiers),
        "output_value_btc_quantiles": {
            "p10": round(percentile(output_sats, 0.10) / 1e8, 8),
            "p25": round(percentile(output_sats, 0.25) / 1e8, 8),
            "p50": round(percentile(output_sats, 0.50) / 1e8, 8),
            "p75": round(percentile(output_sats, 0.75) / 1e8, 8),
            "p90": round(percentile(output_sats, 0.90) / 1e8, 8),
            "p99": round(percentile(output_sats, 0.99) / 1e8, 8),
        },
        "batch_and_consolidation": {
            "batch_payout_n_out": {
                "p50": round(percentile(batch_n_outs, 0.50), 1),
                "p90": round(percentile(batch_n_outs, 0.90), 1),
                "max": max(batch_n_outs, default=0),
            },
            "consolidation_n_in": {
                "p50": round(percentile(consolidation_n_ins, 0.50), 1),
                "p90": round(percentile(consolidation_n_ins, 0.90), 1),
                "max": max(consolidation_n_ins, default=0),
            },
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blocks", type=int, default=15, help="Number of recent mainnet blocks to sample")
    parser.add_argument("--pages-per-block", type=int, default=4, help="25-tx pages sampled per block")
    parser.add_argument("--output", type=Path, default=OUT_PATH, help="Output YAML path")
    args = parser.parse_args()

    profile = sample_mainnet(args.blocks, args.pages_per_block)
    args.output.write_text(yaml.safe_dump(profile, sort_keys=False))
    print(f"Wrote {args.output}")
    print(yaml.safe_dump(profile, sort_keys=False))


if __name__ == "__main__":
    main()
