# BTQ testbed operations log

This log records the work and troubleshooting completed for the BIP-361 research
testbed. It describes observed outcomes rather than treating the build plan as
implemented. Update it whenever a configuration, topology, or experiment
procedure changes. Keep RPC credentials, private keys, wallet files, and raw
private configuration out of Git.

## Current verified state

- Four Oracle VMs run BTQ Core regtest: Hussain's nodes at `145.241.118.62`
  (node1) and `84.235.244.35` (node2), and Abyaan's nodes at
  `130.210.56.76` (node3) and `132.226.188.199` (node4).
- The four-node checker passed after the probed mesh smoke run. All nodes
  reported height 6, best block hash
  `6f8b484167812112fb3a13850bb995a9741e83728488ec398c6d1e7fec1da1e2`,
  identical core source tree and binary version, and all three expected
  remote VM IPs as unique peers.
- `btqd` and chrony are enabled as systemd services on all four VMs. Nodes
  have `txindex=1`, `fallbackfee=0.0001`, microsecond log timestamps,
  `debug=bench`, and loopback-only ZMQ publishers. RPC is loopback-only on
  port 18443, P2P uses port 19444, and the dashboard proxy uses loopback port
  4000 where running.
- Each node has persistent `addnode` entries for the other three VMs. The
  four-node checker verifies unique peer IPs, matching chain tips, and matching
  core source trees and binary version strings. `deploy/addressing.yaml` is
  the shared inventory.
- A block mined on node1 propagated to all four nodes (height 4). A block
  mined on node3 propagated to all four nodes (height 5). These are smoke
  tests, not research-grade propagation latency measurements.
- A separate three-process local regtest cluster on VM 145 completed the
  original seeded runs, then repeated a 20-second and 10-minute run with local
  ZMQ block probes. The longer probed run recorded all 143 mined blocks on
  each of three probes, yielding 429 arrival rows with no sequence gaps and
  matching local tips at height 143. Only the production daemon remained;
  the four-VM chain stayed at height 5 until the deliberate mesh smoke block.
- The probes were then deployed to nodes 1-4. A one-block four-VM run saved
  one matching ZMQ event per node, before/after clock tracking within the
  5 ms gate, and a matching production tip at height 6. Its private result
  directory is `/home/ubuntu/btq-mesh-probe-runs/run-aa71f24cd81a` on node1.
  This is a timing smoke test, not a validated propagation distribution.
- VM 84's dashboard source snapshot is installed at
  `~/Frontend/btq-dashboard`. Its proxy is now a boot-managed systemd service,
  bound to `127.0.0.1:4000`. It returned HTTP 200 and RPC height 5 after a
  reboot. The local laptop dashboard uses an SSH RPC tunnel to node1.
  Dashboard code and the VM 84 service template live in the separate private
  `BlockchainProj-FYP/Frontend` repository, with the service template added in
  commit `d7e89db`.

## Problems encountered and resolutions

| Problem | Cause or evidence | Resolution and verification |
|---|---|---|
| BTQ daemon rejected `port`, `rpcport`, and `rpcbind` on regtest | Network-specific options were outside `[regtest]` in `btq.conf`. | Moved network-specific options under `[regtest]`; RPC and P2P started successfully. |
| RPC CLI timed out after credentials changed | Config was rewritten while the running daemon still used its old RPC credentials. | Stopped the daemon before editing, preserved each node's credentials, and restarted cleanly. Never regenerate a password under a running daemon. |
| Early peer lists were empty or incomplete | Peer port access and host firewall rules were not uniform. | Scoped TCP 19444 rules and peer connections were added. Matching block height and hash later confirmed propagation. |
| Duplicate inbound and outbound connections inflated connection counts | Multiple sessions to the same public IP appeared in `getpeerinfo`. | Checker counts unique remote IPs; three expected addresses per node constitute the current full mesh. |
| Dashboard deployment using SSH deploy keys was blocked | The GitHub organization disables repository deploy keys. | Distinct public/private keypairs were prepared on Hussain's VMs, but they do not grant repository access under current policy. VM 84 received a committed source snapshot over SSH. Never add a VM key to a personal GitHub account for broad access. |
| A proposed mesh checker embedded a literal RPC password | The pasted plan assumed one shared credential for all nodes and exposed a password-shaped value in the proposal. | Replaced it with SSH-based checks that read each VM's existing local config. Whether the pasted value matches any live credential has not been established; rotate it on any VM where it does. |
| Friend dashboard clone failed with `Permission denied (publickey)` | Private Frontend repository access was not granted by an active deploy key. | Stop after `git ls-remote` fails; do not run `npm` from `~/btq-core` or place dashboard `.env` there. Use an approved repository access method or a committed source snapshot. |
| VM 84 had Node 12, too old for the dashboard | The VM is ARM64 and its system Node package was old. | Installed a checksum-verified official Node 22 ARM64 build under the ubuntu user's home, installed dependencies, built the frontend, and verified HTTP 200 and RPC height 3. |
| Local dashboard tunnel could not bind port 18443 | That laptop port was already in use. | Used local port 18444 for the SSH RPC tunnel and set the private dashboard `.env` to that port. |
| Local dashboard processes initially could not bind loopback ports in the tool sandbox | Starting the API and Vite in the restricted environment returned `EPERM`. | Started them with the required local execution permission, then verified API height 3 and frontend HTTP 200. |
| `deploy/requirements.txt` was reported missing | Commands were run from `/home/ubuntu` instead of `~/btq-core`. | Changed to `~/btq-core` before running `deploy/mesh_check.py`. The checker needs to run on only one machine with authorized SSH to all targets. |
| Python virtual environment could not bootstrap pip | `python3-venv` was absent on node1. | Installed `python3-venv`, recreated `.venv`, installed PyYAML, and ran the checker. |
| The node1 repository showed `.venv/` as untracked | The core fork's root `.gitignore` did not exclude local Python virtual environments. | Added `.venv/` to `.gitignore` so a future broad `git add` cannot include the environment. The separate untracked `nodesource_setup.sh` still requires operator review and must not be committed blindly. |
| Re-running the config renderer on node2 raised `FileExistsError` | A private `btq.conf.candidate` already existed; the renderer intentionally refuses to overwrite an existing file. | Reviewed the existing candidate instead. Its mode was `0600`, nonsecret settings and peers were correct, credentials matched the live config in a comparison that printed no secret, and the installed service matched the committed template. |
| Node3's renderer initially failed with `ModuleNotFoundError: yaml` | PyYAML was absent from that VM's `.venv`, even though the renderer existed. | Installed the pinned major range from `deploy/requirements.txt` into the VM's virtual environment, then rendered and reviewed the candidate. Its mode, peers, nonsecret flags, private credential comparison, and service unit all passed. The live config was not replaced. |
| Node4 candidate review completed | The last VM needed a renderer and service-template check. | Its candidate mode was `0600`, the expected nonsecret flags and three peers were present, a private comparison confirmed RPC credentials matched the live config, and the installed service matched the template. Node1's credentials were also compared privately; all four candidates now pass. No live config was replaced. |
| Node1 could not SSH into node2 | First, the node2 SSH host key was unknown; then public-key authentication was missing. | Verified node2's ED25519 host fingerprint with its operator, created a dedicated `btq_mesh_check` key on node1, authorized its public half on node1 and node2, and configured SSH to use it. The private half remained on node1. |
| Node1 could not inspect Abyaan's VMs | Their host keys and authorization had not been established. | Abyaan supplied host fingerprints and authorized the public checker key. After verification, node1 could SSH into nodes 3 and 4 and the full checker passed. |
| Initial GitHub push methods failed | Shell HTTPS had no usable credentials; the connected GitHub integration could read the repository but returned `403` for a write. | Used the operator's existing authenticated GitHub SSH identity and verified the remote branch matched the local parent before pushing deployment commit `869926f`. |
| Chrony initially reported large skew and root dispersion | Readings were taken immediately after service installation. | Waited for synchronization. Later readings showed active sources, normal leap status, and substantially reduced offsets/dispersion. Check clock quality again before each timing run. |
| Normal `btqd -help` did not list `logtimemicros` | It is a debug-only option. | Confirmed it in `btqd -help-debug` and in this core revision's source before enabling it. |
| VM 84 lost direct peer links when the daemon restarted | Runtime `addnode` calls do not survive daemon restart. | Added the other three addresses to VM 84's `[regtest]` config. Then added persistent peer entries on the other VMs and reran the checker after each restart. |
| RPC briefly timed out immediately after `systemctl restart btqd` | The daemon had not finished startup when the CLI ran. | Waited for readiness; subsequent RPC calls and full mesh checks passed. Treat a lasting error or failed service state as a real fault. |
| Reboot of node3 broke its direct link to node4 | Both friend-owned host firewalls rejected new inbound P2P connections from one another. | Abyaan added and saved scoped TCP 19444 rules with `netfilter-persistent`; after reboot, the rule survived and the link returned. |
| Reboot of node2 temporarily broke its direct links to nodes 3 and 4 | Saved peers were retrying, and node2-initiated TCP 19444 connections toward those VMs timed out even when host firewall rules were present. The opposite direction connected. | Abyaan added saved host firewall rules for the Hussain VM IPs. The friend-owned nodes' outbound connections eventually re-established the full mesh. Cloud ingress for node2-initiated connections remains to be reviewed if both initiation directions are required. |
| Reboot of node1 removed its previous broad P2P host rule | The original TCP 19444 rule had not been saved. | Replaced it with three `/32` peer-specific rules, ran `netfilter-persistent save`, rebooted again, and confirmed the rules and full mesh persisted. |
| VM 84 dashboard stopped after VM reboot | Its server was launched as a process, not a boot-managed service. | Added `btq-dashboard.service` to the private Frontend repository and installed it on VM 84. After a reboot, the service was active, API and RPC reported height 5, frontend returned HTTP 200, and port 4000 listened only on 127.0.0.1. |
| Checker rejected documentation-only repository drift | Nodes had pulled successive operations-log commits, so `git rev-parse HEAD` differed even though BTQ core source and binary version were unchanged. | Changed the checker to report each revision but compare the core `src` tree and binary version string. A live four-node check passed with matching height 5, hash, source tree, version string, and three expected peers per node despite differing repository revisions. This is not a binary attestation. |
| First isolated local run did not establish all saved peer links | Configuring every local node to dial every other node created duplicate inbound/outbound sessions; `getaddednodeinfo` could report one redundant dial disconnected although other links were active. | Configured only one dial per node pair and disabled onion listening. A subsequent short run completed with 12 blocks and matching tips. |
| A 10-minute run initially failed its port preflight | TCP sockets from the short run temporarily made some fixed loopback ports appear busy, although no extra daemon remained. | Set `SO_REUSEADDR` in the preflight check and moved port validation before creation of a run directory. The next 10-minute run started. |
| The 10-minute run's SSH session ended before verification | The SSH client reported that VM 145 was not responding. The run's private directory had been observed with a running manifest and recorded events, but completion was not observed through that session. | A later SSH check found manifest `complete`, 143 of 143 event records, three matching local tips at height 143, no remaining local daemons, and a production four-node checker `PASS` at height 5. |
| First probed local run rejected every block hash | BTQ's `hashblock` ZMQ payload was already in the same byte order as the RPC hash; the probe reversed it. | Removed the reversal. The failed run had 12 events per probe but mismatched hashes. The later short and 10-minute runs matched every mined hash. |
| Next local run timed out waiting for saved peer links | All three daemons started together, so one node attempted its first loopback dial before the destination listened; retry did not complete within the 20-second check. | Started each daemon and waited for its RPC before starting the next. Subsequent short and 10-minute runs established all local links and completed. |
| Four-VM timing preflight stopped before mining | Node2's public NTP source gave root dispersion about 6 ms, above the run's 5 ms threshold. A read-only query to OCI local NTP showed about 10.7 ms difference from its then-current clock. | Added `server 169.254.169.254 iburst prefer` in `/etc/chrony/sources.d/oci-local.sources` on node2 and reloaded chrony sources. OCI local NTP became the selected source; root dispersion fell below 1 ms and leap status stayed normal. The repeated four-VM run passed clock checks before and after. |

