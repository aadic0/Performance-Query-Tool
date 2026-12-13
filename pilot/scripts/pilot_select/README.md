# SENG 533 — SELECT-only benchmark pilot

This uses your EXISTING `seng533_mvp` folder and its existing `.bench_env` and `.venv`. Copy `select_benchmark.py` into that folder. **Do not rerun setup.sh** unless dependencies are missing.

## Queries
All three workloads have identical SQL shape, varying only a non-indexed filter:

```sql
SELECT id, category, amount, payload FROM bench_data WHERE category < 1;    -- 0.1%
SELECT id, category, amount, payload FROM bench_data WHERE category < 10;   -- 1%
SELECT id, category, amount, payload FROM bench_data WHERE category < 100;  -- 10%
```

`category = id % 1000`. Dataset row counts are multiples of 1000, so each returns exactly the intended percentage. `id` is a primary key but **category has no index**, therefore the predicates are not supported by a secondary index.

## Commands

```bash
cd ~/Downloads/seng533_mvp
source .bench_env
.venv/bin/python -m pip install pymysql 'psycopg[binary]'
.venv/bin/python select_benchmark.py load --rows 1000000
.venv/bin/python select_benchmark.py run --repeats 5 --warmups 1
# After confirming results / disk headroom:
.venv/bin/python select_benchmark.py load --rows 10000000
.venv/bin/python select_benchmark.py run --repeats 5 --warmups 1
# Finally if free disk is sufficient:
.venv/bin/python select_benchmark.py load --rows 50000000
.venv/bin/python select_benchmark.py run --repeats 5 --warmups 1
```

`load` replaces `bench_data` in both databases; all CSV results are retained in `results/`. Large 50M/10% tests return 5M rows **per query**, and may be time-consuming. The script streams results in 10,000-row batches so it does not store them all in RAM. The measured client-observed latency includes database query processing, local transfer, and Python fetch/checksum overhead.

## Limitations

- Pilot runs on one Ubuntu desktop, not four standardized OS VMs.
- Warmup is not an independently verified warm cache; report "repeated-query after one warm-up".
- Both DBs share the same host with the load generator, so contention and network effects are not isolated.
- Database versions may differ from the finalized proposal. Capture server versions independently.
- The proposed 50M-row experiment may not fit in a 25GB filesystem depending on existing data / indexes / logs; check `df -h /` and DB storage before proceeding.
