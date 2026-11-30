#!/usr/bin/env python3
"""Statistical propagation analyzer for metrics.sqlite."""

import argparse
import json
import math
import os
import sqlite3
import sys

DB_PATH = "metrics.sqlite"
INVENTORY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "addressing.yaml")


def load_tenancy():
    base = {
        "node1": "hussain",
        "node2": "hussain",
        "node3": "abyaan",
        "node4": "abyaan",
        "node5": "drp",
        "node6": "drp",
    }
    try:
        import yaml
        with open(INVENTORY_PATH) as f:
            inv = yaml.safe_load(f) or {}
        for n, v in (inv.get("nodes") or {}).items():
            if v.get("owner"):
                base[n] = str(v["owner"]).lower()
    except Exception:
        pass
    return base


TENANCY = load_tenancy()


def percentile(data, pct):
    if not data:
        return 0.0
    k = (len(data) - 1) * pct
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return data[int(k)]
    return data[f] * (c - k) + data[c] * (k - f)


def summarize(values):
    if not values:
        return None
    vals = sorted(values)
    return {
        "n": len(vals),
        "mean_ms": round(sum(vals) / len(vals), 3),
        "min_ms": round(min(vals), 3),
        "p50_ms": round(percentile(vals, 0.50), 3),
        "p90_ms": round(percentile(vals, 0.90), 3),
        "p95_ms": round(percentile(vals, 0.95), 3),
        "p99_ms": round(percentile(vals, 0.99), 3),
        "max_ms": round(max(vals), 3),
    }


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


def fetch_first_seen_deltas(cur, run_id):
    if has_block_origins(cur, run_id):
        raw = cur.execute(
            """
            SELECT b.block_id, b.node_id, b.t_ns, o.origin_node
            FROM block_events b
            LEFT JOIN block_origins o ON b.block_id = o.block_id AND b.run_id = o.run_id
            WHERE b.run_id = ?
            ORDER BY b.block_id ASC, b.t_ns ASC, b.node_id ASC
            """,
            (run_id,),
        ).fetchall()
    else:
        raw = [
            (bid, nid, t_ns, None)
            for bid, nid, t_ns in cur.execute(
                "SELECT block_id, node_id, t_ns FROM block_events WHERE run_id = ? ORDER BY block_id ASC, t_ns ASC, node_id ASC",
                (run_id,),
            ).fetchall()
        ]
    by_block = {}
    for bid, nid, t_ns, orig in raw:
        by_block.setdefault(bid, []).append((nid, t_ns, orig))
    out = []
    for bid, obs in by_block.items():
        first_node, min_t, _ = obs[0]
        for nid, t_ns, orig in obs:
            out.append((bid, nid, (t_ns - min_t) / 1e6, orig, first_node))
    out.sort(key=lambda r: r[2])
    return out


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
        "summary": summarize(non_origin),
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
        "avg_tx": round(row[1], 2),
        "avg_size": round(row[2], 1),
        "avg_stripped": round(row[3], 1),
        "avg_weight": round(row[4], 1),
        "max_weight": row[5],
    }


def classify_series(run_id):
    low = run_id.lower()
    if "e2" in low or "p2mr" in low:
        return "E2"
    if "e1" in low:
        return "E1"
    if "e0" in low:
        return "E0"
    return "other"


def fetch_block_stats_map(cur, run_id):
    if not table_exists(cur, "block_stats"):
        return {}
    rows = cur.execute(
        """
        SELECT block_id, height, tx_count, size, strippedsize, weight
        FROM block_stats
        WHERE run_id = ?
        """,
        (run_id,),
    ).fetchall()
    return {
        b_id: {
            "height": height,
            "tx_count": tx_count,
            "size": size,
            "strippedsize": strippedsize,
            "weight": weight,
        }
        for b_id, height, tx_count, size, strippedsize, weight in rows
    }


