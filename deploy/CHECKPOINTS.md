# BTQ testbed checkpoints

This is the short handoff for the next work session. Update it after every
completed task. Put detailed failures and fixes in [OPERATIONS_LOG.md](OPERATIONS_LOG.md).
Do not include credentials, private keys, wallet data, or raw node config.

## Current checkpoint

**Completed task:** Funded `node5` and `node6` role wallets (`retail_modern`, `exchange_hot`, `legacy_svc`) with `260` classical (`mixed`, non-`p2mr`) calibrated UTXOs (`30.536 BTQ` from `node1/miner`, plus `4` `bech32m` top-ups on `node1/retail_modern`) and confirmed across the 6-node mesh.

**Evidence:** `.venv/bin/python deploy/tx_workload.py setup --addr-type mixed` funded `node5/retail_modern` (`80` UTXOs, `1.094 BTQ`), `node5/exchange_hot` (`70` UTXOs, `26.520 BTQ`), `node6/retail_modern` (`80` UTXOs, `1.200 BTQ`), and `node6/legacy_svc` (`30` UTXOs, `1.700 BTQ`) in block `3109b2338f8f0e9f3da3e7ef75a04c01b2b982314910c313e0fed906bd5a8910`; `deploy/mesh_check.py` returned `PASS` across `node1`–`node6` at `height=884`.

**Scope of this result:** All 6 nodes (`node1`–`node6`) now hold role-matched classical UTXOs ready for `E1` 6-node competition & congestion runs; `node5`/`node6` have `0` `p2mr` UTXOs as requested.

**Next task:** Run 6-node Condition E1 (`mixed`) benchmark suites (`node1`–`node6`), and fund `p2mr` UTXOs (`tx_workload.py setup --addr-type p2mr`) when ready for Condition E2.

**Open issue:** None blocking. VM 84-initiated TCP `19444` toward `node3`/`node4` times out, which is non-blocking because `node3`/`node4` outbound connections maintain the full mesh; the planning-draft RPC password item was closed per operator.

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
| Full testbed dashboard integration on VM 145 | Added `deploy/cluster_inspect.py` + JSON outputs in `analyze_baseline.py`/`tx_workload.py`; built multi-node Express+React control plane in `BlockchainProj-FYP/Frontend` (`Overview`, `MeshPeers`, `Blocks`, `Wallets`, `TxStudio`, `Mining`, `Mempool`, `TestRunner`, `Analytics`, `Landing`/`TutorialDeck`, and node-switched RPC pages); hosted on VM 145 (`127.0.0.1:4000`, `btq-dashboard.service`). | `oxlint` (`0` errors), `vite build`, `/api/testbed/wallet-map` (`1,518` addrs), `/images/*` HTTP `200`, and `mesh_check.py` `PASS`. |
| Competing 4-node Poisson miners & fee market (`E1_compete_smoke`) | Added `fee_rate_tiers` (`1.5–75 sat/vB`), per-node `miner` wallets on `node1`–`node4`, `--compete` concurrent miner workers in `run_telemetry.py`, and `fork_blocks` ingestion/reporting in `aggregate.py` + `analyze_baseline.py` + dashboard UI. | `E1_compete_smoke`: `69` txs (`0` errors, `1.56–71.73 sat/vB`); `25` competing blocks -> `22` accepted, `3` unaccepted `valid-fork` (`12.00%` stale rate); `0` ZMQ gaps; `mesh_check.py` `PASS`. |
| High-throughput tx congestion (`E1_congestion_clean`) | Upgraded `tx_workload.py` to 4 parallel persistent HTTP JSON-RPC emitters + same-node unconfirmed change recycling (`ancestor_depth < 12`). | `E1_congestion_clean` (`40 tx/s`): `553` txs (`123` chained, `0` errors), `Avg Tx: 77.62`, `Avg Weight: 180,571.5 WU` (`Max: 597,835 WU`), WAN $p_{50} = 39.55\text{ ms}$, `0` gaps. |
| Run Visualizer & Money-Flow Explorer | Added `runs.meta_json` persistence (`aggregate.py`/`run_telemetry.py`), `cluster_inspect.py run-replay`, `/api/experiments/runs/:runId/replay`, `MoneyFlowSvg`, and interactive block/tx replay in `Analytics.jsx`. | Verified `run-replay` + dashboard endpoints on `E1_compete_smoke` (`25` blocks, `3` stale `valid-fork`, `5.2362` BTQ moved) and `E1_congestion_clean` (`8` blocks, `613` txs, `16.4977` BTQ moved, `12` edges); `oxlint` `0` errors, `vite build` ok. |
| Transaction Studio P2MR `toAddress` trim & input fallback notice | Trimmed `toAddress` in `server.js`/`TxStudio.jsx`, fixed `Object.keys(result.outputs)` count (`0 out` bug), and added fallback warning when spending classical inputs into a P2MR output. | Created `p2mr` addr on `node3/retail_modern`; dry-run with whitespace-padded `toAddress` returned `246 B / 144 vB / 2301 WU`; `oxlint` `0` errors, `vite build` ok. |
| Block tx byte-size column (`TxFlowTable.jsx`) | Added rightmost `Size` (`B`) column to `TxFlowTable` across Mining, Blocks, and Run Visualizer block views. | `oxlint` `0` errors, `vite build` (`209ms`), `btq-dashboard.service` restarted, `/api/blocks/height/857` verified (`169 B` / `339 B`). |
| 6-node ($K_6$) expansion (`node5` & `node6`) | Provisioned `node5`/`node6` (`v0.6.0`, `chrony` `169.254.169.254`, `TCP 19444`, `btqd.service`), updated `addressing.yaml`/`deploy/`/`Frontend` for 6 nodes across 3 tenancies, and verified mesh + dashboard. | `mesh_check.py` `PASS` (`node1`–`node6` at `height=883`, `unique_peers=5` each); dashboard `/api/cluster/status` `6/6 PASS`, `/api/cluster/peers` `30/30` edges. |
| Node 5 & 6 classical (`mixed`) funding | Funded `node5` (`retail_modern` 80, `exchange_hot` 70) and `node6` (`retail_modern` 80, `legacy_svc` 30) via `tx_workload.py setup --addr-type mixed` (no `p2mr`). | Confirmed in block `3109b233...` (`height=884`, `30.536 BTQ` across `node5`/`node6`); `mesh_check.py` `PASS` across `node1`–`node6`. |

## Update after the next task

1. Replace **Current checkpoint** with the new completed task, its command or
   artifact evidence, the next single task, and any open issue.
2. Add one concise row to **Completed checkpoints**. Preserve prior rows.
3. Put the full problem, diagnosis, fix, and verification in
   [OPERATIONS_LOG.md](OPERATIONS_LOG.md).
4. Commit both Markdown files with the code or configuration change they
   describe. Never claim an experiment is reproducible until its inputs,
   outputs, and source revisions have been saved.