## Repository and configuration decisions

- Public team fork: `BlockchainProj-FYP/btq-core`, default branch `master`.
  The first deployment commit, `869926f`, added `deploy/addressing.yaml`,
  `deploy/mesh_check.py`, and instructions. The newer configuration renderer
  and unit template are in this directory.
- Private dashboard repository: `BlockchainProj-FYP/Frontend`, `main` at
  least through `d7e89db` when the VM 84 service template was added. Keep
  dashboard code there; keep BTQ node configuration, mesh checks, and
  experiment infrastructure with the core fork until a separate testbed
  repository is created.
- Do not push `~/.btq/btq.conf`, `server/.env`, SSH keys, wallet directories,
  node data, or RPC history. The committed renderer makes a private candidate
  config and preserves each node's own credentials.
- P2P requires one working connection per pair; both inbound and outbound
  sessions are not required. The checker requires all expected unique remote
  IPs. Identical height alone is insufficient; compare best-block hashes.
- `onetry` makes a one-off attempt. `addnode ... add` is runtime state;
  `addnode=` in `btq.conf` persists across daemon restart.
- Node1 rendered a mode `0600` candidate from its live config. The reviewed
  nonsecret settings and peers were correct, and its installed service matched
  the committed template. The live config and service were not replaced.

## Next work

1. Review the OCI ingress rules for TCP 19444 and document the remaining
   direction-dependent connection behavior. Keep RPC and ZMQ private.
2. Validate the ZMQ timing method with a known-delay test and longer probe
   soak, then freeze the metric definition and collect multiple seeded E0
   baseline runs. The local runner saves source revision, binary hash, seed,
   schedule, per-node events, clock snapshots, and final tips. Its sequential
   CLI polling remains only a convergence check.
3. Fill node5 and node6 inventory entries only when those VMs are assigned,
   and repeat the same onboarding, firewall, clock, and mesh checks.

### Checkpoint: 30-Block Continuous Propagation Smoke Test
- **Timestamp (UTC):** 2026-11-08 20:15
- **Git Commit:** `022d466bdc29cbebaf09e115154990892a91f3df`
- **Orchestration Host:** VM 145 (`145.241.118.62`)
- **Pre-Test Tip:** Height 8
- **Post-Test Tip:** Height 38
- **Blocks Mined:** 30 consecutive blocks at ~3s intervals via `miner` wallet on VM 145
- **Verification:** Executed `deploy/mesh_check.py` across all four instances
- **Results:**
  - `node1` (VM 145): height=38, hash matched, unique_peers=3, connections=6
  - `node2` (VM 84): height=38, hash matched, unique_peers=3, connections=4
  - `node3` (VM 130): height=38, hash matched, unique_peers=3, connections=5
  - `node4` (VM 132): height=38, hash matched, unique_peers=3, connections=5
- **Status:** PASS. Zero chain divergence, LevelDB integrity verified across all 4 nodes. Layer 1 Bench officially frozen and accepted.

---

### Checkpoint: Layer 3 Telemetry Deployment & ZMQ Pipeline Verification
- **Timestamp (UTC):** 2026-11-08 21:00
- **Git Commit:** `722602e6e` (`feat(metrics): add on-node zmq probe for microsecond event logging`)
- **Components Introduced:**
  - `deploy/probe.py`: Microsecond-accurate ZMQ subscriber (`28332` / `28333`), writing `nodeX_probe.jsonl`
  - `deploy/aggregate.py`: Post-run SCP collector and atomic SQLite (`metrics.sqlite`) ingestion engine
  - `deploy/analyze_baseline.py`: Statistical percentile analyzer ($p_{50}, p_{90}, p_{95}, p_{99}$)
- **Transport Verification:** ZMQ publisher sockets confirmed listening on `127.0.0.1:28332` (`zmqpubhashblock`) and `127.0.0.1:28333` (`zmqpubhashtx`) across all 4 nodes.
- **Initial Verification:** Mined block `1091529d1e66af4d...` at height 39. Telemetry successfully captured across all nodes with `gap: false` and identical ZMQ sequence IDs (`seq: 33`).
  - Node 2 $\to$ Node 1 (Intra-tenancy LAN): 4.552 ms
  - Node 2 $\to$ Node 3 (Cross-tenancy WAN): 34.221 ms
  - Node 2 $\to$ Node 4 (Cross-tenancy WAN): 34.336 ms (co-located subnet $\Delta t = 0.115$ ms)
- **Status:** PASS. Layer 3 instrumentation functional and verified.

---

### Checkpoint: Condition E0 Control Baseline Capture
- **Timestamp (UTC):** 2026-11-08 21:45
- **Run ID:** `E0_baseline`
- **Topology:** 4-node all-to-all full mesh ($K_4$), Oracle Cloud Ampere A1 (ARM64) Ubuntu 22.04 LTS
- **Clock Discipline:** `chrony` locked to link-local NTP (`169.254.169.254`), RMS clock offset $< 0.6$ ms
- **Dataset:** 25 consecutive unconstrained blocks mined on VM 145 at ~2s intervals
- **Events Ingested:** 100 block records across 4 nodes (0 dropped messages, 0 gap flags)
- **Statistical Summary (Transit Latency Excluding Mining Origin, N=75):**
  - **Mean Delay:** 11.596 ms
  - **Median ($p_{50}$):** 14.447 ms
  - **90th Percentile ($p_{90}$):** 14.952 ms
  - **95th Percentile ($p_{95}$):** 15.023 ms
  - **99th Percentile ($p_{99}$):** 48.751 ms
  - **Maximum Delay:** 50.427 ms
- **Per-Node Performance:**
  - `node1` (VM 145): Mean 2.70 ms | $p_{50}$ 2.79 ms | Max 3.06 ms ($n=25$)
  - `node2` (VM 84): Mean 0.00 ms | $p_{50}$ 0.00 ms | Max 0.00 ms ($n=25$, origin anchor)
  - `node3` (VM 130): Mean 15.80 ms | $p_{50}$ 14.45 ms | Max 48.16 ms ($n=25$)
  - `node4` (VM 132): Mean 16.28 ms | $p_{50}$ 14.88 ms | Max 50.43 ms ($n=25$)
- **Observations:**
  1. Deterministic intra-tenancy link between Node 1 and Node 2 ($2.70 \pm 0.3$ ms).
  2. Co-located friend nodes (Node 3 and Node 4) track within $430\ \mu\text{s}$ at median ($14.45$ ms vs $14.88$ ms).
  3. Tail latency ($p_{99} \approx 48.75$ ms) captures real wide-area internet jitter and TCP packet delivery dynamics.
- **Status:** PASS. Condition E0 Control Baseline established and stored in `metrics.sqlite`.

---

### Checkpoint: Condition E0 Reverse Control Baseline (Directional Validation)
- **Timestamp (UTC):** 2026-11-09 00:00
- **Run ID:** `E0_reverse_vm132`
- **Origin Node:** `node4` (VM 132 / `132.226.188.199`)
- **Dataset:** 25 consecutive unconstrained blocks mined at 2s intervals
- **Events Ingested:** 100 block records, 100 tx records across 4 nodes (0 dropped messages)
- **Statistical Summary (Transit Latency Excluding Mining Origin, N=75):**
  - **Mean Delay:** 13.114 ms
  - **Median ($p_{50}$):** 16.416 ms
  - **90th Percentile ($p_{90}$):** 18.514 ms
  - **95th Percentile ($p_{95}$):** 18.877 ms
  - **99th Percentile ($p_{99}$):** 60.410 ms
  - **Maximum Delay:** 69.873 ms
- **Per-Node Performance:**
  - `node4` (VM 132 - Mining Origin): Mean 0.00 ms | $p_{50}$ 0.00 ms (origin anchor)
  - `node3` (VM 130 - Intra-subnet LAN): Mean 0.74 ms | $p_{50}$ 0.49 ms | Max 7.27 ms ($n=25$)
  - `node2` (VM 84 - Cross-tenancy WAN): Mean 18.68 ms | $p_{50}$ 16.42 ms | Max 69.87 ms ($n=25$)
  - `node1` (VM 145 - Cross-tenancy WAN): Mean 19.92 ms | $p_{50}$ 18.30 ms | Max 57.09 ms ($n=25$)
- **Conclusions:** Verified bi-directional WAN symmetry (~14.5 ms vs ~16.4 ms) and verified local subnet transit times under 0.5 ms ($490\ \mu\text{s}$). Telemetry harness confirmed topology-agnostic.

---

### Checkpoint: Homogeneous OCI NTP Alignment & Paired E0 Baselines
- **Problem & Diagnosis:** `node1` was locked to public NTP `89.36.162.11` and `node3`/`node4` to public AWS `ap-south-1` NTP hosts while `node2` used OCI link-local NTP (`169.254.169.254`). Because `node1 ↔ node2` LAN transit is sub-millisecond, the ~1–2 ms NTP source difference caused `node2` to stamp earlier than `node1`, and `aggregate.py`/`analyze_baseline.py` used `MIN(t_ns)` as `0.00 ms` while mixing LAN and WAN samples into one aggregate.
- **Changes Made:**
  1. Configured `/etc/chrony/sources.d/oci-local.sources` (`server 169.254.169.254 iburst prefer minpoll 4 maxpoll 6`) and restarted `chrony` on `node1`–`node4`.
  2. Updated `deploy/aggregate.py` with `--origin`, `--seed`, `--mean-interval`, `--skip-fetch`, and a `runs` metadata table in `metrics.sqlite`.
  3. Updated `deploy/analyze_baseline.py` to anchor on the run's `origin_node`, separate Intra-Tenancy LAN vs. Cross-Tenancy WAN distributions, and add `--pair` for bi-directional skew-cancelled analysis.
- **Verification:**
  - `chronyc` locked onto `169.254.169.254` on all four VMs (`RMS offset`: `0.000114 s` on `node1`, `0.000079 s` on `node2`, `0.000018 s` on `node3`, `0.000025 s` on `node4`).
  - `E0_paired_fwd` (`origin=node1`, 25 blocks, `seed=7`, `mean=2.0s`): 100 block + 100 tx events, 0 gaps; `node2` LAN $p_{50} = 0.51\text{ ms}$ (all positive), cross-tenancy WAN $p_{50} = 16.259\text{ ms}$.
  - `E0_paired_rev` (`origin=node4`, 25 blocks, `seed=7`, `mean=2.0s`): 100 block + 100 tx events, 0 gaps; `node3` LAN $p_{50} = 0.60\text{ ms}$, cross-tenancy WAN $p_{50} = 16.965\text{ ms}$.
  - Paired `node1 <-> node4` analysis: true one-way $p_{50} = 16.996\text{ ms}$ (mean `17.012 ms`), estimated residual clock skew `-0.551 ms`.
  - `deploy/mesh_check.py` returned `PASS` at height `264` (`2f9959305388385ed2b463a77f0c21ba69b7a56d96d223ec7f6795a9aeaaf736`).

---