def collect_delta_breakdown(cur, run_id, origin_override=None, anchor="auto"):
    stored_origin = get_run_origin(cur, run_id, override=origin_override)
    use_first_seen = False
    if origin_override:
        anchor_mode = origin_override
    elif anchor == "origin":
        if stored_origin == "all" or (stored_origin is None and has_block_origins(cur, run_id)):
            anchor_mode = "per-block"
        else:
            anchor_mode = stored_origin
    elif anchor == "first-seen" or stored_origin in (None, "all"):
        use_first_seen = True
        anchor_mode = "MIN(t_ns)"
    else:
        anchor_mode = stored_origin

    by_node = {}
    lan_deltas = []
    wan_deltas = []
    non_origin_deltas = []
    miner_counts = {}
    per_block = {}

    if use_first_seen:
        rows = fetch_first_seen_deltas(cur, run_id)
        for block_id, node, delta, block_origin, first_node in rows:
            by_node.setdefault(node, []).append(delta)
            blk = per_block.setdefault(block_id, {"block_id": block_id, "origin": block_origin or first_node, "first_seen": first_node, "arrivals": {}})
            blk["arrivals"][node] = round(delta, 3)
            if block_origin and node == block_origin:
                miner_counts[node] = miner_counts.get(node, 0) + 1
            if node != first_node:
                non_origin_deltas.append(delta)
                if node in TENANCY and first_node in TENANCY:
                    if TENANCY[node] == TENANCY[first_node]:
                        lan_deltas.append(delta)
                    else:
                        wan_deltas.append(delta)
        rows = [(bid, n, d, orig) for bid, n, d, orig, _ in rows]
    else:
        rows = fetch_deltas(cur, run_id, origin=anchor_mode)
        for block_id, node, delta, block_origin in rows:
            by_node.setdefault(node, []).append(delta)
            blk = per_block.setdefault(block_id, {"block_id": block_id, "origin": block_origin, "arrivals": {}})
            blk["arrivals"][node] = round(delta, 3)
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

    return {
        "anchor": anchor_mode or "MIN(t_ns)",
        "rows": rows,
        "by_node": by_node,
        "lan_deltas": lan_deltas,
        "wan_deltas": wan_deltas,
        "non_origin_deltas": non_origin_deltas,
        "miner_counts": miner_counts,
        "per_block": per_block,
    }


def fetch_fork_summary(cur, run_id):
    if not table_exists(cur, "fork_blocks"):
        return None
    rows = cur.execute(
        """
        SELECT block_id, height, branchlen, status, origin_node, seen_on_nodes
        FROM fork_blocks
        WHERE run_id = ?
        ORDER BY height ASC, status ASC
        """,
        (run_id,),
    ).fetchall()
    if not rows:
        return None
    accepted = 0
    unaccepted = 0
    by_origin = {}
    unaccepted_list = []
    for bid, h, blen, status, origin, seen in rows:
        key = origin or "unknown"
        st = by_origin.setdefault(key, {"accepted": 0, "unaccepted": 0})
        if status == "active":
            accepted += 1
            st["accepted"] += 1
        else:
            unaccepted += 1
            st["unaccepted"] += 1
            unaccepted_list.append({
                "block_id": bid,
                "height": h,
                "branchlen": blen,
                "status": status,
                "origin_node": origin,
                "seen_on": json.loads(seen) if seen else [],
            })
    total = accepted + unaccepted
    return {
        "mined_total": total,
        "accepted": accepted,
        "unaccepted": unaccepted,
        "stale_rate_pct": round((unaccepted / total) * 100.0, 2) if total else 0.0,
        "by_origin": dict(sorted(by_origin.items())),
        "unaccepted_blocks": unaccepted_list,
    }


def list_runs(as_json=False):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    run_meta = {}
    if table_exists(cur, "runs"):
        for r in cur.execute(
            "SELECT run_id, origin_node, seed, mean_interval_s, git_revision FROM runs"
        ).fetchall():
            run_meta[r[0]] = {
                "origin_node": r[1],
                "seed": r[2],
                "mean_interval_s": r[3],
                "git_revision": r[4],
            }
    rows = cur.execute(
        """
        SELECT run_id, COUNT(DISTINCT block_id), COUNT(*), COALESCE(SUM(gap), 0), MIN(t_ns)
        FROM block_events
        GROUP BY run_id
        ORDER BY MIN(t_ns) DESC
        """
    ).fetchall()
    out = []
    for run_id, blocks, events, gaps, first_t_ns in rows:
        meta = run_meta.get(run_id, {})
        tx_summary = fetch_tx_summary(cur, run_id)
        stats = fetch_block_stats_summary(cur, run_id)
        forks = fetch_fork_summary(cur, run_id)
        breakdown = collect_delta_breakdown(cur, run_id)
        out.append({
            "run_id": run_id,
            "series": classify_series(run_id),
            "first_t_ns": first_t_ns,
            "blocks": blocks,
            "block_events": events,
            "block_gaps": gaps,
            "unique_txs": tx_summary["unique_txs"] if tx_summary else 0,
            "origin_node": meta.get("origin_node"),
            "seed": meta.get("seed"),
            "mean_interval_s": meta.get("mean_interval_s"),
            "git_revision": meta.get("git_revision"),
            "block_stats": stats,
            "forks": {k: v for k, v in forks.items() if k != "unaccepted_blocks"} if forks else None,
            "lan": summarize(breakdown["lan_deltas"]),
            "wan": summarize(breakdown["wan_deltas"]),
            "network": summarize(breakdown["non_origin_deltas"]),
            "tx": tx_summary["summary"] if tx_summary else None,
        })
    conn.close()
    if as_json:
        print(json.dumps({"runs": out}))
        return
    for r in out:
        print(
            f"{r['run_id']:20s} | blocks={r['blocks']:3d} events={r['block_events']:4d} "
            f"txs={r['unique_txs']:3d} origin={str(r['origin_node'] or 'legacy'):8s} gaps={r['block_gaps']}"
        )


