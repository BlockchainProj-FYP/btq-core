# Phase 1 node inventory and mesh check

This directory belongs to the BTQ Core fork because the checker verifies the exact
core revision running on every node. It does not contain RPC credentials, SSH keys,
wallet files, or node data. The dashboard remains in the separate `Frontend` repo.
See [OPERATIONS_LOG.md](OPERATIONS_LOG.md) for the setup history, fixes, and
remaining limitations.
See [CHECKPOINTS.md](CHECKPOINTS.md) for the latest completed task and next task.
See [LOCAL_RUN.md](LOCAL_RUN.md) for the first isolated three-node schedule.

## Four-VM block-arrival smoke run

`block_probe.py` subscribes to each node's loopback ZMQ `hashblock` publisher
and writes a private, run-tagged JSONL file with the block hash, node-local
timestamp, sequence number, and gap flag. Install `deploy/requirements.txt`
in each VM's `.venv` and pull the same deployment code there. The probe does
not change `btqd.service` or expose ZMQ to the internet.

After the isolated probed run passes, run `deploy/mesh_probe_run.py` **only on
node1 (VM 145)**. It checks the current four-node mesh and chrony status,
starts one local probe on each active VM through SSH, mines **one block on the
existing production regtest chain**, collects all four event files, and checks
the mesh again. It writes private results under
`~/btq-mesh-probe-runs/run-*/` on node1. Its first-pass timing gate requires
normal chrony leap status and both system offset and root dispersion under
5 ms before mining and after the run. Inspect `manifest.json`, the four
`node*-blocks.jsonl` files, and `block_arrivals.csv` locally. Treat the CSV as
a timing smoke test, not a calibrated propagation dataset. Do not commit raw
run directories or their host configuration.

The first four-VM run is recorded in [CHECKPOINTS.md](CHECKPOINTS.md). Its
initial preflight stopped before mining because node2's public NTP source had
about 6 ms root dispersion. Node2 now has a preferred OCI local NTP source in
`/etc/chrony/sources.d/oci-local.sources`; chrony selected it and the repeated
run passed the 5 ms gate. Recheck this after a reboot before timed experiments.

```bash
cd ~/btq-core
.venv/bin/python deploy/mesh_probe_run.py
```

## Run the checker

Install `deploy/requirements.txt` in a local virtual environment, ensure SSH access
to the VMs, and run from the repository root:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r deploy/requirements.txt
.venv/bin/python deploy/mesh_check.py --nodes node1,node2
.venv/bin/python deploy/mesh_check.py --json
```

The two-node command is useful while only Hussain's VMs are SSH-accessible. The
default checks all active nodes. A full-mesh pass requires every active node to
see each other active node's public IP, plus matching block height, best block
hash, core `src` tree, and binary version string. Repository revisions are
reported for provenance but may differ after documentation-only commits.
Duplicate inbound/outbound sessions do not count as
additional peers. Save JSON output with an experiment run if desired.

`ssh_host` can be an SSH config alias instead of `ubuntu@IP`. For the Abyaan-owned
VMs, first establish trusted SSH access and verify their host keys with their
operator. Do not disable host-key checking. The checker runs each VM's local
`btq-cli`, which reads that VM's own private `btq.conf`; no RPC password is shared.

## Reproducible node configuration

`render_conf.py` renders the measured regtest settings and persistent peer list
from `addressing.yaml`. It creates a new candidate with mode `0600` and never
overwrites the live config. On an existing node, preserve that node's credentials:

```bash
cd ~/btq-core
.venv/bin/python deploy/render_conf.py --node node1 \
  --current ~/.btq/btq.conf --output ~/.btq/btq.conf.candidate
