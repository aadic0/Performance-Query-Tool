# SENG 533 — fast local SQL MVP

**Scope:** single existing Ubuntu machine, MySQL + PostgreSQL (OS comparison is **not** implemented).

Run in the extracted folder:

```bash
chmod +x setup.sh
./setup.sh
source .bench_env
.venv/bin/python benchmark.py load --rows 100000
.venv/bin/python benchmark.py run --repeats 5
.venv/bin/python benchmark.py plot
```

Outputs: `results/raw_*.csv`, `results/summary_*.csv`, `results/chart_*.png`.

Optional: `load --rows 1000000` (recreates the table in both databases and discards previous data) then rerun benchmark.

The schema has a primary key on `id` (not used in filters), and no secondary indexes. Every query scans data using predicates on `category`. `count_1pct` counts approximately 1% of records; `avg_10pct` aggregates approximately 10% of records; `fetch_1pct` transfers approximately 1% of records to the client. Both DBs get identical rows. Each measured test fetches the entire result; one warm-up is excluded, then five measurements are saved.

## Caveats for report

- This is a **warm-cache exploratory comparison of database systems on one Ubuntu host**, not the original four-OS experiment. The runner and database engines share the same machine, contrary to the original isolation plan.
- Both database servers can be active simultaneously; the other DB should be idle, but background services and desktop processes may interfere.
- Versions come from installed Ubuntu packages and **may differ from proposed MySQL 8.4 LTS and PostgreSQL 16**. The script prints actual versions. State these deviations.
- The 100,000-row default is a smaller pilot than the proposal's 1M/10M/50M. The optional 1M test gets closer.
- These tests do not implement cold-cache measurements, VM controls, CPU/memory monitoring, or formal confidence intervals.
- The query returning 1% of rows is **not** equivalent to reading only 1% of the table: lack of an index typically requires a full scan.
- Report measured client-perceived latency (including transferring and fetching query results), not isolated DB execution time.
- Don't use this to make operating-system performance claims. Treat differences as preliminary observations; do not claim statistical significance from five repetitions.

Run `cat /etc/os-release`, `nproc`, `free -h`, `lsblk`, and `df -h` to document actual host specifications. Do not publish `.bench_env` or `.venv` in Git.