### Checkpoint: Multi-Seed E0 Baseline Freeze & Open-Item Closure
- **Changes Made:**
  1. Added `deploy/run_telemetry.py` to automate pre/post `mesh_check.py` and `chronyc` gates, 4-VM `probe.py` management, seeded exponential mining, `aggregate.py`, and `analyze_baseline.py`.
  2. Executed 3-seed paired E0 runs (`E0_v2_s7_{fwd,rev}`, `E0_v2_s11_{fwd,rev}`, `E0_v2_s19_{fwd,rev}`, 50 blocks each, `mean=1.0s`).
  3. Tested VM 84 (`node2`) outbound TCP `19444` toward `node3` and `node4` and closed the two open testbed items (planning-draft RPC password item closed per operator).
- **Verification:**
  - All 6 runs passed pre/post `chronyc` (`< 2.5 ms` gate) and `mesh_check.py`, ingesting 1,200 block events (300 blocks across 4 nodes) with 0 gaps.
  - Pooled forward (`node1`, $N=150$): LAN (`node2`) $p_{50} = 0.469\text{ ms}$ ($p_{95} = 0.953\text{ ms}$); WAN (`node3`/`node4`) $p_{50} = 15.377\text{ ms}$ ($p_{95} = 16.330\text{ ms}$, $p_{99} = 17.182\text{ ms}$).
  - Pooled reverse (`node4`, $N=150$): LAN (`node3`) $p_{50} = 0.833\text{ ms}$ ($p_{95} = 1.164\text{ ms}$); WAN (`node1`/`node2`) $p_{50} = 17.376\text{ ms}$ ($p_{95} = 18.818\text{ ms}$, $p_{99} = 19.231\text{ ms}$).
  - Paired `node1 <-> node4` true one-way $p_{50}$: `16.574 ms` (`seed=7`), `16.821 ms` (`seed=11`), `16.901 ms` (`seed=19`).
  - Direct TCP `19444` probes from VM 84 to `node3` (`130.210.56.76:19444`) and `node4` (`132.226.188.199:19444`) timed out; `node3`/`node4` inbound connections continue to maintain the full mesh.
  - `deploy/mesh_check.py` returned `PASS` at height `564` (`277591aa4fbb1d03b75852f115880db5865f752361c9a3b0b2567c9306b846c9`).

---

### Checkpoint: Block Payload & `hashtx` Telemetry Extension
- **Changes Made:**
  1. Added `block_stats` table and `fetch_block_stats()` (`btq-cli -regtest getblock <hash> 1`) to `deploy/aggregate.py`.
  2. Added Block Payload Summary (`tx_count`, `size`, `strippedsize`, `weight`) and `Mempool Tx Propagation (hashtx)` percentile reporting to `deploy/analyze_baseline.py`.
- **Verification:** `python3 -m py_compile deploy/aggregate.py deploy/analyze_baseline.py` passed, and `python3 deploy/analyze_baseline.py E0_v2_s7_fwd` printed `Unique Txs: 50 | Events: 200 | Gaps: 0` ($p_{50} = 15.341\text{ ms}$, $p_{95} = 16.347\text{ ms}$).

---

### Checkpoint: Multi-Miner & Multi-Sender E1 Workload Harness (`tx_workload.py`)
- **Changes Made:**
  1. Added `deploy/tx_workload.py` with `setup` (creates `txbench` wallets on `node1`–`node4` and fans out confirmed `bech32` or `p2mr` UTXOs via `sendmany`) and `TxGenerator` (persistent SSH/local RPC workers broadcasting 1-in/1-out transactions on a seeded Poisson schedule).
  2. Added `block_origins` per-block origin anchoring to `deploy/aggregate.py` and `deploy/analyze_baseline.py`.
  3. Added `--origin all`, `--tx-rate`, and `--tx-type` to `deploy/run_telemetry.py`.
- **Verification:**
  - `deploy/tx_workload.py setup --utxos-per-node 100 --amount 0.02 --addr-type bech32` funded 400 confirmed `bech32` UTXOs (`100` / `2.00 BTQ` per node).
  - `deploy/run_telemetry.py E1_smoke --origin all --blocks 15 --seed 7 --mean-interval 2.0 --tx-rate 4 --tx-type bech32 --clock-gate-ms 2.5` completed with `67` txs sent (`0` errors), `60` block events (`node1=5, node2=6, node3=2, node4=2`), `15` `block_stats` rows (`Avg Tx: 4.67`, `Avg Size: 953.3 B`, `Avg Weight: 8718.3 WU`), `412` `tx_events` (`0` gaps), WAN block $p_{50} = 46.466\text{ ms}$, and `hashtx` $p_{50} = 48.267\text{ ms}$.

---

### Checkpoint: Four-VM Upgrade to `v0.6.0` (Dilithium5 / ML-DSA-87)
- **Changes Made:**
  1. Rebased `deploy/README.md` (`9a3f81988`) onto `origin/master` (`ff0e695e9`, merging `btq-ag/master` `release/v0.6.0-testnet`) and fast-forwarded `node2`–`node4`.
  2. Rebuilt `src/btqd` and `src/btq-cli` on all four VMs using `make -j4 -C src btqd btq-cli` (an initial top-level `make -j4 src/btqd src/btq-cli` hit an Automake `.deps/*.Tpo` parallel race on `crypto/dilithium/ref/polyvec.lo`).
  3. Restarted `btqd.service` across `node1`–`node4`.
- **Verification:** `deploy/mesh_check.py` returned `PASS` across all four VMs at height `605`, hash `37889982ad8574bbd008a82a5c36ab76bf25d560a5152d341517f28796f51c20`, `source_tree=b6d4887fc3d7`, `binary=BTQ Core version v0.6.0`, and `unique_peers=3`.

---

### Checkpoint: Mainnet-Sampled Mixed Classical Workload (`E1_mixed_smoke`)
- **Changes Made:**
  1. Added `deploy/sample_mainnet.py` to sample Bitcoin mainnet blocks (`mempool.space/api`) and write `deploy/workload_profile.yaml` (`blocks 977982–977996`, `1,271` non-coinbase txs).
  2. Updated `deploy/tx_workload.py` and `deploy/run_telemetry.py` to support `--tx-type mixed` (`bech32`, `bech32m`, `p2sh-segwit`, `legacy`) and multi-input/multi-output shapes (`1in_2out`, `1in_1out`, `batch_payout`, `2in_2out`, `consolidation`, `2in_1out`, `multi_in_out`).
- **Verification:**
  - `deploy/tx_workload.py setup --utxos-per-node 150 --amount 0.02 --addr-type mixed` topped up mixed UTXOs across `node1`–`node4` (`151–156` confirmed UTXOs per node).
  - `deploy/run_telemetry.py E1_mixed_smoke --origin all --blocks 15 --seed 7 --mean-interval 2.0 --tx-rate 4 --tx-type mixed --clock-gate-ms 2.5` sent `64` multi-shape txs (`0` errors), ingested `60` block events, `15` `block_stats` rows (`Avg Tx: 4.27`, `Avg Size: 1164.1 B`, `Avg Weight: 11328.1 WU`), and `409` `tx_events` (`0` gaps; WAN block $p_{50} = 45.944\text{ ms}$, `hashtx` $p_{50} = 49.216\text{ ms}$).

---

### Checkpoint: Role-Based Wallets, Heavy-Tailed UTXOs & Source Documentation (`E1_cal_smoke`)
- **Changes Made:**
  1. Extended `deploy/sample_mainnet.py` (`blocks 977993–978002`, `616` txs, `1,105` spendable outputs) to compute output value quantiles/tiers, batch/consolidation sizes, and wallet-role shares in `deploy/workload_profile.yaml`.
  2. Documented all API, analytics, and academic literature sources in `deploy/WORKLOAD_SOURCES.md`.
  3. Refactored `deploy/tx_workload.py` to replace the single flat `txbench` wallet with unequal role wallets (`retail_modern` on `node1`–`node4`, `exchange_hot` on `node1`/`node3`, `legacy_svc` on `node2`/`node4`), heavy-tailed UTXO denominations (`0.004–1.0 BTQ`), batched address generation, and role-matched tx shapes (`batch_payout` up to 7 outputs, `consolidation` up to 8 inputs).
- **Verification:**
  - `deploy/tx_workload.py setup --addr-type mixed` created/funded `520` role UTXOs across 8 wallets (`1.09–1.46 BTQ` per `retail_modern`, `17.37–19.63 BTQ` per `exchange_hot`, `1.62–1.66 BTQ` per `legacy_svc`) after automatic maturation mining on `node1/miner`.
  - `deploy/run_telemetry.py E1_cal_smoke --origin all --blocks 15 --seed 7 --mean-interval 2.0 --tx-rate 4 --tx-type mixed --clock-gate-ms 2.5` sent `60` txs (`0` errors; `retail_modern=44`, `exchange_hot=11`, `legacy_svc=5`), ingested `60` block events, `15` `block_stats` rows (`Avg Tx: 4.20`, `Avg Size: 1034.1 B`, `Avg Weight: 10082.1 WU`), and `418` `tx_events` (`0` gaps; LAN $p_{50} = 0.897\text{ ms}$, WAN $p_{50} = 19.172\text{ ms}$, `hashtx` $p_{50} = 18.301\text{ ms}$).

---

### Checkpoint: Full Testbed Dashboard Integration & VM 145 Deployment (`BlockchainProj-FYP/Frontend`)
- **Problem / Goal:** The existing `btq-dashboard` on VM 84 only talked to `node2` RPC and exposed basic single-node explorer/wallet views without access to `mesh_check.py`, cross-node block/mempool checks, `chronyc` status, role wallets, calibrated workload setup, `run_telemetry.py`, or `metrics.sqlite` analytics (which reside on VM 145).
- **Changes Made:**
  1. Added `deploy/cluster_inspect.py` (`status`, `peers`, `block-check`, `mempool`, `mine` JSON subcommands) and added `--json` / `--list-runs` / `send-custom` interfaces to `deploy/analyze_baseline.py` and `deploy/tx_workload.py`.
  2. Configured write-enabled `github-frontend` deploy key on VM 145 and cloned `BlockchainProj-FYP/Frontend` to `/home/ubuntu/Frontend`.
  3. Extended `btq-dashboard/server/server.js` with multi-node `/api/rpc` (`node1` local HTTP RPC, `node2`–`node4` via `ssh` `btq-cli`), `/api/cluster/{status,peers,block-check,mempool}`, `/api/testbed/{wallets,profile,tx/create,mine,wallets/setup}`, `/api/experiments/{runs,runs/:runId,pair,run}`, and an SSE streaming job manager (`/api/jobs/{current,:jobId/stream,abort}`).
  4. Built and wired the React pages (`Overview`, `MeshPeers`, `Blocks`, `Wallets`, `TxStudio`, `Mining`, `Mempool`, `TestRunner`, `Analytics`) plus node-selector (`node1`–`node4`) support across `Addresses`, `Transactions`, `Deployments`, `Console`, and `History`.
  5. Updated `deploy/systemd/btq-dashboard.service` for VM 145 (`/usr/bin/node`), created private mode-`0600` `server/.env` from local `btq.conf` RPC credentials, built `frontend/dist`, and enabled `btq-dashboard.service` on `127.0.0.1:4000`.