grep -Ev '^(rpcuser|rpcpassword)=' ~/.btq/btq.conf.candidate
```

Replace `node1` with the inventory name of the VM. Do not print, commit, or send
the full candidate: it contains the RPC password. For a new node with no config,
omit `--current`; the renderer generates a unique 48-character hex password.
Review the nonsecret settings before installing the candidate.

The tested service unit is `deploy/systemd/btqd.service`. On the four existing
VMs, systemd and `btq.conf` were already configured manually. To check the
installed unit without changing it, run:

```bash
cmp -s deploy/systemd/btqd.service /etc/systemd/system/btqd.service && echo 'unit matches'
systemctl is-enabled btqd chrony
```

For a *new* node, after the binary is built and the candidate is reviewed,
stop any manually started `btqd`, back up any existing config, install the
candidate as `~/.btq/btq.conf` with mode `0600`, then install the service unit
as `/etc/systemd/system/btqd.service` with mode `0644`. Run `sudo systemctl
daemon-reload` and `sudo systemctl enable --now btqd`. Verify the service,
loopback RPC and ZMQ bindings, clock, peer list, and full mesh before changing
another node. Do not run `btqd -daemon` while systemd manages the data directory.

### Network and reboot checks

Each active node's host and OCI firewalls must allow TCP 19444 from the other
active public IPs. Keep TCP 18443, 4000, and ZMQ ports private. Save host
firewall rules with `netfilter-persistent save` and verify the cloud ingress
rules separately. A reboot may briefly produce a checker failure while saved
peers reconnect; record the time to a stable `PASS`. Confirm `chronyc tracking`
is settled before any cross-node timing measurement.

The four-node bench has passed a block-propagation smoke test and reboot checks.
Time-synchronized propagation probes, automated scenarios, and BIP-361
enforcement are separate later tasks.

# BTQ Core Deployment & Instrumentation Harness

This directory contains the orchestration, verification, and telemetry tools for the 4-node regtest testbed evaluating post-quantum cryptographic (PQC) signature migration dynamics (BIP-361).

## Network Topology & Infrastructure

The testbed operates across four Oracle Cloud Ampere A1 ARM64 instances running Ubuntu 22.04 LTS in an all-to-all full mesh topology ($K_4$):

| Node Label | Hostname | Public IP | Private Subnet | Role |
|---|---|---|---|---|
| `node1` | `hussain1` (VM 145) | `145.241.118.62` | `10.0.0.x` | Orchestrator & Miner |
| `node2` | `hussain2` (VM 84) | `84.235.244.35` | `10.0.0.y` | Peer Validator |
| `node3` | `friend-a` (VM 130) | `130.210.56.76` | `10.0.0.15` | Remote Validator |
| `node4` | `friend-b` (VM 132) | `132.226.188.199` | `10.0.0.16` | Remote Validator / Git Push Host |

### Port & Security Architecture
* **P2P Transport (`19444`):** Publicly accessible only to peer `/32` IP addresses. BIP-324 P2P v2 encrypted transport enabled with `BTQ_DILITHIUM` (`0x2000000`) service flag.
* **RPC (`18443`):** Bound strictly to `127.0.0.1`.
* **ZeroMQ (`28332`, `28333`):** Bound strictly to `127.0.0.1` (`hashblock` and `hashtx`).
* **Dashboard (`4000`):** Bound strictly to `127.0.0.1`, tunneled locally via SSH.
* **Clock Sync:** Link-local hardware NTP (`169.254.169.254`) synchronized via `chrony` (RMS offset $< 0.6$ ms).

---

## Tooling Overview

### 1. `mesh_check.py`
Connects via SSH to all nodes across the mesh and asserts cluster health via authenticated loopback RPC:
* Asserts equal block heights across all nodes.
* Asserts identical `bestblockhash` values.
* Asserts each node has `unique_peers >= 3`.
* Asserts binary version (`v0.5.0`) and clean Git revision parity (`022d466bdc29` or later).

### 2. `probe.py`
On-node ZeroMQ subscriber daemon capturing microsecond-level event arrivals.
* **Subscriptions:** `hashblock` (port `28332`), `hashtx` (port `28333`).
* **Timestamping:** Hardware clock via `time.time_ns()`.
* **Output:** Appends JSONL records to `/home/ubuntu/{node_id}_probe.jsonl`.
* **Schema:**
  ```json
  {"n": "node1", "t_ns": 1794169447620296066, "topic": "hashblock", "id": "1091529d...", "seq": 33, "gap": false}

### 3. `aggregate.py`
Post-run data ingestion pipeline executed from the orchestration host (VM 145):
* Fetches remote `nodeX_probe.jsonl` files from Nodes 2, 3, and 4 via non-interactive `scp`.
* Ingests `block_events`, `tx_events`, `block_stats` (`tx_count`, `size`, `strippedsize`, `weight`), `block_origins`, and `runs` metadata into `metrics.sqlite`.
* Supports `--origin <node>` and `--block-origins-json <path>` to anchor arrival deltas ($\Delta t = t_n - t_{\text{origin}}$) to the actual mining node instead of `MIN(t_ns)`.

### 4. `analyze_baseline.py`
Statistical processor querying `metrics.sqlite` to compute:
* Block payload summary (`Avg Tx`, `Avg Size`, `Avg Stripped`, `Avg Weight`, `Max Weight`).
* Per-node mean, $p_{50}$, $p_{95}$, min, and max propagation latency.
* Separate **Intra-Tenancy LAN** and **Cross-Tenancy WAN** distributions alongside overall non-origin transit ($p_{50}$, $p_{90}$, $p_{95}$, $p_{99}$).
* Mempool transaction propagation (`hashtx`) percentiles from `tx_events`.
* Bi-directional skew-cancelled one-way delay via `--pair <forward_run> <reverse_run>`.

### 5. `tx_workload.py` & `sample_mainnet.py`
Mainnet-derived workload sampler, role-based UTXO fan-out, and multi-node Poisson transaction generator (`E1` `mixed` / `E2` `p2mr`):
* `sample_mainnet.py` samples Bitcoin mainnet blocks via `mempool.space/api` and writes `deploy/workload_profile.yaml` (`address_weights`, `output_address_weights`, `tx_shape_weights`, `wallet_role_weights`, `value_tier_weights`, `batch_and_consolidation`).
* `tx_workload.py setup` creates/loads unequal role wallets (`retail_modern` on `node1`–`node4`, `exchange_hot` on `node1`/`node3`, `legacy_svc` on `node2`/`node4`) and fans out heavy-tailed confirmed UTXOs via `sendmany` to prevent unconfirmed mempool-chain limits.
* `tx_workload.py status` reports confirmed role-wallet UTXO counts and balances across all active nodes.
* `TxGenerator` broadcasts role-matched multi-shape (`1in_2out`, `1in_1out`, `batch_payout`, `consolidation`, `2in_2out`, etc.) transactions across all active nodes via persistent local/SSH RPC workers.
* See `deploy/WORKLOAD_SOURCES.md` for all API, analytics, and academic citations behind `workload_profile.yaml`.

### 6. `run_telemetry.py`
End-to-end 4-VM telemetry orchestrator:
* Runs pre/post `mesh_check.py` and `chronyc` gates (requires `Leap status: Normal` and sub-threshold offset/dispersion).
* Manages `probe.py` lifecycles on all active VMs, runs optional `TxGenerator` (`--tx-rate`, `--tx-type`), and mines blocks on a seeded exponential schedule (`--origin node1|...|all`).
* Automatically invokes `aggregate.py` and `analyze_baseline.py` upon completion.
