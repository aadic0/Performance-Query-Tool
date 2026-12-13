# Operating-System Effects on Large SQL SELECT Query Performance

**University of Calgary · SENG 533 · Fall 2026 · Group 6**

A reproducible experimental comparison of complete-result SQL `SELECT` workloads on **MySQL 8.4.13** and **PostgreSQL 17.12** hosted in four VirtualBox guest operating systems.

**[Read the final six-page IEEE paper (PDF)](reports/SENG533_Final_Report_IEEE.pdf)** · [LaTeX source](reports/latex/seng533_final_ieee.tex) · [Verified four-OS raw dataset](data/analysis/official_raw_4os.csv) · [Statistical summary](data/analysis/official_summary_4os.csv)

## Study overview

| Guest OS | Physical host | DBMSs | Official rows tested |
|---|---|---|---|
| Ubuntu Server 26.04 | `win-aadi` | MySQL 8.4.13, PostgreSQL 17.12 | 1M, 10M, 50M |
| Debian 12 (Bookworm) | `win-aadi` | MySQL 8.4.13, PostgreSQL 17.12 | 1M, 10M, 50M |
| Windows Server 2022 Standard Evaluation | `win-alyan` | MySQL 8.4.13, PostgreSQL 17.12 | 1M, 10M, 50M |
| RHEL 9.9 | `win-alyan` | MySQL 8.4.13, PostgreSQL 17.12 | 1M, 10M, 50M |

There are **72 experimental configurations** (4 OS × 2 DBMS × 3 sizes × 3 queries) with **five measured repetitions each: 360 official timings**. One additional query execution was used as an unrecorded warm-up. A Debian 100K-row smoke test and a November exploratory pilot are kept separate from the official matrix.

### Query design

A deterministic `bench_data` table contains `id BIGINT PRIMARY KEY`, `category INTEGER`, `amount INTEGER`, and `payload VARCHAR(24)`. The generated row `n` has `category = n % 1000`, `amount = n % 10000` and a zero-padded 16-character payload. No secondary index is created on `category`.

```sql
SELECT id, category, amount, payload FROM bench_data WHERE category < 1;   -- 0.1%
SELECT id, category, amount, payload FROM bench_data WHERE category < 10;  -- 1%
SELECT id, category, amount, payload FROM bench_data WHERE category < 100; -- 10%
```

| Table size | 0.1% result | 1% result | 10% result |
|---:|---:|---:|---:|
| 1,000,000 | 1,000 | 10,000 | 100,000 |
| 10,000,000 | 10,000 | 100,000 | 1,000,000 |
| 50,000,000 | 50,000 | 500,000 | 5,000,000 |

The benchmark fetches **every matching row**, counts records, and computes an ID checksum. Its `latency_ms` is **client-observed duration** including server execution, VM/host transport, Python row retrieval, and checksum work—not isolated engine execution time.

## Reproducing the experiments

The benchmark client runs on the **physical Windows host** while the two database services are installed **inside the guest VM**; only one database is benchmarked at a time. VMs used **4 vCPUs, 4 GiB RAM, a 100 GiB dynamically allocated VDI, and NAT**. The Windows host connects to guest database ports through SSH forwarding or a restricted localhost-forwarded connection.