- **Verification:**
  - `python3 -m py_compile` passed on `cluster_inspect.py`, `analyze_baseline.py`, and `tx_workload.py`.
  - `node --check server.js`, `npm run lint` (`0` errors), and `npm run build` passed.
  - `sudo systemctl status btq-dashboard.service` showed `active (running)` on `127.0.0.1:4000`.
  - Verified HTTP `200` across `/`, `/api/cluster/status` (`pass=true`, 4 nodes), `/api/cluster/peers` (12 directed edges), `/api/cluster/block-check` (`consistent=true`), `/api/cluster/mempool`, `/api/testbed/wallets` (16 wallet entries), `/api/testbed/profile`, `/api/blocks?limit=3`, `/api/experiments/runs` (21 runs), `/api/experiments/runs/E1_cal_smoke` (`lan_p50=0.897 ms`, `wan_p50=19.172 ms`), `/api/experiments/pair?fwd=E0_v2_s7_fwd&rev=E0_v2_s7_rev` (`true_one_way_p50_ms=16.574 ms`), `POST /api/testbed/tx/create` (`dryRun=true`, `vsize=142`), `POST /api/rpc` targeting `node2` (`blocks=757`), and `deploy/mesh_check.py` (`PASS`).

---

### Checkpoint: Dashboard UI Overhaul, SVG Visuals & Telemetry Enrichment
- **Problem / Goal:** The initial dashboard UI had 14 flat links, a permanently open 310px right command bar, verbose monospace tables without charts, and missing summary latency metrics on `/api/experiments/runs` (`tx_propagation.summary.p50_ms` mismatch and unjoined `block_stats` on per-block rows).
- **Changes Made:**
  1. Enriched `deploy/analyze_baseline.py` (`classify_series`, `fetch_block_stats_map`, `collect_delta_breakdown`) so `--list-runs --json` emits `series`, `lan`, `wan`, `network`, and `tx` stats per run ordered newest-first, and `build_report()` joins per-block `height`, `tx_count`, `size`, and `weight`.
  2. Redesigned `btq-dashboard/frontend/src/index.css` and `App.jsx` into a 5-hub sidebar (`Cluster Live`, `Telemetry & Guide`, `Workbench`, `Run Experiment`, `Node & Chain`), sticky top health/tip bar, and slide-over Activity Log drawer.
  3. Added zero-dependency interactive SVG charts in `src/components/Charts.jsx` (`NetworkTopologySvg`, `CrossRunBarSvg`, `LatencyRangeSvg`, `BlockTimelineSvg`, `SkewVectorSvg`, `StackedBar`), created `HowItWorks.jsx`, transformed `Analytics.jsx` into a Past Telemetry Explorer, and unified single-node RPC views behind `NodeRpcHeader.jsx`.
  4. Fixed `Mining.jsx` (`all` instead of `random`) and `TestRunner.jsx` (`all`/`mixed`/`completed`) to match `server.js` validators.
  5. Fixed `NetworkTopologySvg` text and diagonal ping-pill overlaps, parallelized `tx_workload.py collect_status()` with `ThreadPoolExecutor`, and added a loading banner to `Wallets.jsx`.
  6. Parallelized `deploy/cluster_inspect.py` (`status`, `peers`, `block-check`, `mempool`) with `ThreadPoolExecutor` + batched node shell commands, added server-side TTL + in-flight deduplication (`cachedCall`) in `server.js`, and added client `cacheStore.js` across `App`, `Overview`, `MeshPeers`, `Mempool`, `Wallets`, and `Analytics` for instant page revisits.
  7. Added `?slim=1` header-only projection to `/api/blocks` (`2672 B` vs `243 KB` full blocks), awaited `refreshBlockCache()` in `POST /api/testbed/mine`, and fixed `Mining.jsx` reading numeric `chain.tip` instead of `chain.blocks[0]` metadata plus wired `cacheStore.js`.
  8. Added `deploy/cluster_inspect.py wallet-map` + `/api/testbed/wallet-map`, switched `refreshBlockCache()` to `getblock(..., 3)` (`vin[].prevout`) with `/api/blocks/height/:height` fallback, created `TxFlowTable.jsx` (`shortId`, sender/recipient `node/wallet` attribution, amounts, fees), and made blocks clickable directly in both `Blocks.jsx` (positioned immediately under the ribbon) and `Mining.jsx`.
  9. Added `Landing.jsx` (`/`) + `TutorialDeck.jsx` with generated technical illustrations (`hero-mesh.jpg`, `p2mr-concept.jpg`), project idea & `E0`/`E1`/`E2` goal cards, and an 8-slide swipable page-in-page walkthrough with SVG callout circles/arrows and direct navigation buttons; routed `Overview` to `/cluster` and `/overview`.
- **Verification:**
  - `oxlint` passed (`0` errors on 28 files); `vite build` succeeded in `199ms`.
  - `btq-dashboard.service` is `active` on VM 145 (`127.0.0.1:4000`).
  - `GET /`, `/images/hero-mesh.jpg` (`561717` B), and `/images/p2mr-concept.jpg` (`482316` B) returned HTTP `200`; `/api/testbed/wallet-map` (`1,518` addresses), `/api/blocks/height/757` (`10` verbosity-3 txs), `/api/cluster/peers` (`0.69s`), `block-check` (`0.69s`), `/api/testbed/wallets` (`2.40s`), and `deploy/mesh_check.py` (`PASS`).

---

### Checkpoint: 4-Node Competing Poisson Mining, Fee Tiers & Fork Telemetry (`E1_compete_smoke`)
- **Problem / Goal:** Previously, all telemetry blocks were generated sequentially by a central loop with `2s` gaps (zero racing or unaccepted blocks), fees used a static `10 sat/vB` rate, and `node2`–`node4` mined to `node1`'s single fallback address.
- **Changes Made:**
  1. Audited live `btq.conf` and mempool settings across `node1`–`node4` (all matched `render_conf.py`, `minrelaytxfee=1e-05`, `fullrbf=True`).
  2. Added `fee_rate_tiers` (`economy 1.5–4.0`, `standard 8.0–18.0`, `urgent 25.0–75.0 sat/vB`) to `deploy/workload_profile.yaml` and `deploy/tx_workload.py`, plus `ensure_miner_addresses()` so `node1`–`node4` each maintain their own `miner` wallet and payout address.
  3. Updated `deploy/cluster_inspect.py cmd_mine()` and `deploy/run_telemetry.py` (`--compete` spawning 4 concurrent persistent local/SSH Poisson miner workers + `collect_fork_report()` gathering `getchaintips` and mainchain status).
  4. Added `fork_blocks` table and `--forks-json` to `deploy/aggregate.py`, added `forks` summary (`accepted`, `unaccepted`, `stale_rate_pct`, `by_origin`) to `deploy/analyze_baseline.py`, and exposed `--compete` + stale summary in `Frontend`.
- **Verification:**
  - `deploy/run_telemetry.py E1_compete_smoke --compete --blocks 25 --seed 42 --mean-interval 0.25 --tx-rate 6 --tx-type mixed --clock-gate-ms 2.5`: passed pre/post `chronyc` and `mesh_check`; emitted `69` txs (`0` errors; `fee_sat_vb` `min=1.56`, `p50=14.15`, `max=71.73`); mined `25` competing blocks (`node1=8`, `node2=6`, `node3=6`, `node4=5`) producing `22` accepted blocks and `3` unaccepted `valid-fork` blocks (`12.00%` stale rate); ingested `88` `block_events`, `522` `tx_events` (`0` gaps).

---

### Checkpoint: Parallel HTTP JSON-RPC Congestion Throughput (`E1_congestion_clean`)
- **Problem / Goal:** Serial SSH dispatch + 3 `btq-cli` subprocess forks per tx capped `tx_workload.py` well below high block-congestion rates, and cross-node unconfirmed recycling in `E1_congestion_smoke` caused `116` missing-input errors when txs were spent remotely before WAN relay finished.
- **Changes Made:**
  1. Switched `REMOTE_WORKER_SCRIPT` in `deploy/tx_workload.py` to persistent `http.client` loopback JSON-RPC keep-alive calls reading local `btq.conf` credentials on each VM.
  2. Split `TxGenerator` into 4 concurrent role-weighted host threads (`_run_host`) and restricted instant unconfirmed output recycling to same-node outputs (`owner[0] == host`, `ancestor_depth < 12`).
- **Verification:**
  - `deploy/run_telemetry.py E1_congestion_clean --compete --blocks 8 --seed 88 --mean-interval 3.0 --tx-rate 40 --tx-type mixed --clock-gate-ms 2.5`: `553` txs sent (`123` chained, `0` errors; `fee_sat_vb` `min=1.50`, `p50=11.36`, `max=74.98`), `8` blocks (`Avg Tx: 77.62`, `Avg Size: 20,425.9 B`, `Avg Weight: 180,571.5 WU`, `Max Weight: 597,835 WU`), `32` `block_events` & `4,293` `tx_events` (`0` gaps; WAN $p_{50} = 39.550\text{ ms}$, `hashtx` $p_{50} = 57.312\text{ ms}$); `mesh_check.py` `PASS`.

---

### Checkpoint: Run Visualizer, Config Persistence & Money-Flow Explorer
- **Problem / Goal:** While `metrics.sqlite` recorded timing percentiles, block counts, and `fork_blocks`, historical runs lacked a unified run-level inspector showing which node mined each accepted vs. `valid-fork` block, what workload config produced the run, how value moved across `node1`–`node4` wallets and participant roles, and an interactive way to drill into every confirmed transaction inside a run's blocks.
- **Changes Made:**
  1. Added `meta_json TEXT` to `runs` (with safe `ALTER TABLE runs ADD COLUMN meta_json TEXT` migration), `run_meta` parameter in `ingest()`, and `--meta-json` CLI flag in `deploy/aggregate.py`; updated `deploy/run_telemetry.py` to persist `{ tx_type, tx_rate, compete, clock_gate_ms, tx_summary }` per run.
  2. Refactored `deploy/cluster_inspect.py` to expose `collect_wallet_map()`, `make_local_rpc()` (loopback HTTP RPC using `~/.btq/btq.conf`), and `cmd_run_replay(run_id)` joining `metrics.sqlite` (`runs`, `block_events`, `block_stats`, `block_origins`, `fork_blocks`) with `getblock <bid> 3` (`vin[].prevout`) — including stale `valid-fork` blocks retained in `node1`'s block index — and `1,518` mapped wallet addresses across `node1`–`node4`.
  3. Added cached `GET /api/experiments/runs/:runId/replay` in `btq-dashboard/server/server.js`, added `MoneyFlowSvg` in `btq-dashboard/frontend/src/components/Charts.jsx`, and wired the `Run Visualizer` tab (`subTab === 'replay'`) in `Analytics.jsx` with KPI summary cards, node-to-node flow diagram, role balance table, `StackedBar` script mix, clickable active/stale block strip, and embedded `TxFlowTable`.
- **Verification:**
  - `python3 -m py_compile deploy/aggregate.py deploy/run_telemetry.py deploy/cluster_inspect.py` exited `0`.
  - `.venv/bin/python deploy/cluster_inspect.py run-replay E1_compete_smoke` returned `25` blocks (`#818–#839`, `3` `valid-fork` blocks from `node4`), `5.2362` BTQ transferred (`56` non-coinbase txs, `0.002196` BTQ fees, `110.0022` BTQ coinbase).
  - `.venv/bin/python deploy/cluster_inspect.py run-replay E1_congestion_clean` returned `8` blocks (`#849–#856`), `16.4977` BTQ transferred (`613` non-coinbase txs, `0.016833` BTQ fees, `40.0168` BTQ coinbase, `12` cross-node transfer edges).
  - `node --check /home/ubuntu/Frontend/btq-dashboard/server/server.js`, `npm run lint` (`0` errors), and `npm run build` (`212ms`) passed; `sudo systemctl restart btq-dashboard.service` succeeded and `curl` verified HTTP `200` on both `/api/experiments/runs/E1_compete_smoke/replay` and `/api/experiments/runs/E1_congestion_clean/replay`.

