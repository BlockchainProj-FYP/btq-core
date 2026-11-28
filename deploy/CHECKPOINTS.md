# BTQ testbed checkpoints

This is the short handoff for the next work session. Update it after every
completed task. Put detailed failures and fixes in [OPERATIONS_LOG.md](OPERATIONS_LOG.md).
Do not include credentials, private keys, wallet data, or raw node config.

## Current checkpoint

**Completed task:** Added `deploy/run_telemetry.py` to automate gated, seeded
4-VM runs, froze a 3-seed paired E0 baseline (`E0_v2_s7_{fwd,rev}`,
`E0_v2_s11_{fwd,rev}`, `E0_v2_s19_{fwd,rev}`, 50 blocks each, `mean=1.0s`),
checked VM 84 outbound TCP `19444` toward `node3`/`node4`, and closed the
prior open testbed items.

**Evidence:** All 6 runs passed pre/post `chronyc` (`< 2.5 ms` gate) and
`mesh_check.py`, recording 1,200 block events (300 blocks across 4 nodes) with
0 ZMQ gaps. Pooled forward (`node1`, $N=150$): LAN $p_{50} = 0.469\text{ ms}$
($p_{95} = 0.953\text{ ms}$), WAN $p_{50} = 15.377\text{ ms}$
($p_{95} = 16.330\text{ ms}$, $p_{99} = 17.182\text{ ms}$). Pooled reverse
(`node4`, $N=150$): LAN $p_{50} = 0.833\text{ ms}$ ($p_{95} = 1.164\text{ ms}$),
WAN $p_{50} = 17.376\text{ ms}$ ($p_{95} = 18.818\text{ ms}$,
$p_{99} = 19.231\text{ ms}$). Paired `node1 <-> node4` true one-way $p_{50}$
was `16.574 ms` (`seed=7`), `16.821 ms` (`seed=11`), and `16.901 ms`
(`seed=19`). Direct TCP `19444` probes from VM 84 to `node3` and `node4` timed
out, while inbound connections from `node3`/`node4` maintain the full mesh.
`deploy/mesh_check.py` returned `PASS` at height `564` and hash
`277591aa4fbb1d03b75852f115880db5865f752361c9a3b0b2567c9306b846c9`.

**Scope of this result:** Frozen 4-VM Condition E0 control baseline (300 blocks
across 3 seeds, forward and reverse) under aligned OCI link-local NTP.

**Next task:** Implement Condition E1+ (BIP-361 PQC changes), build and run
unit/functional tests, deploy across all four VMs, and benchmark E1+ against
this frozen E0 baseline.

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

## Update after the next task

1. Replace **Current checkpoint** with the new completed task, its command or
   artifact evidence, the next single task, and any open issue.
2. Add one concise row to **Completed checkpoints**. Preserve prior rows.
3. Put the full problem, diagnosis, fix, and verification in
   [OPERATIONS_LOG.md](OPERATIONS_LOG.md).
4. Commit both Markdown files with the code or configuration change they
   describe. Never claim an experiment is reproducible until its inputs,
   outputs, and source revisions have been saved.
