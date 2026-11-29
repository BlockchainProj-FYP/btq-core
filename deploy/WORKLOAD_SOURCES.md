# BTQ Testbed Workload Calibration Sources

This document records every empirical API, on-chain analytics source, and
academic paper used to calibrate the multi-wallet, multi-shape Bitcoin-like
workload in `deploy/workload_profile.yaml` and `deploy/tx_workload.py`.

---

## 1. Direct Mainnet Block Sampling (`mempool.space` REST API)

Sampled via `deploy/sample_mainnet.py` (`--blocks 10 --pages-per-block 3`,
sampling evenly spaced 25-tx pages across each block to avoid top-of-block
fee-tier bias, skipping coinbase transactions).

- **API Endpoints:**
  - `https://mempool.space/api/blocks`
  - `https://mempool.space/api/block/<hash>/txs/<offset>`
- **Sample Window:** Mainnet blocks **`977993`–`978002`** (`10` blocks,
  `616` non-coinbase transactions, `1,105` spendable non-`OP_RETURN` outputs)
- **Previous 15-Block Sample (Reference Check):** Blocks `977982–977996` (`15`
  blocks, `1,271` transactions) showed consistent proportions (`1in_2out`
  `61.61%`, `bech32` inputs `86.51%`, `bech32m` inputs `6.94%`).

### Empirical Data Collected (`blocks 977993–978002`)

1. **Input Script Distribution (`880` mapped single-sig inputs + `63` `v0_p2wsh`):**
   - `v0_p2wpkh` (`bech32`): `741` (`84.40%` normalized)
   - `v1_p2tr` (`bech32m`): `86` (`9.79%` normalized)
   - `p2sh` (`p2sh-segwit`): `30` (`3.42%` normalized)
   - `p2pkh` (`legacy`): `21` (`2.39%` normalized)
   - `v0_p2wsh` (multisig/script): `63` (logged in `raw_counts`)

2. **Output Script Distribution (`1,054` mapped outputs + `51` `v0_p2wsh` + `171` `op_return`):**
   - `v0_p2wpkh` (`bech32`): `802` (`76.09%` normalized)
   - `v1_p2tr` (`bech32m`): `133` (`12.62%` normalized)
   - `p2sh` (`p2sh-segwit`): `61` (`5.79%` normalized)
   - `p2pkh` (`legacy`): `58` (`5.50%` normalized)

3. **Transaction `(n_in, n_out)` Shape Distribution (`616` txs):**
   - `1in_2out` (standard payment + change): `317` (`51.46%`)
   - `1in_1out` (sweep / exact send): `119` (`19.32%`)
   - `batch_payout` (`n_in <= 2`, `n_out >= 3`): `61` (`9.90%`; `n_out` `p50=4`, `p90=7`, `max=32`)
   - `consolidation` (`n_in >= 3`, `n_out <= 2`): `50` (`8.12%`; `n_in` `p50=3.5`, `p90=8.2`, `max=30`)
   - `2in_2out`: `38` (`6.17%`)
   - `2in_1out`: `19` (`3.08%`)
   - `multi_in_out` (`n_in >= 3`, `n_out >= 3`): `12` (`1.95%`)

4. **Spendable Output Value Distribution (`1,105` non-`OP_RETURN` outputs):**
   - **Quantiles:** `p10 = 0.00007312 BTC`, `p25 = 0.00064466 BTC`,
     `p50 = 0.00238508 BTC`, `p75 = 0.04360877 BTC`, `p90 = 1.16113750 BTC`,
     `p99 = 105.12926229 BTC`.
   - **Value Tiers:**
     - `micro_lt_0.001` (`< 0.001 BTC`): `336` (`30.41%`)
     - `small_0.001_0.01` (`0.001–0.01 BTC`): `379` (`34.30%`)
     - `medium_0.01_0.1` (`0.01–0.1 BTC`): `170` (`15.38%`)
     - `large_0.1_1.0` (`0.1–1.0 BTC`): `102` (`9.23%`)
     - `whale_ge_1.0` (`>= 1.0 BTC`): `118` (`10.68%`)

5. **Derived Wallet Role Shares (`616` txs):**
   - `retail_modern` (1–2 in/out modern SegWit/Taproot): `467` (`75.81%`)
   - `exchange_hot` (`batch_payout`, `consolidation`, `multi_in_out`): `123` (`19.97%`)
   - `legacy_svc` (spends involving `p2pkh` or `p2sh` inputs): `26` (`4.22%`)

---

## 2. On-Chain Analytics Platforms

- **Mainnet Observer** (`https://mainnet.observer/`): Tracks daily Bitcoin *Input Types by Count*, *Output Types by Count*, *SegWit spending Transactions*, *Taproot spending Transactions*, and *Input/Output count* structural buckets (`1-in/2-out` payment + change, `1-in/1-out`, many-in/1-out consolidation, 1-in/many-out batching).
- **CoinGlass / Glassnode Studio** (`Spent Output Script Type Distribution`, `BTC Spent Output Types`): Corroborates Native SegWit (`P2WPKH`) dominance (~70–75%+ of routine spent outputs), combined SegWit adoption (>90%), and growing Taproot (`P2TR`) share alongside shrinking `P2PKH` and `P2SH`.

---

## 3. Academic Literature

1. **Bitcoin UTXO Values Are Heavy-Tailed but Not Power-Law Distributed: A Clauset–Shalizi–Newman Test across Eight Snapshots (2012–2025)** (`arXiv:2609.35395`, replication data on Zenodo):
   - *Key finding used:* Proves UTXO values span multiple orders of magnitude with a heavy upper tail better modeled by **log-normal / stretched-exponential / power-law-with-cutoff** tiers rather than uniform denominations or a pure power law, and highlights transaction-cluster correlation across `(n_in, n_out)` shapes (`1-in/2-out` dominance).
2. **Delgado-Segura, Pérez-Solà, Navarro-Arribas, Herrera-Joancomartí — *Analysis of the Bitcoin UTXO Set*** (IACR ePrint `2017/1095`; *Financial Cryptography and Data Security*, Springer LNCS, 2019) & ***Another Coin Bites the Dust*** (2019):
   - *Key finding used:* Empirical `chainstate` analysis showing heavy skew toward small UTXO counts per transaction (`~87.9%` of transactions leave 1 unspent output; `~94.97%` leave `< 3`) and quantifying uneconomical "dust" thresholds (informing our minimum spendable UTXO floor above fees so Dilithium5 inputs never turn into unspendable dust).
3. **Decker & Wattenhofer — *Information Propagation in the Bitcoin Network*** (IEEE P2P, 2013) & **Corallo — *BIP 152: Compact Block Relay*** (2016):
   - *Key finding used:* Establishes that block propagation delay scales with serialized block payload size/reconstruction misses and drives accidental fork/orphan rates, motivating our comparison of `E0` (empty blocks) vs. `E1` (realistic mixed classical workload) vs. `E2` (Dilithium5 P2MR workload).