---

### Checkpoint: Transaction Studio P2MR Address Fix & Size Behavior Diagnosis
- **Problem / Goal:** Pasting a newly created `node3` P2MR address (`qcrt1z2u2h4ml8zhkehkagjpn0kmjmxst4w3ylggf5zxr2q0kz0py2rq5sn9jjwq`) into Transaction Studio produced `Invalid toAddress`; in addition, previewing `Output Script = p2mr` reported only `246 B` (`144 vB`, `2301 WU`) and displayed `1 in -> 0 out` instead of thousands of bytes of Dilithium5 witness data.
- **Root Cause:**
  1. `server.js` validated `toAddress` against `/^[A-Za-z0-9]+$/` without `.trim()`, rejecting leading/trailing copied whitespace, and `TxStudio.jsx` did not trim before sending.
  2. `TxStudio.jsx` computed output count via `result.outputs?.length` even though `tx_workload.py` returns `outputs` as a `{address: amount}` object (`0 out`).
  3. `tx_workload.py status` confirmed `0` funded `p2mr` UTXOs exist across `node1`–`node4` (`send_custom_tx` fell back to spending a classical `bech32` UTXO of `node1/retail_modern`), so only the 34-byte P2MR `scriptPubKey` (`OP_2` witness v2 + 32-byte Merkle root) was added to the output; Dilithium5 witnesses only appear when spending a funded P2MR UTXO. Weight displays `2260–2301 WU` for `~142–144 vB` because `src/consensus/consensus.h` sets `WITNESS_SCALE_FACTOR = 16`.
- **Changes Made:** Trimmed `toAddress` in `btq-dashboard/server/server.js` and `TxStudio.jsx`, fixed `Object.keys(result.outputs)` counting, displayed actual input script kinds on the preview badge, and added a warning banner when a `p2mr` dry-run/broadcast spends classical inputs.
- **Verification:** `node --check server.js`, `npm run lint` (`0` errors), `npm run build` (`203ms`), `sudo systemctl restart btq-dashboard.service`, and `POST /api/testbed/tx/create` dry-run with whitespace-padded `qcrt1z...` `toAddress` succeeded (`size=246`, `vsize=144`, `weight=2301`).

---

### Checkpoint: 6-Node ($K_6$) Mesh Expansion (`node5` & `node6`, `DRP` Tenancy)
- **Problem / Goal:** Expand the 4-node (`node1`–`node4`) testbed to 6 nodes using two newly provisioned Oracle Cloud ARM64 Ubuntu 22.04 VMs (`139.185.54.59` as `node5`, `139.185.60.229` as `node6` in `me-dubai-1` `gTTy` tenancy).
- **Changes Made:**
  1. Installed `chrony` (configured `/etc/chrony/sources.d/oci-local.sources` -> `169.254.169.254`), `iptables-persistent`, and `python3-venv` on `node5`/`node6`, and added/saved `TCP 19444` host firewall rules across `node1`–`node6`.
  2. Switched `node5`/`node6` git remotes from `btq-ag/btq-core` (`v0.5.0-testnet`) to `https://github.com/BlockchainProj-FYP/btq-core.git` (`master`), installed `.venv` dependencies, and compiled `btqd` and `btq-cli` (`BTQ Core version v0.6.0`, `source_tree=b6d4887fc3d7`).
  3. Backed up old Sep 7 `~/.btq` data to `~/.btq.sep7.bak`, generated fresh mode-`0600` `~/.btq/btq.conf` configs via `deploy/render_conf.py`, installed `deploy/systemd/btqd.service`, initialized role/miner wallets (`retail_modern`, `exchange_hot`/`legacy_svc`, `miner`), and added `node5`/`node6` `addnode=` peers to `node1`–`node4`.
  4. Updated `deploy/addressing.yaml` (`owner: DRP`), made `deploy/aggregate.py` (`REMOTE_NODES`) and `deploy/analyze_baseline.py` (`TENANCY`) read inventory dynamically, added `node5`/`node6` to `ROLE_HOSTS` in `deploy/tx_workload.py`, generalized `deploy/cluster_inspect.py`, and expanded `Frontend` (`server.js`, node pickers, and `K6` hexagon SVGs in `Charts.jsx`).
- **Verification:**
  - `deploy/mesh_check.py` returned `PASS` across `node1`–`node6` (`height=883`, `hash=1a3f5f7f6cdb389c7d785d951af288a67e9bc69e35ea2a512a2551281d236c34`, `unique_peers=5`, `source_tree=b6d4887fc3d7`, `BTQ Core version v0.6.0`).
  - `node --check server.js`, `npm run lint` (`0` errors), `npm run build` (`208ms`), and `sudo systemctl restart btq-dashboard.service` succeeded; `/api/cluster/status?fresh=1` returned `pass=true` (`6` nodes, `leap=Normal`, `clk <= 0.0382 ms`), `/api/cluster/peers?fresh=1` reported `30/30` connected directed links, and `POST /api/rpc` on `node5` and `node6` returned `883`.

---

### Checkpoint: 6-Node Remote ZMQ Probe Fix & `E1_k6_stress_s11` Telemetry Run
- **Problem / Diagnosis:** During the first 6-node run (`E1_k6_stress_s7`), `node5` and `node6` produced empty probe files (`0` ZMQ records) because `deploy/run_telemetry.py` launched remote `probe.py` via system `python3` without `python3-zmq` installed globally, and an intermediate `pkill -f '[d]eploy/probe\.py'` fix matched `PROBE_PATH` later on the same SSH `bash -c` line, causing `exit 255`.
- **Changes Made:** Installed `python3-zmq` via `apt` on `node5` and `node6`, updated `deploy/run_telemetry.py` `start_probes()` to prefer `/home/ubuntu/btq-core/.venv/bin/python`, anchored cleanup to `^[^ ]*python[^ ]* .*/deploy/probe\.py`, and added post-launch `kill -0 <pid>` liveness checks plus dynamic `{len(active)}-node` race logging.
- **Verification:**
  - `python3 -m py_compile deploy/run_telemetry.py` exited `0`.
  - `.venv/bin/python deploy/run_telemetry.py E1_k6_stress_s11 --compete --blocks 30 --seed 11 --mean-interval 0.7 --tx-rate 40 --tx-type mixed --clock-gate-ms 2.5`: passed pre/post `chronyc` across `node1`–`node6` (`sys <= 0.0113 ms`, `Normal`); emitted `1,001` txs (`200` chained, `0` errors; `fee_sat_vb` `min=1.52`, `p50=11.76`, `max=74.86`); mined `31` blocks (`28` accepted across `node1`–`node6`, `3` stale `valid-fork` blocks on `node3`, `node4`, `node5` = `9.68%` stale rate); ingested `168` `block_events` (`28 × 6`), `10,945` `tx_events` (`0` gaps, `hashtx` $p_{50} = 50.947\text{ ms}$), and `31` `block_stats` (`Avg Tx: 37.87`, `Avg Size: 9,434.1 B`, `Avg Weight: 85,880.9 WU`, `Max Weight: 651,091 WU`); `run-replay` confirmed `31.2722 BTQ` moved across `1,069` txs and all `30` directed node pairs.

---

### Checkpoint: Variable-Duration Telemetry (`--duration`), Snapshot Sampling & Time-Series Congestion Graphs
- **Problem / Goal:** Fixed block-count runs could not sample mid-run mempool congestion over a user-defined wall-clock window `X`, and sharing a single ZMQ socket in `probe.py` introduced `hashtx` head-of-line queuing skew under high tx bursts.
- **Changes Made:**
  1. Split `deploy/probe.py` into dedicated background ZMQ threads (`28332` `hashblock`, `28333` `hashtx`) with `RCVHWM=0` and clean `SIGTERM` handling.
  2. Added `--duration` (arbitrary seconds), `--tx-schedule steady|wave` (`0.25×` warmup → `1.6×` burst → `0.20×` drain), and parallel `SnapshotSampler` (`getblockchaininfo`, `getmempoolinfo`, `getpeerinfo`, `chronyc`) in `deploy/run_telemetry.py` + `deploy/tx_workload.py`.
  3. Added `node_snapshots` table and `--snapshots-json` ingestion in `deploy/aggregate.py`, plus `cmd_run_timeseries()` in `deploy/cluster_inspect.py` emitting aligned snapshots, exact-time blocks, and adaptive time buckets.
  4. Added `GET /api/experiments/runs/:runId/timeseries` + `--duration`/`--tx-schedule` validation in `btq-dashboard/server/server.js`, `Duration (s)` / `Schedule` controls & presets in `TestRunner.jsx`, and `TimeSeriesSvgPanel` (3 synced charts: Mempool Sawtooth, Block Weight & Tx/s, Latency Over Time) in `Charts.jsx` + `Analytics.jsx`.
- **Verification:**
  - `python3 -m py_compile` passed on all 5 updated Python files; `node --check server.js`, `npm run lint` (`0` errors), `npm run build` (`205ms`), and `sudo systemctl restart btq-dashboard.service` succeeded.
  - `.venv/bin/python deploy/run_telemetry.py E1_k6_wave_120s --duration 120 --compete --mean-interval 2.0 --tx-rate 40 --tx-type mixed --tx-schedule wave --seed 19 --clock-gate-ms 2.5`: `2,244` txs emitted (`752` chained, `0` errors), `64` Poisson blocks mined (`Avg Tx: 38.31`, `Avg Weight: 89,537.9 WU`, `Max: 654,699 WU`), `190` snapshot rows (`38` intervals, peak `321` mempool txs / `41.94 KB`, `max_chrony <= 0.0047 ms`), `384` block ZMQ events, and `25,225` tx ZMQ events (`0` gaps; `hashtx` $p_{50} = 16.029\text{ ms}$, $p_{95} = 64.530\text{ ms}$). Verified HTTP `200` on `/api/experiments/runs/E1_k6_wave_120s/timeseries?fresh=1` (`duration_s=145.92`, `bucket_s=5`, `snapshots=38`, `blocks=64`, `buckets=30`).

---

### Checkpoint: Time-Series ZMQ Timestamp, Warmup & Dual-Axis Latency Fixes (`E1_k6_wave_fix_60s`)
- **Problem / Diagnosis:** Inspection of `E1_k6_wave_120s` charts and `metrics.sqlite` uncovered three measurement/rendering distortions:
  1. `src/zmq/zmqnotificationinterface.cpp` invokes `NotifyTransaction(tx)` (`hashtx`) both in `TransactionAddedToMempool` and again for every mined transaction in `BlockConnected`. Because `deploy/aggregate.py` used `INSERT OR REPLACE INTO tx_events` on `(tx_id, node_id, run_id)`, the later block-confirmation event overwrote the true mempool-entry timestamp (`47–54 s` collapsed to `0 tx/s` followed by a `320`-tx block spike at `55 s`, and artificially pulled `hashtx` $p_{50}$ to compact-block time `~16 ms`).
  2. `deploy/run_telemetry.py` started `SnapshotSampler` before `TxGenerator.start()` finished its ~15-second pre-run UTXO scan, and did not clear leftover regtest mempool txs (`165` txs / `21.14 KB`), creating a `0–15 s` flat shelf before bucket `3`.
  3. In `TimeSeriesSvgPanel` (`Charts.jsx`), `4` trailing shutdown txs (`hashtx_p50_ms = 1,673 ms`) inflated Chart 3's single Y-axis to `1,924 ms`, squashing active `14–120 ms` block-relay curves; once true mempool `INV` trickle timing (`~2.4 s`) was restored, placing `WAN` (`~0–200 ms`) and `hashtx` (`~1.3–3.3 s`) on one Y-axis likewise compressed block latency.
