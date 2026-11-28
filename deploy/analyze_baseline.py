#!/usr/bin/env python3
"""Statistical propagation analyzer for metrics.sqlite."""

import argparse
import math
import sqlite3
import sys

DB_PATH = "metrics.sqlite"

TENANCY = {
    "node1": "hussain",
    "node2": "hussain",
    "node3": "abyaan",
    "node4": "abyaan",
}


def percentile(data, pct):
    if not data:
        return 0.0
    k = (len(data) - 1) * pct
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return data[int(k)]
    return data[f] * (c - k) + data[c] * (k - f)


def table_exists(cur, name):
    return cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def get_run_origin(cur, run_id, override=None):
    if override:
        return override
    if not table_exists(cur, "runs"):
        return None
    row = cur.execute("SELECT origin_node FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    return row[0] if row and row[0] else None


def has_block_origins(cur, run_id):
    if not table_exists(cur, "block_origins"):
        return False
    row = cur.execute("SELECT 1 FROM block_origins WHERE run_id = ? LIMIT 1", (run_id,)).fetchone()
    return row is not None


def fetch_deltas(cur, run_id, origin=None):
    if origin == "per-block":
        query = """
        WITH anchor_times AS (
            SELECT b.block_id, b.t_ns AS anchor_t, o.origin_node
            FROM block_events b
            JOIN block_origins o ON b.block_id = o.block_id AND b.run_id = o.run_id AND b.node_id = o.origin_node
            WHERE b.run_id = ?
        )
        SELECT
            b.block_id,
            b.node_id,
            (b.t_ns - a.anchor_t) / 1e6 AS delta_ms,
            a.origin_node
        FROM block_events b
        JOIN anchor_times a ON b.block_id = a.block_id
        WHERE b.run_id = ?
        ORDER BY delta_ms ASC;
        """
        return cur.execute(query, (run_id, run_id)).fetchall()
    if origin:
        query = """
        WITH anchor_times AS (
            SELECT block_id, t_ns AS anchor_t
            FROM block_events
            WHERE run_id = ? AND node_id = ?
        )
        SELECT
            b.block_id,
            b.node_id,
            (b.t_ns - a.anchor_t) / 1e6 AS delta_ms,
            ? AS origin_node
        FROM block_events b
        JOIN anchor_times a ON b.block_id = a.block_id
        WHERE b.run_id = ?
        ORDER BY delta_ms ASC;
        """
        return cur.execute(query, (run_id, origin, origin, run_id)).fetchall()
    query = """
    WITH min_times AS (
        SELECT block_id, MIN(t_ns) AS min_t
        FROM block_events
        WHERE run_id = ?
        GROUP BY block_id
    )
    SELECT
        b.block_id,
        b.node_id,
        (b.t_ns - m.min_t) / 1e6 AS delta_ms,
        NULL AS origin_node
    FROM block_events b
    JOIN min_times m ON b.block_id = m.block_id
    WHERE b.run_id = ?
    ORDER BY delta_ms ASC;
    """
    return cur.execute(query, (run_id, run_id)).fetchall()


def fetch_tx_summary(cur, run_id):
    if not table_exists(cur, "tx_events"):
        return None
    counts = cur.execute(
        "SELECT COUNT(DISTINCT tx_id), COUNT(*), COALESCE(SUM(gap), 0) FROM tx_events WHERE run_id = ?",
        (run_id,),
    ).fetchone()
    if not counts or counts[1] == 0:
        return None
    deltas = cur.execute(
        """
        WITH min_times AS (
            SELECT tx_id, MIN(t_ns) AS min_t
            FROM tx_events
            WHERE run_id = ?
            GROUP BY tx_id
        )
        SELECT (t.t_ns - m.min_t) / 1e6 AS delta_ms
        FROM tx_events t
        JOIN min_times m ON t.tx_id = m.tx_id
        WHERE t.run_id = ?
        ORDER BY delta_ms ASC;
        """,
        (run_id, run_id),
    ).fetchall()
    non_origin = [d[0] for d in deltas if d[0] > 0.05]
    return {
        "unique_txs": counts[0],
        "total_events": counts[1],
        "gaps": counts[2],
        "deltas": non_origin,
    }


def fetch_block_stats_summary(cur, run_id):
    if not table_exists(cur, "block_stats"):
        return None
    row = cur.execute(
        """
        SELECT COUNT(*), AVG(tx_count), AVG(size), AVG(strippedsize), AVG(weight), MAX(weight)
        FROM block_stats
        WHERE run_id = ?
        """,
        (run_id,),
    ).fetchone()
    if not row or row[0] == 0:
        return None
    return {
        "blocks": row[0],
        "avg_tx": row[1],
        "avg_size": row[2],
        "avg_stripped": row[3],
        "avg_weight": row[4],
        "max_weight": row[5],
    }


def print_distribution(title, values):
    if not values:
        return
    vals = sorted(values)
    print(f"\n--- {title} ---")
    print(f"  Samples (N) : {len(vals)}")
    print(f"  Mean Delay  : {sum(vals) / len(vals):.3f} ms")
    print(f"  Min Delay   : {min(vals):.3f} ms")
    print(f"  Median (p50): {percentile(vals, 0.50):.3f} ms")
    print(f"  p90 Delay   : {percentile(vals, 0.90):.3f} ms")
    print(f"  p95 Delay   : {percentile(vals, 0.95):.3f} ms")
    print(f"  p99 Delay   : {percentile(vals, 0.99):.3f} ms")
    print(f"  Max Delay   : {max(vals):.3f} ms")


def analyze(run_id="E0_baseline", origin_override=None):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    stored_origin = get_run_origin(cur, run_id, override=origin_override)
    if not origin_override and (stored_origin == "all" or (stored_origin is None and has_block_origins(cur, run_id))):
        anchor_mode = "per-block"
    else:
        anchor_mode = stored_origin

    rows = fetch_deltas(cur, run_id, origin=anchor_mode)
    tx_summary = fetch_tx_summary(cur, run_id)
    stats_summary = fetch_block_stats_summary(cur, run_id)
    conn.close()

    if not rows:
        print(f"No records found for run_id '{run_id}'.")
        return

    by_node = {}
    lan_deltas = []
    wan_deltas = []
    non_origin_deltas = []
    miner_counts = {}

    for _, node, delta, block_origin in rows:
        by_node.setdefault(node, []).append(delta)
        if block_origin:
            if node == block_origin:
                miner_counts[node] = miner_counts.get(node, 0) + 1
            else:
                non_origin_deltas.append(delta)
                if node in TENANCY and block_origin in TENANCY:
                    if TENANCY[node] == TENANCY[block_origin]:
                        lan_deltas.append(delta)
                    else:
                        wan_deltas.append(delta)
        elif delta > 0.05:
            non_origin_deltas.append(delta)

    anchor_desc = f"origin={anchor_mode}" if anchor_mode else "anchor=MIN(t_ns)"
    print("\n=======================================================")
    print(f" BASELINE PROPAGATION REPORT: {run_id} ({anchor_desc})")
    print(f" Total block events analyzed: {len(rows)}")
    print("=======================================================\n")

    if stats_summary:
        print("--- Block Payload Summary ---")
        print(
            f"  Blocks: {stats_summary['blocks']} | Avg Tx: {stats_summary['avg_tx']:.2f} | "
            f"Avg Size: {stats_summary['avg_size']:.1f} B | Avg Stripped: {stats_summary['avg_stripped']:.1f} B | "
            f"Avg Weight: {stats_summary['avg_weight']:.1f} WU (Max: {stats_summary['max_weight']} WU)\n"
        )

    if len(miner_counts) > 1:
        print(f"--- Mined Blocks by Origin ---\n  {dict(sorted(miner_counts.items()))}\n")

    print("--- Per-Node Arrival Delays (All Observations) ---")
    for node, vals in sorted(by_node.items()):
        vals_sorted = sorted(vals)
        mean_v = sum(vals_sorted) / len(vals_sorted)
        p50_v = percentile(vals_sorted, 0.50)
        p95_v = percentile(vals_sorted, 0.95)
        min_v = min(vals_sorted)
        max_v = max(vals_sorted)
        print(
            f"  {node:5s} | Mean: {mean_v:6.2f} ms | p50: {p50_v:6.2f} ms | "
            f"p95: {p95_v:6.2f} ms | Min: {min_v:6.2f} ms | Max: {max_v:6.2f} ms (n={len(vals)})"
        )

    print_distribution("Intra-Tenancy LAN Transit (Non-Origin)", lan_deltas)
    print_distribution("Cross-Tenancy WAN Transit (Non-Origin)", wan_deltas)
    print_distribution("Network Wide Transit Latency (Excluding Origin)", non_origin_deltas)

    if tx_summary:
        print(
            f"\n--- Mempool Tx Propagation (hashtx, anchor=MIN(t_ns)) ---"
            f"\n  Unique Txs  : {tx_summary['unique_txs']} | Events: {tx_summary['total_events']} | Gaps: {tx_summary['gaps']}"
        )
        if tx_summary["deltas"]:
            vals = tx_summary["deltas"]
            print(f"  Samples (N) : {len(vals)}")
            print(f"  Mean Delay  : {sum(vals) / len(vals):.3f} ms")
            print(f"  Median (p50): {percentile(vals, 0.50):.3f} ms")
            print(f"  p95 Delay   : {percentile(vals, 0.95):.3f} ms")
            print(f"  p99 Delay   : {percentile(vals, 0.99):.3f} ms")
            print(f"  Max Delay   : {max(vals):.3f} ms")

    print("\n=======================================================\n")


def analyze_pair(run_a, run_b):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    origin_a = get_run_origin(cur, run_a)
    origin_b = get_run_origin(cur, run_b)
    if not origin_a or not origin_b or origin_a == origin_b or "all" in (origin_a, origin_b):
        conn.close()
        print(
            f"Paired analysis requires two single-origin runs with distinct stored origins "
            f"(got {run_a}: {origin_a}, {run_b}: {origin_b}).",
            file=sys.stderr,
        )
        sys.exit(1)

    rows_a = fetch_deltas(cur, run_a, origin=origin_a)
    rows_b = fetch_deltas(cur, run_b, origin=origin_b)
    conn.close()

    fwd = sorted(delta for _, node, delta, _ in rows_a if node == origin_b)
    rev = sorted(delta for _, node, delta, _ in rows_b if node == origin_a)
    if not fwd or not rev:
        print("Missing counterpart observations between paired runs.", file=sys.stderr)
        sys.exit(1)

    fwd_p50 = percentile(fwd, 0.50)
    rev_p50 = percentile(rev, 0.50)
    fwd_mean = sum(fwd) / len(fwd)
    rev_mean = sum(rev) / len(rev)

    print("\n=======================================================")
    print(f" BI-DIRECTIONAL SKEW-CANCELLED REPORT: {origin_a} <-> {origin_b}")
    print(f" Forward: {run_a} (n={len(fwd)}) | Reverse: {run_b} (n={len(rev)})")
    print("=======================================================")
    print(f"  {origin_a} -> {origin_b} : p50 = {fwd_p50:7.3f} ms | Mean = {fwd_mean:7.3f} ms")
    print(f"  {origin_b} -> {origin_a} : p50 = {rev_p50:7.3f} ms | Mean = {rev_mean:7.3f} ms")
    print(f"  True One-Way (p50) : {(fwd_p50 + rev_p50) / 2:7.3f} ms")
    print(f"  True One-Way (Mean): {(fwd_mean + rev_mean) / 2:7.3f} ms")
    print(f"  Est. Skew ({origin_b} - {origin_a}, p50): {(fwd_p50 - rev_p50) / 2:+7.3f} ms")
    print("=======================================================\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id", nargs="?", default="E0_baseline", help="Run ID to analyze")
    parser.add_argument("--origin", help="Override mining origin node (e.g. node1)")
    parser.add_argument(
        "--pair",
        nargs=2,
        metavar=("FORWARD_RUN", "REVERSE_RUN"),
        help="Compute skew-cancelled one-way delay from a forward/reverse pair",
    )
    args = parser.parse_args()

    if args.pair:
        analyze_pair(args.pair[0], args.pair[1])
    else:
        analyze(args.run_id, origin_override=args.origin)


if __name__ == "__main__":
    main()
