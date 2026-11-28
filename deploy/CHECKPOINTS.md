# BTQ testbed checkpoints

This is the short handoff for the next work session. Update it after every
completed task. Put detailed failures and fixes in [OPERATIONS_LOG.md](OPERATIONS_LOG.md).
Do not include credentials, private keys, wallet data, or raw node config.

## Current checkpoint

**Completed task:** Built `deploy/tx_workload.py` (UTXO fan-out setup +
multi-node 1-in/1-out Poisson transaction generator), added multi-miner
(`--origin all` with `block_origins` per-block anchoring) and `--tx-rate` /
`--tx-type` support to `deploy/run_telemetry.py`, `deploy/aggregate.py`, and
`deploy/analyze_baseline.py`, funded `txbench` wallets with 100 confirmed
`bech32` UTXOs per node (`node1`–`node4`), and verified an `E1_smoke`
multi-miner, multi-sender classical transaction run.

**Evidence:** `deploy/tx_workload.py setup --utxos-per-node 100 --amount 0.02 --addr-type bech32`
funded 400 confirmed `bech32` UTXOs (`2.00 BTQ` per node) across `node1`–`node4`.
`E1_smoke` (`--origin all --blocks 15 --seed 7 --mean-interval 2.0 --tx-rate 4 --tx-type bech32`)
passed pre/post `chronyc` (`< 2.5 ms`) and `mesh_check.py`, sending 67 txs with
`0` errors and ingesting 60 block events (`node1=5, node2=6, node3=2, node4=2`),
15 `block_stats` rows (`Avg Tx: 4.67`, `Avg Size: 953.3 B`,
`Avg Weight: 8718.3 WU`), and 412 `tx_events` with `0` ZMQ gaps. Cross-tenancy
WAN block $p_{50}$ was `46.466 ms` and `hashtx` $p_{50}$ was `48.267 ms`.

**Scope of this result:** Smoke verification of the multi-miner, multi-sender
classical workload harness (`E1_smoke`). Full multi-seed E1 baselines and
P2MR/Dilithium (`E2`) runs are next.

**Next task:** Run multi-seed Condition E1 baselines (classical `bech32` load),
then fan out `p2mr` UTXOs and run Condition E2 (`--tx-type p2mr`) to compare
Dilithium P2MR propagation and validation overhead against E1.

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

## Update after the next task

1. Replace **Current checkpoint** with the new completed task, its command or
   artifact evidence, the next single task, and any open issue.
2. Add one concise row to **Completed checkpoints**. Preserve prior rows.
3. Put the full problem, diagnosis, fix, and verification in
   [OPERATIONS_LOG.md](OPERATIONS_LOG.md).
4. Commit both Markdown files with the code or configuration change they
   describe. Never claim an experiment is reproducible until its inputs,
   outputs, and source revisions have been saved.