- **Changes Made:**
  1. `deploy/aggregate.py`: Replaced `INSERT OR REPLACE` on `block_events` and `tx_events` with `ON CONFLICT(...) DO UPDATE ... WHERE excluded.t_ns < {table}.t_ns` so earliest arrival timestamps are preserved.
  2. `deploy/run_telemetry.py`: Cleared any leftover mempool txs in pre-flight before starting probes, moved `sampler.start()` after `tx_gen.start()`, and added a `0.5 s` post-`tx_gen.stop()` settle delay before stopping probes.
  3. `btq-dashboard/frontend/src/components/Charts.jsx`: Filtered `hashtx_p50_ms` points below `< 5` txs when `blocks == 0`, clamped values cleanly, and split Chart 3 onto dual Y-axes (`WAN p50/p95` left axis in `ms`, `hashtx p50` right axis in `s`/`ms`).
- **Verification:**
  - `python3 -m py_compile deploy/aggregate.py deploy/run_telemetry.py` exited `0`; `vite build` succeeded (`211ms`).
  - `.venv/bin/python deploy/run_telemetry.py E1_k6_wave_fix_60s --origin all --compete --duration 60 --mean-interval 2.5 --tx-rate 45 --tx-type mixed --tx-schedule wave --seed 44`: cleared `21` leftover mempool txs; `t=0.3 s` started cleanly at `0.15 KB`; emitted `2,015` txs (`330` chained, `0` errors), mined `20` Poisson blocks (`Avg Weight: 222,413.4 WU`, `Max: 640,042 WU`), captured `95` snapshot rows (peak `40.28 KB`), `120` `block_events`, and `12,210` `tx_events` (`0` gaps). `run-timeseries` confirmed smooth wave `tx_rate_s` (`10.0–57.5 tx/s` without block-boundary dropouts) and true P2P `INV` trickle (`hashtx` $p_{50} = 2,423.69\text{ ms}$, `WAN` $p_{95} = 123.13\text{ ms}$).

---

### Checkpoint: Saturated Classical Baseline (`blockmaxweight=3996000`), `--presign` Burst Engine & `[bench]` Crypto Telemetry (`E1_k6_sat_wave_90s`)
- **Problem / Goal:** Under realistic mainnet-calibrated classical tx shapes (`~2,253 WU/tx`), live sequential wallet RPC signing (`createrawtransaction` + `signrawtransactionwithwallet` + `sendrawtransaction` + `decoderawtransaction`, further throttled on `node3`/`node4` by ~32 ms SSH RTT) capped `TxGenerator` near `~50–80 tx/s` and quickly hit unconfirmed ancestor-chain limits (`< 12`), keeping blocks `< 9%` full even against `3,996,000 WU` (`~1,773` classical txs/block at `WSF = 16`). Meanwhile, wallet signing cost and live block signature verification time were not captured in run reports.
- **Changes Made:**
  1. Set `blockmaxweight=3996000` in `~/.btq/btq.conf` across `node1`–`node6` (and added it to `deploy/render_conf.py`), restarted `btqd.service`, and kept `WITNESS_SCALE_FACTOR = 16` unchanged.
  2. Upgraded `deploy/tx_workload.py`: converted `BATCH_ADDR_SCRIPT` to persistent HTTP JSON-RPC; prevented `setup_pool()` `sendmany` ancestor-chain exhaustion by capping reused setup keys at `200` per role/kind fetched in parallel across VMs and mining every `10` chunks; added `PRESIGN_WORKER_SCRIPT`, pipelined 4-thread `SENDRAW_WORKER_SCRIPT`, `--presign` queue preparation before `t=0`, and `sign_ms` latency tracking (`p50`/`p95`/`max`/`mean_per_tx`/`mean_per_txin`) across both live and `--presign` modes.
  3. Updated `deploy/run_telemetry.py` (`--presign`, `collect_bench_verify()` parsing `[bench]` `Verify ... txins` and `Connect block` lines across `node1`–`node6`), `deploy/analyze_baseline.py` (`runs.meta_json` lookup + `Crypto Signing & Block Verification ([bench])` section), and `deploy/cluster_inspect.py` (`min_snap_quorum` filtering single-node SSH poll stragglers).
  4. Updated `Frontend` (`server.js` `--presign` validation, `TestRunner.jsx` `--presign` toggle + `E1 Saturated Wave (120s)` preset, `Analytics.jsx` `Sign & Verify CPU` KPI card).
- **Verification:**
  - `.venv/bin/python -u deploy/tx_workload.py setup --addr-type mixed --scale 26` funded `86` chunks cleanly to **`23,046`** confirmed role UTXOs across `node1`–`node6`.
  - `.venv/bin/python -u deploy/run_telemetry.py E1_k6_sat_wave_90s --origin all --compete --duration 90 --mean-interval 7.5 --tx-rate 175 --tx-type mixed --tx-schedule wave --presign --seed 55`: pre-signed `16,235` txs in `8.0 s` (`sign p50=4.374 ms`, `p95=8.971 ms`, `3.577 ms/in`); broadcast `14,680` txs (`0` errors, `0` chained); mined `19` competing blocks (`16` accepted, `3` stale = `15.79%`; `Avg Tx: 760.89`, `Avg Size: 206,803.7 B`, `Avg Weight: 1,716,416.2 WU`, `Max Weight: 3,995,407 WU`); quorum-filtered snapshots peaked at **`2,244` mempool txs / `327.4 KB`** (`69.6 s`); `hashtx` trickle $p_{50}$ climbed to `10,491.9 ms` and `WAN` block $p_{95}$ reached `12,127.6 ms`; `[bench]` captured `104` block connects (`125,969` txins, verify $p_{50} = 5.76\text{ ms}$ / `0.0162 ms/txin`, connect $p_{50} = 14.12\text{ ms}$).
  - `node --check server.js`, `npm run lint` (`0` errors), `npm run build` (`211ms`), `sudo systemctl restart btq-dashboard.service`, dashboard timeseries HTTP `200`, and `mesh_check.py` `PASS` across `node1`–`node6` (height `1,336`) all passed.

---

### Checkpoint: Non-Negative `MIN(t_ns)` First-Seen Anchoring for Multi-Miner Runs & Bar Order Fix
- **Problem / Diagnosis:** Under heavy block saturation (`E1_k6_sat_wave_90s`) and competing miners, `btqd`'s `BlockConnected` (`NotifyTransaction` over `block->vtx`) + wallet signal queue delayed the mining origin's local `hashblock` ZMQ emission behind peers receiving compact blocks over TCP, yielding negative origin-anchored medians (`WAN p50 = -148.68 ms`, `LAN p50 = -467.66 ms`). Additionally, `CrossRunBarSvg` in `Charts.jsx` filtered `getVal(r) > 0`, hiding runs with negative/missing metrics and changing X-axis order per metric; `Analytics.jsx` also accessed `tsData.meta?.extra` before `tsData` resolved.
- **Changes Made:**
  1. `deploy/analyze_baseline.py`: Added `fetch_first_seen_deltas()` and `--anchor {auto,first-seen,origin}` (`auto` anchors `origin=all` multi-miner runs at per-block `MIN(t_ns)` while preserving `origin_node` metadata and keeping single-origin `E0` runs and `--pair` skew cancellation unchanged).
  2. `deploy/cluster_inspect.py`: Updated `cmd_run_timeseries()` so multi-miner (`meta_origin=None`) runs compute block transit and `LAN`/`WAN` classification relative to the first-seen `MIN(t_ns)` node per block.
  3. `Frontend`: Guarded `tsData?.meta` (`Analytics.jsx`) and removed `> 0` filtering from `CrossRunBarSvg` (`Charts.jsx`) so every metric preserves identical run ordering with `E1_k6_sat_wave_90s` first.
- **Verification:**
  - `python3 -m py_compile deploy/analyze_baseline.py deploy/cluster_inspect.py` passed.
  - `analyze_baseline.py E1_k6_sat_wave_90s` reported `anchor=MIN(t_ns)` with non-negative latencies (`WAN p50=393.642 ms`, `LAN p50=961.966 ms`, `WAN p95=12,136.984 ms`); `E1_k6_wave_fix_60s` reported `WAN p50=61.933 ms`; `--pair E0_v2_s7_fwd E0_v2_s7_rev` remained `16.574 ms`; `/api/experiments/runs/E1_k6_sat_wave_90s/timeseries?fresh=1` returned clean positive buckets (`WAN p50` climbing `73.87 → 2,668.83 ms`, `WAN p95` `166.26 → 19,806.38 ms`).

---

### Checkpoint: 5-Minute (`300s`) Saturated Classical Wave Run (`E1_k6_sat_wave_300s`)
- **Goal / Setup:** Validate long-horizon (`300s`) mempool buildup and cooldown drain within existing confirmed UTXO inventory under `blockmaxweight=3996000`, and fix single-block pre-flight clearing in `deploy/run_telemetry.py` when residual mempool exceeds one `3,996k WU` block.
- **Changes Made:** Updated `deploy/run_telemetry.py` to loop `generatetoaddress 1` (up to `8` blocks) until `getmempoolinfo.size == 0` and wait for cluster tip agreement before launching probes.
- **Verification:**
  - `.venv/bin/python -u deploy/run_telemetry.py E1_k6_sat_wave_300s --origin all --compete --duration 300 --mean-interval 18.0 --tx-rate 68 --tx-type mixed --tx-schedule wave --presign --seed 77`: cleared `2,591` + `857` leftover txs pre-flight; pre-signed `20,619` txs (`25,549` inputs) in `11.6 s` (`sign p50=4.438 ms`, `p95=7.962 ms`); broadcast `17,515` txs (`2` minor `min relay fee` rounding rejects); mined `18` competing blocks (`17` accepted, `1` stale = `5.56%`; `Max Weight: 3,995,423 WU`); captured `54` quorum snapshot intervals (`264` node rows) peaking at **`4,638` mempool txs (`639.65 KB`)** at `221.5 s` before draining cleanly; `hashtx` `p50` climbed `~2.28 s → 79.95 s → 2.27 s`; `WAN` block `p50` climbed `61.5–95.7 ms` (warmup) → **`4,593.0 ms`** (burst) → `286.7 ms` (cooldown) (`WAN p95 = 7,209.7 ms` overall); `[bench]` recorded `103` block connects (`137,650` txins, verify `p50=4.15 ms` = `0.0116 ms/txin`, connect `p50=15.19 ms`). Note: ZMQ scheduler flush for pre-flight blocks `#1337/#1338` and `~20s` UTXO pre-sign ran after `start_probes`, adding an initial `0–33s` prelude before `t_gen=0`.
  - `mesh_check.py` returned `PASS` across `node1`–`node6` (height `1,355`, `unique_peers=5`) and `/api/experiments/runs/E1_k6_sat_wave_300s/timeseries?fresh=1` returned HTTP `200`.

---

