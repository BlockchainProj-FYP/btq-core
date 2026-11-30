#!/usr/bin/env python3
"""Fetch node probe JSONL logs and ingest them into metrics.sqlite."""

import argparse
import glob
import json
import os
import sqlite3
import subprocess
import sys

DB_PATH = "metrics.sqlite"
LOG_DIR = "/tmp/experiment_logs"
CLI_PATH = "/home/ubuntu/btq-core/src/btq-cli"
INVENTORY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "addressing.yaml")


def load_remote_nodes():
    try:
        import yaml
        with open(INVENTORY_PATH) as f:
            inv = yaml.safe_load(f) or {}
        return {
            n: v["public_ip"]
            for n, v in (inv.get("nodes") or {}).items()
            if n != "node1" and v.get("status") == "active" and v.get("public_ip")
        }
    except Exception:
        return {
            "node2": "84.235.244.35",
            "node3": "130.210.56.76",
            "node4": "132.226.188.199",
        }


REMOTE_NODES = load_remote_nodes()


def setup_db(conn):
    cur = conn.cursor()
    cur.execute("""
    CREATE TABLE IF NOT EXISTS block_events (
        block_id TEXT NOT NULL,
        node_id TEXT NOT NULL,
        t_ns INTEGER NOT NULL,
        seq INTEGER NOT NULL,
        gap INTEGER NOT NULL,
        run_id TEXT NOT NULL,
        PRIMARY KEY (block_id, node_id, run_id)
    )
    """)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS tx_events (
        tx_id TEXT NOT NULL,
        node_id TEXT NOT NULL,
        t_ns INTEGER NOT NULL,
        seq INTEGER NOT NULL,
        gap INTEGER NOT NULL,
        run_id TEXT NOT NULL,
        PRIMARY KEY (tx_id, node_id, run_id)
    )
    """)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS runs (
        run_id TEXT PRIMARY KEY,
        origin_node TEXT,
        seed INTEGER,
        mean_interval_s REAL,
        git_revision TEXT,
        meta_json TEXT
    )
    """)
    cols = {r[1] for r in cur.execute("PRAGMA table_info(runs)").fetchall()}
    if "meta_json" not in cols:
        cur.execute("ALTER TABLE runs ADD COLUMN meta_json TEXT")
    cur.execute("""
    CREATE TABLE IF NOT EXISTS block_stats (
        block_id TEXT NOT NULL,
        run_id TEXT NOT NULL,
        height INTEGER,
        tx_count INTEGER,
        size INTEGER,
        strippedsize INTEGER,
        weight INTEGER,
        PRIMARY KEY (block_id, run_id)
    )
    """)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS block_origins (
        block_id TEXT NOT NULL,
        run_id TEXT NOT NULL,
        origin_node TEXT NOT NULL,
        PRIMARY KEY (block_id, run_id)
    )
    """)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS fork_blocks (
        block_id TEXT NOT NULL,
        run_id TEXT NOT NULL,
        height INTEGER,
        branchlen INTEGER,
        status TEXT NOT NULL,
        origin_node TEXT,
        seen_on_nodes TEXT,
        PRIMARY KEY (block_id, run_id)
    )
    """)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS node_snapshots (
        ts_ns INTEGER NOT NULL,
        run_id TEXT NOT NULL,
        node_id TEXT NOT NULL,
        height INTEGER,
        mempool_txs INTEGER,
        mempool_bytes INTEGER,
        mempool_minfee REAL,
        peers INTEGER,
        avg_ping_ms REAL,
        chrony_offset_ms REAL,
        PRIMARY KEY (ts_ns, run_id, node_id)
    )
    """)
    conn.commit()


def git_revision():
    try:
        res = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=5,
        )
        return res.stdout.strip() if res.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def fetch_block_stats(block_ids, run_id):
    stats_rows = []
    if not os.path.exists(CLI_PATH):
        return stats_rows
    for block_id in sorted(block_ids):
        try:
            res = subprocess.run(
                [CLI_PATH, "-regtest", "getblock", block_id, "1"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=5,
            )
            if res.returncode != 0:
                continue
            info = json.loads(res.stdout)
            stats_rows.append((
                block_id,
                run_id,
                info.get("height"),
                info.get("nTx"),
                info.get("size"),
                info.get("strippedsize"),
                info.get("weight"),
            ))
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
            continue
    return stats_rows


def fetch_logs():
    os.makedirs(LOG_DIR, exist_ok=True)
    if os.path.exists("/home/ubuntu/node1_probe.jsonl"):
        subprocess.run(
            ["cp", "/home/ubuntu/node1_probe.jsonl", f"{LOG_DIR}/node1_probe.jsonl"],
            check=True,
        )

    for node_id, ip in REMOTE_NODES.items():
        dest = f"{LOG_DIR}/{node_id}_probe.jsonl"
        cmd = [
            "scp",
            "-o",
            "BatchMode=yes",
            f"ubuntu@{ip}:/home/ubuntu/{node_id}_probe.jsonl",
            dest,
        ]
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if res.returncode == 0:
            print(f"Fetched {node_id} log from {ip}")
        else:
            print(f"Warning: Failed to fetch log from {node_id} ({ip}): {res.stderr.decode().strip()}")


def ingest(run_id, origin=None, seed=None, mean_interval=None, block_origins=None, fork_rows=None, run_meta=None, snapshots=None):
    conn = sqlite3.connect(DB_PATH)
    setup_db(conn)
    cur = conn.cursor()

    block_rows = []
    tx_rows = []
    block_ids = set()

    for file_path in glob.glob(f"{LOG_DIR}/node*_probe.jsonl"):
        with open(file_path, "r") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                    row = (d["id"], d["n"], d["t_ns"], d["seq"], 1 if d.get("gap") else 0, run_id)
                    if d.get("topic") == "hashblock":
                        block_rows.append(row)
                        block_ids.add(d["id"])
                    elif d.get("topic") == "hashtx":
                        tx_rows.append(row)
                except json.JSONDecodeError:
                    continue

    stats_rows = fetch_block_stats(block_ids, run_id)
    origin_rows = [(bid, run_id, node) for bid, node in (block_origins or {}).items()]
    f_tuples = [
        (
            r["block_id"],
            run_id,
            r.get("height"),
            r.get("branchlen", 0),
            r.get("status", "active"),
            r.get("origin_node"),
            json.dumps(r.get("seen_on_nodes") or []),
        )
        for r in (fork_rows or [])
    ]

    snap_tuples = [
        (
            int(s["ts_ns"]),
            run_id,
            s["node_id"],
            s.get("height"),
            s.get("mempool_txs"),
            s.get("mempool_bytes"),
            s.get("mempool_minfee"),
            s.get("peers"),
            s.get("avg_ping_ms"),
            s.get("chrony_offset_ms"),
        )
        for s in (snapshots or [])
        if s.get("ts_ns") is not None and s.get("node_id")
    ]

    upsert_sql = """
    INSERT INTO {table} VALUES (?, ?, ?, ?, ?, ?)
    ON CONFLICT({id_col}, node_id, run_id) DO UPDATE SET
        t_ns = excluded.t_ns,
        seq = excluded.seq,
        gap = excluded.gap
    WHERE excluded.t_ns < {table}.t_ns
    """
    cur.executemany(upsert_sql.format(table="block_events", id_col="block_id"), block_rows)
    cur.executemany(upsert_sql.format(table="tx_events", id_col="tx_id"), tx_rows)
    cur.executemany("INSERT OR REPLACE INTO block_stats VALUES (?, ?, ?, ?, ?, ?, ?)", stats_rows)
    if origin_rows:
        cur.executemany("INSERT OR REPLACE INTO block_origins VALUES (?, ?, ?)", origin_rows)
    if f_tuples:
        cur.executemany("INSERT OR REPLACE INTO fork_blocks VALUES (?, ?, ?, ?, ?, ?, ?)", f_tuples)
    if snap_tuples:
        cur.executemany("INSERT OR REPLACE INTO node_snapshots VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", snap_tuples)
    cur.execute(
        "INSERT OR REPLACE INTO runs (run_id, origin_node, seed, mean_interval_s, git_revision, meta_json) VALUES (?, ?, ?, ?, ?, ?)",
        (run_id, origin, seed, mean_interval, git_revision(), json.dumps(run_meta) if run_meta else None),
    )
    conn.commit()
    print(
        f"\nIngested {len(block_rows)} block records, {len(tx_rows)} tx records, "
        f"and {len(stats_rows)} block_stats rows into {DB_PATH}"
    )

    if origin_rows:
        anchor_label = "origin=per-block"
        query = """
        WITH anchor_times AS (
            SELECT b.block_id, b.t_ns AS anchor_t
            FROM block_events b
            JOIN block_origins o ON b.block_id = o.block_id AND b.run_id = o.run_id AND b.node_id = o.origin_node
            WHERE b.run_id = ?
        )
        SELECT
            b.block_id,
            b.node_id,
            ROUND((b.t_ns - a.anchor_t) / 1e6, 3) AS delta_ms
        FROM block_events b
        JOIN anchor_times a ON b.block_id = a.block_id
        WHERE b.run_id = ?
        ORDER BY b.block_id, delta_ms ASC;
        """
        rows = cur.execute(query, (run_id, run_id)).fetchall()
    elif origin and origin != "all":
        anchor_label = f"origin={origin}"
        query = """
        WITH anchor_times AS (
            SELECT block_id, t_ns AS anchor_t
            FROM block_events
            WHERE run_id = ? AND node_id = ?
        )
        SELECT
            b.block_id,
            b.node_id,
            ROUND((b.t_ns - a.anchor_t) / 1e6, 3) AS delta_ms
        FROM block_events b
        JOIN anchor_times a ON b.block_id = a.block_id
        WHERE b.run_id = ?
        ORDER BY b.block_id, delta_ms ASC;
        """
        rows = cur.execute(query, (run_id, origin, run_id)).fetchall()
    else:
        anchor_label = "anchor=MIN(t_ns)"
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
            ROUND((b.t_ns - m.min_t) / 1e6, 3) AS delta_ms
        FROM block_events b
        JOIN min_times m ON b.block_id = m.block_id
        WHERE b.run_id = ?
        ORDER BY b.block_id, delta_ms ASC;
        """
        rows = cur.execute(query, (run_id, run_id)).fetchall()

    print(f"\n--- Propagation Latencies for run_id: '{run_id}' ({anchor_label}) ---")
    for block_id, node, delta in rows:
        print(f"Block: {block_id[:16]}... | Node: {node:5s} | Delta: {delta:8.3f} ms")

    conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id", nargs="?", default="E0_initial", help="Unique run identifier")
    parser.add_argument("--origin", help="Mining origin node (e.g. node1, or 'all' with --block-origins-json)")
    parser.add_argument("--block-origins-json", help="JSON mapping {block_hash: miner_node}")
    parser.add_argument("--forks-json", help="JSON list of accepted/unaccepted fork block records")
    parser.add_argument("--snapshots-json", help="JSON list of periodic node mempool/health snapshots")
    parser.add_argument("--meta-json", help="JSON object of run configuration and tx summary")
    parser.add_argument("--seed", type=int, help="Random seed used for block schedule")
    parser.add_argument("--mean-interval", type=float, help="Mean block interval in seconds")
    parser.add_argument("--skip-fetch", action="store_true", help="Ingest existing logs without SCP")
    args = parser.parse_args()

    block_origins = None
    if args.block_origins_json:
        with open(args.block_origins_json, "r") as f:
            block_origins = json.load(f)

    fork_rows = None
    if args.forks_json:
        with open(args.forks_json, "r") as f:
            fork_rows = json.load(f)

    snapshots = None
    if args.snapshots_json:
        with open(args.snapshots_json, "r") as f:
            snapshots = json.load(f)

    run_meta = None
    if args.meta_json:
        with open(args.meta_json, "r") as f:
            run_meta = json.load(f)

    if not args.skip_fetch:
        fetch_logs()
    ingest(
        args.run_id,
        origin=args.origin,
        seed=args.seed,
        mean_interval=args.mean_interval,
        block_origins=block_origins,
        fork_rows=fork_rows,
        run_meta=run_meta,
        snapshots=snapshots,
    )


if __name__ == "__main__":
    main()