1. Install MySQL 8.4.x and PostgreSQL 17.x inside the target VM. Create the database `seng533` and a `bench` user with privileges to create and write `bench_data`. Record exact database versions. Keep the inactive engine stopped for timed measurements.
2. On the Windows host, install Python 3 and dependencies: `python -m pip install -r requirements.txt`.
3. Copy `.env.example` to `.env`, replace all placeholders, and set `BENCH_HOST_ID` and `BENCH_OS` for the current host/guest. **Never commit `.env` or passwords.**
4. If using an SSH tunnel, with the guest SSH port mapped on localhost (for example Ubuntu `2223` or Debian `2222`), open:

   ```powershell
   ssh -N -p 2223 `
     -L 127.0.0.1:13306:127.0.0.1:3306 `
     -L 127.0.0.1:15432:127.0.0.1:5432 `
     benchmark@127.0.0.1
   ```

5. In a second terminal, run these commands for each **database** and each **table size**, verifying the loader succeeds before benchmarking:

   ```powershell
   python bench.py check --db mysql
   python bench.py load --db mysql --rows 1000000
   python bench.py run --db mysql --rows 1000000 --warmups 1 --repeats 5

   python bench.py load --db mysql --rows 10000000
   python bench.py run --db mysql --rows 10000000 --warmups 1 --repeats 5

   python bench.py load --db mysql --rows 50000000
   python bench.py run --db mysql --rows 50000000 --warmups 1 --repeats 5
   ```

   Stop MySQL, start PostgreSQL, and repeat with `--db postgresql`. Reloading a size replaces that DBMS's earlier benchmark table; exported CSVs are preserved.

6. For representative 50M tests on Linux, record `vmstat -t 1` and `iostat -dx -y 1` concurrently. Windows Server used performance-counter logging. Resource traces supplement, rather than replace, latency measurements.

### Output and analysis

The runner writes `dataset_metadata.json`, `metadata_warmed_main_*.json`, `raw_warmed_main_*.csv`, and `summary_warmed_main_*.csv` under a directory for the host, guest OS, DBMS and table size. Path components may be sanitized (for example `ubuntu-26_04`).

To aggregate locally, from the project root run:

```bash
python analyze.py --input data/results --out analysis
```

The analysis script emits combined raw data, summary statistics and plots. It groups by **host ID, guest OS, DBMS, table size, query, cache state and run label**, and computes two-sided **95% Student-t confidence intervals of the mean** based on each set of five runs. With only five serially collected measurements, the intervals describe short-run variability and should not be read as broad, independent replication. P95/P99 are descriptive only.

## Hardware and interpretation

| Host | Physical CPU / RAM | Storage | Virtualization |
|---|---|---|---|
| `win-aadi` | Intel Core i7-14650HX, 16 cores / 24 threads; 31.7 GiB RAM | Micron 2500 NVMe SSD, 953.9 GiB | Windows 11 Home, version 10.0.26300; VirtualBox |
| `win-alyan` | Intel Core i7-11370H, 4 cores / 8 threads; 16 GiB RAM | Samsung 512 GB NVMe SSD | VirtualBox 7.2 running with Hyper-V enabled |

The strongest **within-host** OS comparisons are **Ubuntu versus Debian** and **Windows Server versus RHEL**. Do not interpret differences across these two physical hosts as exclusively operating-system effects; the processor, storage, host OS, VirtualBox/Hyper-V path and driver settings differ.

Original plans changed: Ubuntu 24.04→26.04; RHEL 10.2→9.9 due to CPU/virtualization compatibility; Windows Server 2025 was considered but Windows Server 2022 was used for PostgreSQL 17 compatibility; the PostgreSQL major version became 17; controlled cold-cache experiments were removed. All final comparisons use warmed/repeated-query measurements.

The November pilot used a different hardware/client configuration and database versions and **must not be pooled with the final four-OS evaluation**.

## Project files

- `bench.py`, `analyze.py`, `guest_info.sh`, `guest_info.ps1` — benchmark, statistical analysis, and environment capture.
- `requirements.txt`, `.env.example` — Python dependencies and redacted sample configuration.
- `data/results/` — original per-OS/per-engine CSVs and metadata.
- `data/monitoring/` — guest `vmstat`/`iostat` logs and Windows performance logs.
- `data/analysis/` — independently validated official four-OS raw and summary CSVs.
- `pilot/` — exploratory November code and observations, **not** official final-run data.
- `figures/` — published visualizations.

**Resource-monitoring logs:** The original 50M-run `vmstat`, `iostat`, and Windows performance-counter logs are compressed together as [`packages/Monitoring.tar.xz`](packages/Monitoring.tar.xz) to keep the repository manageable. Extract from the repository root with `tar -xJf packages/Monitoring.tar.xz`; this creates `data/monitoring/` with the original logs under host/OS subfolders.

**Official-versus-smoke-test distinction:** `data/results/` also preserves Debian's 100K smoke test. Running `analyze.py` over that whole tree includes the 30 smoke-test observations. Use `data/analysis/official_raw_4os.csv` and `data/analysis/official_summary_4os.csv` for the **360 official final measurements** only. The `pilot/` tree is exploratory November material and should not be pooled with final measurements. The LaTeX source in `reports/latex/` includes all image assets needed to rebuild the paper.

## Contributors

**Aadi Chauhan, Joshua Kim, Alyan Qureshi, Jaival Patel, Isaac Jacob.** The team reports equal collaborative contributions. Aadi and Joshua worked together on the Ubuntu/Debian host; Alyan, Jaival and Isaac worked together on the Windows Server/RHEL host. All team members participated in the experimental work and discussions.

For the academic paper, cite this repository and disclose the test configuration, scope changes, and cross-host limitations.