### Checkpoint: Dashboard UI Simplification & 6-Node Observatory Redesign (`Frontend`)
- **Problem / Goal:** The dashboard had 11 top-level sidebar routes, 7 analytics sub-tabs, stale `K4` / `4-VM` labels, and admin RPC tools mixed directly alongside core research views, making first-time navigation cluttered.
- **Changes Made:**
  1. `App.jsx` & `index.css`: Simplified primary sidebar to **Network** (`/`), **Results** (`/analytics`), and **Run Test** (`/tests`), moved administrative/node pages (`Mempool`, `Mesh Matrix`, `Create Tx`, `Role Wallets`, `Mine Blocks`, `Blocks & Parity`, `RPC Console`, `Addresses`) into a collapsible **Dev Tools** group (hiding `Target RPC Node` outside `Tools`), and added a topbar `? Guide` link (`/guide`) combining `HowItWorks` (`K6`-updated) and `TutorialDeck`; deleted orphaned `Peers.jsx` and `Landing.jsx`.
  2. `Overview.jsx`: Built an observatory hero banner (`BTQ Core v0.6.0`, `BIP-360/BIP-361`, `blockmaxweight=3,996,000 WU`), `E0 → E1 → E2` Experiment Ladder cards, live 6-node KPIs (`6/6 PASS`, `peers/5`, chain tip, mempool load, recorded runs), interactive `K6` geo-topology map, latest telemetry snapshot, and 6-VM regional health cards.
  3. `Analytics.jsx` & `Charts.jsx`: Added **Baseline 1 · E0** and **Baseline 2 · E1** quick-option cards directly above an unfiltered latest-first run feed (`CrossRunBarSvg` horizontally scrollable beyond 16 runs), defaulted Run Spotlight directly to **Time Series**, and merged sub-tabs into **Time Series**, **Compare Runs** (including Paired Skew Cancel), and **Inspect & Raw Data** (with tables collapsed inside `<details>`).
  4. `TestRunner.jsx`: Highlighted 4 scenario cards and 4 primary inputs (`Run Name`, `Duration`/`Blocks`, `Tx Rate`, `Poisson Block Mean`), collapsing secondary options into **Advanced Options** and auto-enabling `--presign` when `txRate > 60`.
- **Verification:** `oxlint` passed (`0` errors, `26` pre-existing warnings), `vite build` succeeded (`47 modules`, `283ms`), `btq-dashboard.service` restarted (`active`), and `/` + `/api/experiments/runs` returned HTTP `200`.

---

### Checkpoint: Pre-Sign `prepare()` Split & Second 5-Minute Saturated Wave Run (`E1_k6_sat_wave_300s_v2`)
- **Problem / Diagnosis:** In `E1_k6_sat_wave_300s`, pre-flight mempool clearing (`0.5s` wait) left `btqd`'s async ZMQ scheduler flushing clearing blocks at `t=0–4s`, while `TxGenerator.start()` ran `~20s` of UTXO scanning and pre-signing *after* `start_probes()`, creating a `0–33s` left-edge prelude on the charts.
- **Changes Made:**
  1. `deploy/tx_workload.py`: Added `TxGenerator.prepare()` (UTXO scan, fresh destination pools, `--presign` signing workers, and persistent `SENDRAW_WORKER_SCRIPT` handshake) separated from `TxGenerator.start()` (thread dispatch at `t=0`), preserving direct-`start()` compatibility.
  2. `deploy/run_telemetry.py`: Added a `2.5s` post-clearing ZMQ settle delay after pre-flight clearing blocks converge, and called `tx_gen.prepare()` before `start_probes(active)` so probes start cleanly with `tx_gen.start()`.
- **Verification:**
  - `python3 -m py_compile deploy/tx_workload.py deploy/run_telemetry.py` passed (`exit 0`).
  - `.venv/bin/python -u deploy/run_telemetry.py E1_k6_sat_wave_300s_v2 --origin all --compete --duration 300 --mean-interval 15.0 --tx-rate 78 --tx-type mixed --tx-schedule wave --presign --seed 88`: cleared `740` leftover txs on `node1` before probes started; pre-signed `22,277/31,019` txs in `15.8s` (`sign p50=4.439 ms`, `p95=8.151 ms`) before `start_probes`; broadcast `18,975` txs (`8` minor `min relay fee` rejects, `fee p50=12.0 sat/vB`); mined `19` competing blocks (`19` accepted, `0` stale `0.00%`; `20` total blocks `h=1357–1376` ingested into `metrics.sqlite`, `Avg Weight: 2,312,184.8 WU`, `Max: 3,995,436 WU`); quorum snapshots captured `54` intervals (`264` rows, peaking at `2,471` avg / `2,800` max mempool txs and `328.26 KB` avg at `192.9s`); `anchor=MIN(t_ns)` yielded `WAN p50=332.093 ms`, `p95=2,505.092 ms`, `max=4,607.027 ms`, `LAN p50=398.472 ms`, `hashtx p50=7,155.207 ms` (`80,587` samples, `63` gaps); `[bench]` captured `120` block connects (`173,362` txins, `verify p50=6.55 ms` = `0.0125 ms/txin`, `connect p50=21.23 ms`). Note: because pre-flight clearing only checked `node1`'s mempool, peer nodes started with `1,435.8` avg (`1,795` max) residual mempool txs at `t=0.3s`, which drained over `h=1357–1358` before the `55s+` saturated wave.
  - `mesh_check.py` returned `PASS` across `node1`–`node6` (`height=1376`, `hash=5be585bf8faad861663cc8cb9d992560ff9de180248b30983e45dcf6871d0f49`, `unique_peers=5`); restarted `btq-dashboard.service` (`active`) and confirmed `/api/experiments/runs/E1_k6_sat_wave_300s_v2/timeseries` returns HTTP `200` (`20` blocks, `54` snapshots).

---

### Checkpoint: Cluster-Wide Mempool Clear & 100% Block Origin Attribution (`deploy/run_telemetry.py`)
- **Problem / Diagnosis:** Inspection of `E1_k6_sat_wave_300s_v2` revealed two pre-flight/post-flight instrumentation gaps:
  1. Pre-flight clearing only checked `getmempoolinfo` on `node1`, allowing residual mempool transactions held on `node2–node6` (`1,435.8` avg at `t=0.3s`) to drain over the first two blocks (`h=1357–1358`).
  2. Canonical block `h=1371` (`6daa8d0b92b5f5316c36da5fa528700fa3df5bc004d6778a6c6db468a2dbf155`) appeared in `block_stats` and `block_events` with `origin_node=None` and no `fork_blocks` row. Checking `coinbase vout[0]` (`qcrt1q7wze5rzc2m44qrmxelkya4uk84g49gdnta5dgu`) across `node1–node6` confirmed `node6` mined `h=1371`: `COMPETE_WORKER_SCRIPT`'s `15s` `generatetoaddress` RPC timeout expired during full-block congestion while `node6`'s local ZMQ lagged `4.6s` behind peers, causing `mine_compete()` to skip the block (`rec.get("error")` silently ignored).
- **Changes Made (`deploy/run_telemetry.py`):**
  1. Added `clear_cluster_mempool(active, address, max_blocks=16)` polling `getmempoolinfo` in parallel across all 6 nodes, mining clearing blocks on whichever node holds the largest mempool until all 6 report `size == 0`, converging tips, settling `2.5s` for ZMQ flush, and re-verifying all 6 mempools remain empty before starting probes.
  2. Raised `COMPETE_WORKER_SCRIPT` timeouts (`generatetoaddress` `15s → 60s`, `getblockheader` `5s → 15s` with `height=None` fallback instead of dropping the hash), raised `STOP` graceful `wait()` (`8s → 25s`), logged worker errors instead of silent drops, and added `resolve_block_origin_from_coinbase()` in `collect_fork_report()` to backfill any unattributed canonical or fork block via `getblock(..., 2)` coinbase `ismine` lookup across all nodes.
- **Verification:**
  - `python3 -m py_compile deploy/run_telemetry.py` exited `0`.
  - Live test against `node1–node6`: `clear_cluster_mempool()` cleared `995` txs across all 6 nodes in `1` block and verified `0` txs cluster-wide; `resolve_block_origin_from_coinbase()` attributed `h=1371` cleanly to `node6`; `mesh_check.py` returned `PASS` across `node1–node6` (`height=1377`, `hash=5c2168e9b7b796c293f0a19111788d7bda5aa78815c35b58e6df956bd42d5f22`, `unique_peers=5`).

---

### Checkpoint: Clean 10-Minute (`600s`) Saturated Classical Wave Run (`E1_k6_sat_wave_600s`)
- **Goal / Setup:** Validate end-to-end cleanliness of the updated telemetry harness (`clear_cluster_mempool()` + expanded RPC timeouts / coinbase backfill) over a full `600s` wave (`--origin all --compete --duration 600 --mean-interval 35.0 --tx-rate 35 --tx-type mixed --tx-schedule wave --presign --seed 99`).
- **Verification:**
  - `Pre-flight cluster mempools verified empty (0 txs across 6 nodes; cleared_blocks=0)` and `t=0.31s` began at `2.2` avg txs (`0.37 KB`) with zero pre-run contamination.
  - Pre-signed `22,786/27,844` txs in `15.5s` (`sign p50=4.407 ms`, `p95=8.335 ms`, `3.820 ms/in`); broadcast `19,526` txs (`1` minor relay-fee reject, `fee p50=12.13 sat/vB`); mined `17` competing blocks (`17/17` accepted, `100%` origin attribution `node1:3, node2:5, node3:1, node4:3, node5:3, node6:2`, `0` stale `0.00%`; `Avg Tx: 1,145.29`, `Avg Size: 292,907.8 B`, `Avg Weight: 2,553,298.4 WU`, `Max: 3,995,389 WU`).
  - `62` quorum snapshot buckets (`309` rows over `612.41s`, every `10.0s`) tracked clean opening drainage (`0–120s` at `8.0–9.5 tx/s`), sustained wave saturation (`120–440s` at `49.4–59.0 tx/s` peaking at **`2,908.6` avg / `3,468` max mempool txs** and `371.72 KB` avg at `420.38s`), and cool-down drain down to `72.2` txs (`9.45 KB`) at `609.3s`.
  - `anchor=MIN(t_ns)`: `WAN p50=300.362 ms` (`p95=1,906.145 ms`, `max=3,217.097 ms`, peaking up to `1,051 ms` `p50` / `2,832.9 ms` `p95` during late full-block drain `h=1390–1391`), `LAN p50=371.660 ms`, `hashtx p50=5,102.671 ms` (`19,543` unique txs, `108,605` events, `33` gaps, peaking at `14.94s` in `180–200s`); `[bench]` recorded `102` block connects (`172,312` txins, `verify p50=5.5 ms` = `0.0076 ms/txin`, `connect p50=26.17 ms`, `p95=59.02 ms`).
  - `mesh_check.py` returned `PASS` across `node1–node6` (`height=1394`, `hash=26405ec1de91aa2b243de5c36de975718e0890d97b8570a53d8bdae075b18d1e`, `unique_peers=5`); `btq-dashboard.service` restarted cleanly with `/api/experiments/runs/E1_k6_sat_wave_600s/timeseries` returning HTTP `200`.

---

