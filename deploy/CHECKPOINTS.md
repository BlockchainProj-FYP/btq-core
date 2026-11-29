# BTQ testbed checkpoints

This is the short handoff for the next work session. Update it after every
completed task. Put detailed failures and fixes in [OPERATIONS_LOG.md](OPERATIONS_LOG.md).
Do not include credentials, private keys, wallet data, or raw node config.

## Current checkpoint

**Completed task:** Redesigned `BlockchainProj-FYP/Frontend` into a visual,
low-text 5-hub BTQ Testbed Control Plane and Past Telemetry Explorer, fixed
`NetworkTopologySvg` overlaps, parallelized both `deploy/tx_workload.py
collect_status()` (`2.40s`) and `deploy/cluster_inspect.py` (`peers`/`block-check`/
`mempool` `~0.69s`, `status` `5.81s`), added Express TTL/in-flight deduplication
in `server.js` (`0.002s` warm) plus client-side `cacheStore.js` instant revisit
state, fixed `Mining.jsx` `chain.tip` display + added `?slim=1` `/api/blocks`
(`2.6 KB`, `0.007s`) and awaited tip refresh after `mine`, and enriched
`deploy/analyze_baseline.py` JSON outputs.

**Evidence:** `oxlint` (`0` errors across `25` files) and `vite build`
(`201ms`, `dist/assets/index-DCSLMLil.js`); `btq-dashboard.service` `active` on
VM 145 (`127.0.0.1:4000`); `/api/blocks?limit=15&slim=1` `0.007s` (`2672` B),
`/api/cluster/peers` `0.69s`, `block-check` `0.69s`, `mempool` `0.69s`,
`status` (`?fresh=1` `5.81s`, warm `0.002s`), `/api/testbed/wallets` `2.40s`,
and `deploy/mesh_check.py` `PASS`.

**Scope of this result:** Full control-plane integration and live service
hosting on VM 145 (`127.0.0.1:4000`, SSH-tunneled by operators). Single-seed
and multi-seed Condition E1 (`mixed`) vs Condition E2 (`p2mr`) experiments can
now be launched and inspected either from the CLI or the dashboard.

**Next task:** Run the multi-seed Condition E1 (`--tx-type mixed`) and
Condition E2 (`--tx-type p2mr`) suites across the role-based wallets on `v0.6.0`
(via `deploy/run_telemetry.py` or the dashboard Test Runner) and compare them in
Experiment Analytics.

**Open issue:** None blocking. VM 84-initiated TCP `19444` toward `node3`/`node4`
times out, which is non-blocking because `node3`/`node4` outbound connections
maintain the full mesh; the planning-draft RPC password item was closed per
operator.

## Completed checkpoints