def build_report(run_id="E0_baseline", origin_override=None, anchor="auto"):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    breakdown = collect_delta_breakdown(cur, run_id, origin_override=origin_override, anchor=anchor)
    rows = breakdown["rows"]
    tx_summary = fetch_tx_summary(cur, run_id)
    stats_summary = fetch_block_stats_summary(cur, run_id)
    fork_summary = fetch_fork_summary(cur, run_id)
    stats_map = fetch_block_stats_map(cur, run_id)
    block_order = {
        b_id: idx
        for idx, (b_id,) in enumerate(
            cur.execute(
                "SELECT block_id FROM block_events WHERE run_id = ? GROUP BY block_id ORDER BY MIN(t_ns) ASC",
                (run_id,),
            ).fetchall()
        )
    }
    gaps = cur.execute(
        "SELECT COALESCE(SUM(gap), 0) FROM block_events WHERE run_id = ?", (run_id,)
    ).fetchone()[0]
    run_meta = None
    if table_exists(cur, "runs"):
        cols = {c[1] for c in cur.execute("PRAGMA table_info(runs)").fetchall()}
        if "meta_json" in cols:
            r = cur.execute(
                "SELECT origin_node, seed, mean_interval_s, git_revision, meta_json FROM runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if r:
                run_meta = {
                    "origin_node": r[0], "seed": r[1], "mean_interval_s": r[2],
                    "git_revision": r[3], "extra": json.loads(r[4]) if r[4] else None,
                }
        else:
            r = cur.execute(
                "SELECT origin_node, seed, mean_interval_s, git_revision FROM runs WHERE run_id = ?", (run_id,)
            ).fetchone()
            if r:
                run_meta = {"origin_node": r[0], "seed": r[1], "mean_interval_s": r[2], "git_revision": r[3], "extra": None}
    conn.close()

    if not rows:
        return None

    per_block = breakdown["per_block"]
    blocks_list = []
    for block_id, blk in per_block.items():
        bstats = stats_map.get(block_id)
        entry = {**blk}
        if bstats:
            entry.update(bstats)
        blocks_list.append(entry)
    blocks_list.sort(key=lambda b: (b.get("height") is None, b.get("height") or 0, block_order.get(b["block_id"], 0)))

    per_node = {node: summarize(vals) for node, vals in sorted(breakdown["by_node"].items())}
    return {
        "run_id": run_id,
        "series": classify_series(run_id),
        "anchor": breakdown["anchor"],
        "meta": run_meta,
        "total_block_events": len(rows),
        "block_gaps": gaps,
        "block_stats": stats_summary,
        "forks": fork_summary,
        "mined_blocks_by_origin": dict(sorted(breakdown["miner_counts"].items())),
        "per_node": per_node,
        "lan": summarize(breakdown["lan_deltas"]),
        "wan": summarize(breakdown["wan_deltas"]),
        "network_wide": summarize(breakdown["non_origin_deltas"]),
        "tx_propagation": {
            "unique_txs": tx_summary["unique_txs"],
            "total_events": tx_summary["total_events"],
            "gaps": tx_summary["gaps"],
            "summary": tx_summary["summary"],
        } if tx_summary else None,
        "blocks": blocks_list,
    }


def print_distribution(title, stats):
    if not stats:
        return
    print(f"\n--- {title} ---")
    print(f"  Samples (N) : {stats['n']}")
    print(f"  Mean Delay  : {stats['mean_ms']:.3f} ms")
    print(f"  Min Delay   : {stats['min_ms']:.3f} ms")
    print(f"  Median (p50): {stats['p50_ms']:.3f} ms")
    print(f"  p90 Delay   : {stats['p90_ms']:.3f} ms")
    print(f"  p95 Delay   : {stats['p95_ms']:.3f} ms")
    print(f"  p99 Delay   : {stats['p99_ms']:.3f} ms")
    print(f"  Max Delay   : {stats['max_ms']:.3f} ms")


def analyze(run_id="E0_baseline", origin_override=None, as_json=False, anchor="auto"):
    report = build_report(run_id, origin_override=origin_override, anchor=anchor)
    if not report:
        if as_json:
            print(json.dumps({"error": f"No records found for run_id '{run_id}'."}))
        else:
            print(f"No records found for run_id '{run_id}'.")
        return
    if as_json:
        print(json.dumps(report))
        return

    print("\n=======================================================")
    print(f" BASELINE PROPAGATION REPORT: {report['run_id']} (anchor={report['anchor']})")
    print(f" Total block events analyzed: {report['total_block_events']}")
    print("=======================================================\n")

    if report["block_stats"]:
        bs = report["block_stats"]
        print("--- Block Payload Summary ---")
        print(
            f"  Blocks: {bs['blocks']} | Avg Tx: {bs['avg_tx']:.2f} | "
            f"Avg Size: {bs['avg_size']:.1f} B | Avg Stripped: {bs['avg_stripped']:.1f} B | "
            f"Avg Weight: {bs['avg_weight']:.1f} WU (Max: {bs['max_weight']} WU)\n"
        )
    if report.get("forks"):
        fk = report["forks"]
        print(
            f"--- Competing Miners & Fork Summary ---\n"
            f"  Mined: {fk['mined_total']} | Accepted: {fk['accepted']} | "
            f"Unaccepted (Stale/Fork): {fk['unaccepted']} ({fk['stale_rate_pct']:.2f}%)"
        )
        for node, counts in fk["by_origin"].items():
            print(f"    {node}: accepted={counts['accepted']}, unaccepted={counts['unaccepted']}")
        print()

    if len(report["mined_blocks_by_origin"]) > 1:
        print(f"--- Mined Blocks by Origin ---\n  {report['mined_blocks_by_origin']}\n")

    print("--- Per-Node Arrival Delays (All Observations) ---")
    for node, s in report["per_node"].items():
        print(
            f"  {node:5s} | Mean: {s['mean_ms']:6.2f} ms | p50: {s['p50_ms']:6.2f} ms | "
            f"p95: {s['p95_ms']:6.2f} ms | Min: {s['min_ms']:6.2f} ms | Max: {s['max_ms']:6.2f} ms (n={s['n']})"
        )

    print_distribution("Intra-Tenancy LAN Transit (Non-Origin)", report["lan"])
    print_distribution("Cross-Tenancy WAN Transit (Non-Origin)", report["wan"])
    print_distribution("Network Wide Transit Latency (Excluding Origin)", report["network_wide"])

    if report["tx_propagation"]:
        tx = report["tx_propagation"]
        print(
            f"\n--- Mempool Tx Propagation (hashtx, anchor=MIN(t_ns)) ---"
            f"\n  Unique Txs  : {tx['unique_txs']} | Events: {tx['total_events']} | Gaps: {tx['gaps']}"
        )
        if tx["summary"]:
            s = tx["summary"]
            print(f"  Samples (N) : {s['n']}")
            print(f"  Mean Delay  : {s['mean_ms']:.3f} ms")
            print(f"  Median (p50): {s['p50_ms']:.3f} ms")
            print(f"  p95 Delay   : {s['p95_ms']:.3f} ms")
            print(f"  p99 Delay   : {s['p99_ms']:.3f} ms")
            print(f"  Max Delay   : {s['max_ms']:.3f} ms")

    meta_extra = (report.get("meta") or {}).get("extra") or {}
    sign_s = (meta_extra.get("tx_summary") or {}).get("sign_ms")
    bench_v = meta_extra.get("bench_verify")
    if sign_s or bench_v:
        print("\n--- Crypto Signing & Block Verification ([bench]) ---")
        if sign_s:
            print(
                f"  Wallet Sign ({sign_s.get('mode', 'live')}): n={sign_s['n']} txs ({sign_s.get('total_inputs')} ins) | "
                f"p50={sign_s['p50_ms']:.3f} ms | p95={sign_s['p95_ms']:.3f} ms | "
                f"mean/tx={sign_s['mean_per_tx_ms']:.3f} ms | mean/in={sign_s.get('mean_per_txin_ms') or 0:.3f} ms"
            )
        if bench_v:
            print(
                f"  Block Verify ([bench]): {bench_v.get('block_connects', 0)} block connects ({bench_v.get('total_txins', 0)} txins) | "
                f"verify p50={bench_v.get('verify_p50_ms')} ms (mean {bench_v.get('verify_ms_per_txin')} ms/txin) | "
                f"connect p50={bench_v.get('connect_p50_ms')} ms (p95={bench_v.get('connect_p95_ms')} ms)"
            )

    print("\n=======================================================\n")


def analyze_pair(run_a, run_b, as_json=False):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    origin_a = get_run_origin(cur, run_a)
    origin_b = get_run_origin(cur, run_b)
    if not origin_a or not origin_b or origin_a == origin_b or "all" in (origin_a, origin_b):
        conn.close()
        msg = (
            f"Paired analysis requires two single-origin runs with distinct stored origins "
            f"(got {run_a}: {origin_a}, {run_b}: {origin_b})."
        )
        if as_json:
            print(json.dumps({"error": msg}))
        else:
            print(msg, file=sys.stderr)
        sys.exit(1)

    rows_a = fetch_deltas(cur, run_a, origin=origin_a)
    rows_b = fetch_deltas(cur, run_b, origin=origin_b)
    conn.close()

    fwd = sorted(delta for _, node, delta, _ in rows_a if node == origin_b)
    rev = sorted(delta for _, node, delta, _ in rows_b if node == origin_a)
    if not fwd or not rev:
        msg = "Missing counterpart observations between paired runs."
        if as_json:
            print(json.dumps({"error": msg}))
        else:
            print(msg, file=sys.stderr)
        sys.exit(1)

    fwd_p50 = percentile(fwd, 0.50)
    rev_p50 = percentile(rev, 0.50)
    fwd_mean = sum(fwd) / len(fwd)
    rev_mean = sum(rev) / len(rev)

    res = {
        "origin_a": origin_a,
        "origin_b": origin_b,
        "forward_run": run_a,
        "reverse_run": run_b,
        "forward_n": len(fwd),
        "reverse_n": len(rev),
        "fwd_p50_ms": round(fwd_p50, 3),
        "fwd_mean_ms": round(fwd_mean, 3),
        "rev_p50_ms": round(rev_p50, 3),
        "rev_mean_ms": round(rev_mean, 3),
        "true_one_way_p50_ms": round((fwd_p50 + rev_p50) / 2, 3),
        "true_one_way_mean_ms": round((fwd_mean + rev_mean) / 2, 3),
        "est_skew_ms": round((fwd_p50 - rev_p50) / 2, 3),
    }
    if as_json:
        print(json.dumps(res))
        return

    print("\n=======================================================")
    print(f" BI-DIRECTIONAL SKEW-CANCELLED REPORT: {origin_a} <-> {origin_b}")
    print(f" Forward: {run_a} (n={len(fwd)}) | Reverse: {run_b} (n={len(rev)})")
    print("=======================================================")
    print(f"  {origin_a} -> {origin_b} : p50 = {fwd_p50:7.3f} ms | Mean = {fwd_mean:7.3f} ms")
    print(f"  {origin_b} -> {origin_a} : p50 = {rev_p50:7.3f} ms | Mean = {rev_mean:7.3f} ms")
    print(f"  True One-Way (p50) : {res['true_one_way_p50_ms']:7.3f} ms")
    print(f"  True One-Way (Mean): {res['true_one_way_mean_ms']:7.3f} ms")
    print(f"  Est. Skew ({origin_b} - {origin_a}, p50): {res['est_skew_ms']:+7.3f} ms")
    print("=======================================================\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id", nargs="?", default="E0_baseline", help="Run ID to analyze")
    parser.add_argument("--origin", help="Override mining origin node (e.g. node1)")
    parser.add_argument("--anchor", choices=("auto", "first-seen", "origin"), default="auto", help="Reference timestamp anchor (auto uses MIN(t_ns) for multi-miner runs)")
    parser.add_argument("--list-runs", action="store_true", help="List all runs in metrics.sqlite")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    parser.add_argument(
        "--pair",
        nargs=2,
        metavar=("FORWARD_RUN", "REVERSE_RUN"),
        help="Compute skew-cancelled one-way delay from a forward/reverse pair",
    )
    args = parser.parse_args()

    if args.list_runs:
        list_runs(as_json=args.json)
    elif args.pair:
        analyze_pair(args.pair[0], args.pair[1], as_json=args.json)
    else:
        analyze(args.run_id, origin_override=args.origin, as_json=args.json, anchor=args.anchor)


if __name__ == "__main__":
    main()