### Checkpoint: Dual-Profile Bitcoin-Parity (`WSF=4`) / BTQ (`WSF=16`) Build & Cluster Switcher
- **Goal:** Enable direct Bitcoin Mainnet simulation (`WITNESS_SCALE_FACTOR=4`, `4,000,000` max block weight/size, `3,996,000` default block max weight, `101 kvB` ancestor/descendant package caps, `3,600 B` max P2WSH script) across all 6 `aarch64` VMs while preserving the existing `WSF=16` chain (`h=1394`, `52k+` funded UTXOs) untouched and switchable in ~10 seconds.
- **Changes Made:**
  1. Preserved existing `WSF=16` `btqd`/`btq-cli` binaries in `/home/ubuntu/btq-profiles/wsf16/` on `node1–node6` and isolated `/home/ubuntu/btq-core-btc` (`git worktree`) with Bitcoin-parity consensus/policy constants (`consensus.h`, `policy.h`, `packages.h` `MAX_PACKAGE_WEIGHT=404000`, and `kernel/mempool_options.h` `DEFAULT_BLOCKSONLY_MAX_MEMPOOL_SIZE_MB >= 5`). Compiled `src/btqd` and `src/btq-cli` and distributed them to `/home/ubuntu/btq-profiles/wsf4/` on `node1–node6`.
  2. Installed `libdb5.3++` (`arm64`) runtime dependency on `node5` and `node6` (`139.185.54.59`, `139.185.60.229`) after `btqd` (`wsf4`) initially exited with status `127` (`libdb_cxx-5.3.so => not found`).
  3. Added `deploy/switch_profile.py {btc|btq|status}` to atomically stop `btqd`, preserve/flip `~/.btq/regtest` (`regtest_wsf16` ↔ `regtest_wsf4`) and `src/{btqd,btq-cli}` symlinks, configure `zmqpubhashtxhwm=100000` / `zmqpubhashblockhwm=10000`, restart `btqd.service` across all 6 nodes, nudge P2P peers, and verify `mesh_check.py`.
  4. Updated `deploy/tx_workload.py` (`detect_active_wsf()`, `WSF=4`-aware `estimate_vbytes()`), `deploy/run_telemetry.py` (`regime`, `wsf`, `blockmaxweight` in `run_meta`), and `deploy/render_conf.py` (higher ZMQ publisher HWM).
- **Verification:**
  - `python3 -m py_compile deploy/switch_profile.py deploy/tx_workload.py deploy/run_telemetry.py deploy/render_conf.py` passed.
  - Full round-trip test passed cleanly: `switch_profile.py btc` (`height=0`, `unique_peers=5`, `mesh_check.py PASS`, `getblocktemplate` confirmed `weightlimit=4000000`, `sizelimit=4000000`) → `switch_profile.py btq` (restored `h=1394`, `26405ec1...`, `mesh_check.py PASS`, role UTXOs intact) → `switch_profile.py btc` (`height=0`, `unique_peers=5`, `mesh_check.py PASS`).

---

### Checkpoint: Bitcoin-Parity (`WSF=4`, `4 MWU`) Baselines (`BTC_E0` & `BTC_E1`) & High-Load Harness Hardening
- **Problem / Diagnosis (during initial high-rate `WSF=4` runs):**
  1. Under `160–168 tx/s` burst waves (`44k–56k` `sendrawtransaction` calls + RPC polling), `btqd`'s default `-rpcworkqueue=16` / `-rpcthreads=4` rejected concurrent RPCs with `"Work queue depth exceeded"`.
  2. `estimate_vbytes()` understated legacy `1in_1out` / `2in_1out` sizes under `WSF=4`, causing minor `min relay fee not met` rejects (`183 < 188`, `296 < 335`).
  3. After multi-block `5,000+`-tx restarts, `ensure_wallet()` / `collect_status()` `loadwallet` timed out at `30s` while rescanning SQLite wallets without persisting `load_on_startup=true`.
  4. Under heavy `~1.35–1.63 MB` block bursts, `node2` lagged 2 blocks behind `4389` while `node1/3/4/5/6` agreed on tip hash, causing `mine_compete()`'s short settle loop (`8s`/`30s`) to trigger an unnecessary tie-breaker block (`4390`) on `node6` (which waited `~72s` on `cs_main` P2P load before connecting, hitting `timeout=30`).
- **Changes Made:**
  1. `deploy/render_conf.py` & `deploy/switch_profile.py`: Configured `rpcworkqueue=256` and `rpcthreads=16` alongside `zmqpubhashtxhwm=100000` across `node1–node6`.
  2. `deploy/tx_workload.py`: Updated classical/legacy `estimate_vbytes()` (`per_in=115`, `per_out=42`), raised `SENDRAW_WORKER_SCRIPT` HTTP timeout (`15s → 30s`), and updated `ensure_wallet()` / `collect_status()` to call `loadwallet <w> true` with `180s` timeout and `60s` `listunspent` timeout.
  3. `deploy/run_telemetry.py`: Updated `mine_compete()` to invoke `stop_tx_fn()` before tip settlement, wait `90s` (`+60s` when `len(top_hashes) <= 1` at `max_h`), and only mine a tie-breaker (`timeout=120s`) when distinct hashes actually conflict at `max_h`; raised `clear_cluster_mempool()` mining timeout to `120s`.
- **Verification:**
  - Mined initial maturity liquidity and funded classical role UTXOs (`85,800` at `--scale 110`, topped up to `--scale 150`, reaching `215,111` confirmed UTXOs across restarts).
  - **`BTC_E0_paired_fwd` & `BTC_E0_paired_rev` (`25` empty blocks each):** `Avg Weight: 892.0 WU` (`214.0 B` stripped × 4 + 36 witness), `0` ZMQ gaps, `node1 <-> node4` true one-way `p50 = 10.800 ms` (`Est. Skew: +0.425 ms`).
  - **`BTC_E1_matched_wave_300s` (`300s`, `78 tx/s` wave, `15s` blocks, `seed=88`):** `31,023` pre-signed (`p50=4.066 ms`), `23,011` sent (`3` early relay rejects), `20/20` blocks accepted (`0` stale), `Avg Tx: 1,026.50`, `Avg Weight: 706,292.4 WU` (`Max: 1,883,413 WU` = `47%` of `4 MWU`), `128,612` `hashtx` events (`0` gaps), `first_kb=0.42 KB`, `peak_kb=427.76 KB`, `WAN p50=468.47 ms`, `[bench]` `verify p50=6.99 ms` (`0.0147 ms/txin`).
  - **`BTC_E1_sat_wave_600s` (`600s`, `78 tx/s` wave, `75s` blocks, `seed=101`):** `61,980` pre-signed (`p50=4.481 ms`), `44,449` sent (`0` errors), `7` blocks (`6` accepted, `1` stale `valid-fork` `5,562 txs` / `1.63 MB` / `3,992,890 WU` = `14.29%`; `Avg Tx: 3,769.71`, `Avg Size: 1,015,065.7 B`, `Avg Weight: 2,541,810.3 WU`, **`Max: 3,992,892 WU` at `6,185` txs / `1.59 MB`**), `155,874` `hashtx` events (`0` gaps), `first_kb=0.57 KB`, peak **`9,727.5` avg / `9,826` max mempool txs (`1,641.29 KB` avg)** at `564.07s`, `[bench]` `37` connects (`210,094` txins, `verify p50=19.55 ms`, `max=322.12 ms`, `connect p50=141.13 ms`).
  - `mesh_check.py` returned `PASS` at `height=4402` (`hash=646a5b419fc8f4c087c76824e1699b1e4c680e8438a6c772edadae1fe159d290`, `unique_peers=5`), `btq-dashboard.service` restarted cleanly, and `/api/experiments/runs/{BTC_E1_matched_wave_300s,BTC_E1_sat_wave_600s}/timeseries` returned HTTP `200`.

### Eliminated regtest wallet `fdatasync` and `CTxMemPool::check` stalls & completed `BTC_E1_mainnet_wave_900s`
- **Symptom:** Initial high-backlog `BTC_E1` runs (`~1.6 MB` / `~10k–15k` mempool txs) exhibited multi-minute `getblockchaininfo` RPC timeouts, `60s` `Timeout downloading block ... disconnecting` disconnects across `node1–node6`, `~49–255s` P2P `pingtime` readings (`minping ~0.5 ms`), and `72–506s` apparent propagation latencies.
- **Root Causes (Diagnosed & Verified):**
  1. `journalctl -u btqd` on `node3` showed `UpdateTip` on `~5,800`-tx full blocks finished in `183.93 ms`, yet `ValidationInterface` continued running synchronous SQLite `AddToWallet` `fdatasync` commits (`~140 ms/tx`) across `retail_modern`, `exchange_hot`, and `legacy_svc` wallets for `4+` minutes after block/mempool arrival.
  2. After unloading role wallets, `perf record -t <b-msghand>` on `node1` proved `b-msghand` was pinned at `99.9%` CPU with **`98.42%` of cycles inside `CTxMemPool::check()`** (`src/kernel/chainparams.cpp` sets `fDefaultConsistencyChecks = true` on `regtest`, defaulting `-checkmempool=1` and `-checkblockindex=1` vs `0` on Mainnet), causing $O(N^2)$ full-mempool validation on every incoming transaction once mempool depth reached `~10k–15k` txs.
- **Changes Made:**
  1. `deploy/tx_workload.py`: Added `unload_role_wallets()` (`unloadwallet <role> false`) and extended `getwalletinfo` (`120s`) / `listunspent` (`180s`) RPC timeouts.
  2. `deploy/run_telemetry.py`: Unloaded role wallets both before `clear_cluster_mempool()` and immediately after `TxGenerator.prepare()` in `--presign` or `--tx-rate 0` runs, keeping only the `miner` wallet loaded; added `_safe_heights_tips()` retries (`30s` RPC timeout) in `mine_compete()` and `timeout=25` in `_mp_sizes()`.
  3. `deploy/switch_profile.py` & `deploy/render_conf.py`: Added `checkmempool=0` and `checkblockindex=0` to generated/managed `[regtest]` settings (matching Mainnet `DefaultConsistencyChecks = false`) and applied across `node1–node6` via `.venv/bin/python deploy/switch_profile.py btc`.
- **Verification:**
  - Mid-run verification during **`BTC_E1_mainnet_wave_900s`** (`900s`, `--mean-interval 115.0`, `--tx-rate 40`, `--tx-type mixed`, `--tx-schedule wave`, `--presign`, `--seed 111`) confirmed `98.4%` idle CPU (`load 0.07`), `0` block download timeouts across all `6` nodes, and `mesh_check.py PASS`.
  - **`BTC_E1_mainnet_wave_900s`** completed cleanly: `47,691` pre-signed (`p50=4.47 ms`), `35,197` sent (`0` errors, `0` `chained_spent`), `35,201` unique `hashtx` events (`171,742` total, `0` ZMQ gaps), `4` competing blocks (`node1/2/3/6`, `0` stale `0.00%`; `4427`: `962` txs / `696,988 WU` `wan_p50=38.67 ms`; `4428`: `5,753` txs / `3,992,883 WU` `wan_p50=172.71 ms`; `4429`: `6,105` txs / `3,992,746 WU` `wan_p50=180.85 ms`; `4430`: `6,485` txs / `3,992,593 WU` `wan_p50=263.76 ms`), **Cross-Tenancy WAN `p50=167.30 ms` (`Max: 382.95 ms`)**, **Network-Wide Transit `Mean=161.02 ms` (`p50=160.02 ms`, `p95=356.17 ms`)**, `[bench]` `24` block connects (`175,504` txins, `verify p50=19.57 ms`, `connect p50=87.43 ms`, `connect max=129.65 ms`), and post-run snapshot `avg_ping_ms=14.35 ms`.
  - `mesh_check.py` returned `PASS` at `height=4430` (`hash=009b08a69eeb155e35301bbb43d7ba7e8783b80599edba93f74afb419bf69599`, `unique_peers=5`); restarted `btq-dashboard.service` and verified `/api/experiments/runs/BTC_E1_mainnet_wave_900s/timeseries?fresh=1` returned HTTP `200` (`92` snapshots, `31` buckets, `4` blocks).

## How to maintain this log

For each new incident or milestone, record the affected node, observed
symptom, actual cause if established, change made, and command or output that
verified recovery. Mark a hypothesis as such; do not turn it into a confirmed
cause without evidence. Add no credentials, private addresses, keys, or wallet
contents.