| Checkpoint | Outcome | Evidence |
|---|---|---|
| Team repositories | Public `btq-core` fork and private `Frontend` repository established; dashboard code on `Frontend/main`. | Core fork and dashboard repository available to the team. |
| Two Hussain nodes | Matching BTQ Core build, regtest RPC, mining wallet, and P2P. | Same core source commit and block hash on both nodes. |
| Four-node connectivity | Hussain and Abyaan nodes peered with three expected unique peers each. | `deploy/mesh_check.py` returned `PASS` on all four. |
| Dashboard on VM 84 | Source snapshot deployed, Node 22 installed, frontend built, API returned height 3 through an SSH tunnel. | HTTP 200 and RPC result 3 at setup; later boot startup was completed. |
| Time synchronization | Chrony installed and active on all four VMs. | Later tracking readings had normal leap status and reduced clock uncertainty. Recheck before every timed run. |
| First block propagation smoke tests | Node1 mined block 4; node3 mined block 5; each reached all four nodes. | Matching height and best-block hash in saved checker output. |
| Deployment inventory and checker | `addressing.yaml`, `mesh_check.py`, and requirements committed to the core fork. | Commit `869926f`; checker passed. |
| Node service conversion | All four nodes use systemd `btqd`, telemetry flags, loopback RPC/ZMQ, and saved peers. | Service checks, port bindings, and subsequent mesh checks passed. |
| Reboot recovery | All four nodes were reboot-tested; missing P2P host rules were corrected and saved. | Final checker `PASS` after Hussain VM reboot tests; firewall rules survived reboot. |
| Configuration source | Secret-free renderer and exact tested service unit prepared in `deploy/`. | Renderer checks cover credential preservation, peer lists, output mode, and no overwrite; service template hash matched installed units on nodes 1 and 2. |
| Node1 candidate review | Rendered node1's private candidate from its live config without replacing it. | Candidate mode `0600`, expected nonsecret settings and three peers, and service unit matched. |
| Node2 candidate review | Reviewed a previously rendered private candidate without overwriting it or changing the live config. | Candidate mode `0600`, expected nonsecret settings and three peers, RPC credentials matched live config in a private comparison, and service unit matched. |
| Node3 candidate review | Rendered a private candidate after installing PyYAML in its virtual environment. | Candidate mode `0600`, expected nonsecret settings and three peers, RPC credentials matched live config in a private comparison, and service unit matched. |
| Four-node candidate review | Reviewed node4 and completed private credential comparisons on all four nodes. No live config was replaced. | All candidates mode `0600`, expected nonsecret settings and three peers, credentials matching live configs, and service units matching the committed template. |
| VM 84 dashboard boot service | Installed a loopback-only dashboard unit from the private Frontend repository and rebooted VM 84. | Service active after reboot; API and RPC height 5, frontend HTTP 200, port 4000 on 127.0.0.1. |
| Checker source identity fix | Compared core `src` tree and binary version instead of requiring equal documentation revisions. | Live four-node check passed: identical height 5, best hash, source tree, binary version, and three expected peer IPs each. |
| Isolated short run | Ran three new local regtest nodes on VM 145 with seed 7, a 20-second window, and four-second mean block interval. | 12 planned and 12 recorded blocks; matching local height 12 and tips; private run directory mode `0700`; no extra `btqd` left running; production four-node checker `PASS` at height 5. |
| Isolated 10-minute run | Ran the three-node local cluster on VM 145 with seed 7, a 600-second window, and five-second mean block interval. | Manifest `complete`; 143 planned and recorded blocks; all local tips match at height 143; only production `btqd` remains; four-node mesh checker `PASS` at height 5. |
| Probed isolated runs | Added one loopback ZMQ probe per local node and chrony snapshots to the manifest. Repeated a 20-second run and a 10-minute run on VM 145. | Short run: 12 events per probe. Long run: 143 events per probe, 429 arrival rows, matching local tips, no sequence gaps; production mesh unchanged at height 5. |
| Four-VM probe deployment and smoke run | Installed probe code and pyzmq on nodes 1-4. Added OCI local NTP as a preferred chrony source on node2 after its public source failed the clock gate. Ran one production regtest block from node1. | Four matching ZMQ events, normal leap status and under 5 ms offset/dispersion before and after, no sequence gaps, temporary probes stopped, all nodes at height 6 with the same hash and mesh checker `PASS`. |
| Paired E0 baselines and NTP alignment | Aligned `chrony` across all four VMs to OCI link-local NTP (`169.254.169.254`), added `--origin`, LAN/WAN separation, and `--pair` skew cancellation to `aggregate.py`/`analyze_baseline.py`, and ran `E0_paired_fwd` + `E0_paired_rev` (`seed=7`, 25 blocks each). | All 4 VMs locked to `169.254.169.254` (`RMS offset` `0.018–0.114 ms`); 100/100 events and 0 gaps per run; `node1 <-> node4` true one-way $p_{50} = 16.996\text{ ms}$ (est. skew `-0.551 ms`); `mesh_check.py` `PASS` at height `264`. |
| Multi-seed E0 freeze and open-item closure | Added `deploy/run_telemetry.py`, ran 3-seed paired E0 baselines (`E0_v2_s{7,11,19}_{fwd,rev}`, 50 blocks each), tested VM 84 outbound TCP `19444`, and closed open testbed items. | 1,200 block events, 0 gaps; `node1 <-> node4` true one-way $p_{50}$ `16.574–16.901 ms`; VM 84 outbound `19444` timed out (non-blocking); `mesh_check.py` `PASS` at height `564`. |
| Block-payload and `hashtx` telemetry | Added `block_stats` (`tx_count`, `size`, `weight`) ingestion to `aggregate.py` and Block Payload Summary + `hashtx` propagation percentiles to `analyze_baseline.py`. | `py_compile` passed; `analyze_baseline.py E0_v2_s7_fwd` reported `Unique Txs: 50 | Events: 200 | Gaps: 0`, $p_{50} = 15.341\text{ ms}$. |
| Multi-miner E1 harness and smoke run | Added `deploy/tx_workload.py`, `--origin all` per-block anchoring, and `--tx-rate`/`--tx-type` orchestration; fanned out 400 `bech32` UTXOs and ran `E1_smoke`. | 67 txs sent (`0` errors); 15 blocks (`Avg Tx: 4.67`, `Avg Weight: 8718.3 WU`), 0 ZMQ gaps; WAN block $p_{50} = 46.466\text{ ms}$, `hashtx` $p_{50} = 48.267\text{ ms}$. |
| Upgrade 4-VM mesh to `v0.6.0` (Dilithium5) | Rebased `deploy/README.md` onto `ff0e695e9` (`btq-ag` `release/v0.6.0-testnet`), rebuilt `btqd` and `btq-cli` on `node1`–`node4`, and restarted systemd services. | All 4 nodes report `BTQ Core version v0.6.0`, `source_tree=b6d4887fc3d7`, height `605`, `unique_peers=3`, and `mesh_check.py` `PASS`. |
| Mainnet-sampled mixed E1 profile | Added `deploy/sample_mainnet.py` + `deploy/workload_profile.yaml` (`mempool.space` blocks `977982–977996`, 1,271 txs), added `mixed` multi-shape tx generation, and ran `E1_mixed_smoke`. | 64 multi-shape txs (`0` errors) across `bech32`/`bech32m`/`p2sh-segwit`/`legacy`; 15 blocks (`Avg Size: 1164.1 B`, `Avg Weight: 11328.1 WU`), 0 ZMQ gaps; WAN $p_{50} = 45.944\text{ ms}$. |
| Role-based wallet calibration (`E1_cal_smoke`) | Extended `sample_mainnet.py` (`blocks 977993–978002`, 616 txs / 1,105 outputs), documented sources in `WORKLOAD_SOURCES.md`, refactored `tx_workload.py` into unequal role wallets with heavy-tailed UTXOs, and ran `E1_cal_smoke`. | `520` role UTXOs funded; `60` txs (`0` errors: `retail_modern=44`, `exchange_hot=11`, `legacy_svc=5`), `15` blocks (`Avg Size: 1034.1 B`, `Avg Weight: 10082.1 WU`), 0 ZMQ gaps; WAN $p_{50} = 19.172\text{ ms}$. |
| Full testbed dashboard integration on VM 145 | Added `deploy/cluster_inspect.py` + JSON outputs in `analyze_baseline.py`/`tx_workload.py`; built multi-node Express+React control plane in `BlockchainProj-FYP/Frontend` (`Overview`, `MeshPeers`, `Blocks`, `Wallets`, `TxStudio`, `Mining`, `Mempool`, `TestRunner`, `Analytics`, and node-switched single-node pages); hosted on VM 145 (`127.0.0.1:4000`, `btq-dashboard.service`). | `oxlint` (`0` errors) and `vite build` passed; systemd unit `active (running)`; all cluster, wallet, dry-run tx, experiment report/pair, and `node2` SSH RPC endpoints returned HTTP `200`; `mesh_check.py` `PASS` at height `757`. |
| Visual UI overhaul & Past Telemetry Explorer | Refactored `Frontend` into a 5-hub shell with collapsible Activity Drawer; added custom SVG visualizations (`NetworkTopologySvg`, `CrossRunBarSvg`, `LatencyRangeSvg`, `BlockTimelineSvg`, `SkewVectorSvg`, `StackedBar`) and `HowItWorks`; enriched `analyze_baseline.py` run summaries and block weights; aligned `Mining`/`TestRunner` options with `server.js`. | `oxlint` (`0` errors), `vite build` (`199ms`), `btq-dashboard.service` `active`, `/api/experiments/runs` (`22` runs with `wan`/`lan`/`tx` summaries), `/api/experiments/runs/E1_cal_smoke` (`15` weighted blocks), and `mesh_check.py` `PASS`. |

## Update after the next task

1. Replace **Current checkpoint** with the new completed task, its command or
   artifact evidence, the next single task, and any open issue.
2. Add one concise row to **Completed checkpoints**. Preserve prior rows.
3. Put the full problem, diagnosis, fix, and verification in
   [OPERATIONS_LOG.md](OPERATIONS_LOG.md).
4. Commit both Markdown files with the code or configuration change they
   describe. Never claim an experiment is reproducible until its inputs,
   outputs, and source revisions have been saved.
