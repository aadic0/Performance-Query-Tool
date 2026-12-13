#!/usr/bin/env python3
"""Cross-OS SENG533 SQL SELECT benchmark; runs on HOST, database in GUEST VM.

Commands:
  python bench.py check --db mysql
  python bench.py load --db mysql --rows 1000000
  python bench.py run --db mysql --rows 1000000 --repeats 5 --warmups 1

Equal deterministic datasets across engines. Benchmarks retrieve all selected rows.
"""
import argparse
from contextlib import closing
import csv
import json
import os
import platform
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from dotenv import load_dotenv
import pymysql
import psycopg
from pymysql.cursors import SSCursor

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / '.env')
CHUNK = 100_000
TESTS = [(1, 'select_0_1pct', 0.1), (10, 'select_1pct', 1.0), (100, 'select_10pct', 10.0)]


def env(name, default=None):
    v = os.getenv(name, default)
    if v is None or str(v).startswith('REPLACE_'):
        raise SystemExit(f'Configure {name} in your local .env first')
    return v


def metadata(db, nrows=None):
    return {
        'host_id': env('BENCH_HOST_ID'), 'guest_os': env('BENCH_OS'),
        'db': db, 'table_rows': nrows,
        'client_os': platform.platform(), 'client_python': platform.python_version(),
        'utc': datetime.now(timezone.utc).isoformat(),
    }


def connect(db):
    user = env('BENCH_DB_USER', 'bench')
    name = env('BENCH_DB_NAME', 'seng533')
    if db == 'mysql':
        return pymysql.connect(
            host=env('BENCH_MYSQL_HOST', '127.0.0.1'),
            port=int(env('BENCH_MYSQL_PORT', '13306')),
            user=user, password=env('BENCH_MYSQL_PASSWORD'), database=name,
            autocommit=True, charset='utf8mb4', connect_timeout=15,
            read_timeout=14400, write_timeout=14400,
        )
    return psycopg.connect(
        host=env('BENCH_PG_HOST', '127.0.0.1'),
        port=int(env('BENCH_PG_PORT', '15432')),
        user=user, password=env('BENCH_PG_PASSWORD'), dbname=name,
        autocommit=False, connect_timeout=15,
    )


def version(db, con):
    with con.cursor() as c:
        c.execute('SELECT VERSION()')
        v = c.fetchone()[0]
    if db == 'postgresql':
        con.rollback()
    return str(v)


def current_rows(db, con):
    with con.cursor() as c:
        c.execute('SELECT COUNT(*), MIN(id), MAX(id) FROM bench_data')
        r = tuple(int(x) for x in c.fetchone())
    if db == 'postgresql':
        con.rollback()
    return r


def verify(db, con, rows):
    actual = current_rows(db, con)
    if actual != (rows, 1, rows):
        raise RuntimeError(f'{db}: expected (rows,min,max)={(rows,1,rows)}, got {actual}')
    with con.cursor() as c:
        for threshold, label, pct in TESTS:
            c.execute('SELECT COUNT(*) FROM bench_data WHERE category < %s', (threshold,))
            matching = int(c.fetchone()[0])
            expected = rows * threshold // 1000
            if matching != expected:
                raise RuntimeError(f'{db} {label}: got {matching} rows; expected {expected}')
            print(f'  {label}: {matching:,} matching rows ({pct}%)', flush=True)
    if db == 'postgresql':
        con.rollback()


def prepare_numbers(con):
    """Persistent helper tables: MySQL cannot reopen a TEMPORARY table in a 5-way join."""
    with con.cursor() as c:
        c.execute('CREATE TABLE IF NOT EXISTS bench_numbers (n INTEGER PRIMARY KEY)')
        c.execute('SELECT COUNT(*) FROM bench_numbers')
        if int(c.fetchone()[0]) == CHUNK:
            return
        c.execute('TRUNCATE TABLE bench_numbers')
        c.execute('DROP TABLE IF EXISTS bench_digits')
        c.execute('CREATE TABLE bench_digits (d INTEGER PRIMARY KEY)')
        c.executemany('INSERT INTO bench_digits (d) VALUES (%s)', [(i,) for i in range(10)])
        c.execute('''INSERT INTO bench_numbers(n)
          SELECT a.d + 10*b.d + 100*c.d + 1000*d.d + 10000*e.d
          FROM bench_digits a CROSS JOIN bench_digits b CROSS JOIN bench_digits c
          CROSS JOIN bench_digits d CROSS JOIN bench_digits e''')
        c.execute('DROP TABLE bench_digits')


def load_mysql(con, rows):
    prepare_numbers(con)
    with con.cursor() as c:
        c.execute('DROP TABLE IF EXISTS bench_data')
        c.execute('''CREATE TABLE bench_data (
          id BIGINT NOT NULL PRIMARY KEY,
          category INTEGER NOT NULL,
          amount INTEGER NOT NULL,
          payload VARCHAR(24) NOT NULL
        ) ENGINE=InnoDB''')
        for start in range(1, rows + 1, CHUNK):
            size = min(CHUNK, rows - start + 1)
            c.execute('''INSERT INTO bench_data(id,category,amount,payload)
              SELECT %s + n, MOD(%s + n, 1000), MOD(%s + n, 10000),
                LPAD(CAST(%s + n AS CHAR),16,'0')
              FROM bench_numbers WHERE n < %s''',
              (start, start, start, start, size))
            if start == 1 or (start + size - 1) % 1_000_000 == 0 or start + size - 1 == rows:
                print(f'  MySQL inserted {start + size - 1:,}/{rows:,}', flush=True)
        c.execute('ANALYZE TABLE bench_data')


def load_pg(con, rows):
    with con.cursor() as c:
        c.execute('DROP TABLE IF EXISTS bench_data')
        c.execute('''CREATE TABLE bench_data (
          id BIGINT PRIMARY KEY, category INTEGER NOT NULL,
          amount INTEGER NOT NULL, payload VARCHAR(24) NOT NULL)''')
        con.commit()
        for start in range(1, rows + 1, CHUNK):
            stop = min(start + CHUNK - 1, rows)
            # %% is escaped for psycopg parameters. PostgreSQL receives %.
            c.execute('''INSERT INTO bench_data(id,category,amount,payload)
              SELECT n, (n %% 1000)::integer, (n %% 10000)::integer,
                lpad(n::text,16,'0') FROM generate_series(%s::bigint,%s::bigint) AS n''',
              (start, stop))
            con.commit()
            if start == 1 or stop % 1_000_000 == 0 or stop == rows:
                print(f'  PostgreSQL inserted {stop:,}/{rows:,}', flush=True)
        c.execute('ANALYZE bench_data')
        con.commit()


def fetch(db, con, threshold, batch_size):
    sql = 'SELECT id,category,amount,payload FROM bench_data WHERE category < %s'
    count, checksum = 0, 0
    t0 = time.perf_counter()
    if db == 'mysql':
        with con.cursor(SSCursor) as c:
            c.execute(sql, (threshold,))
            while True:
                chunk = c.fetchmany(batch_size)
                if not chunk: break
                count += len(chunk)
                checksum += sum(int(r[0]) for r in chunk)
    else:
        with con.cursor(name=f'seng533_{time.monotonic_ns()}') as c:
            c.execute(sql, (threshold,))
            while True:
                chunk = c.fetchmany(batch_size)
                if not chunk: break
                count += len(chunk)
                checksum += sum(int(r[0]) for r in chunk)
        con.rollback()
    ms = (time.perf_counter() - t0) * 1000
    return ms, count, checksum


def output_dir(db, rows):
    safe = lambda s: ''.join(ch if ch.isalnum() or ch in '_-' else '_' for ch in s)
    p = ROOT / 'results' / safe(env('BENCH_HOST_ID')) / safe(env('BENCH_OS')) / db / str(rows)
    p.mkdir(parents=True, exist_ok=True)
    return p


def check(db):
    with closing(connect(db)) as con:
        print(f'Connected to {db}. Server version: {version(db, con)}')
        try:
            print('Current table:', current_rows(db, con))
        except Exception as exc:
            print('No benchmark table yet:', exc)
            if db == 'postgresql': con.rollback()


def load(db, rows):
    if rows not in (100_000, 1_000_000, 10_000_000, 50_000_000):
        raise SystemExit('Use --rows 100000 (smoke), 1000000, 10000000, or 50000000')
    print(f'WARNING: Replaces {db}.bench_data with {rows:,} rows.', flush=True)
    with closing(connect(db)) as con:
        print(f'{db} version: {version(db, con)}', flush=True)
        t0 = time.perf_counter()
        if db == 'mysql': load_mysql(con, rows)
        else: load_pg(con, rows)
        verify(db, con, rows)
        print(f'Load validated in {time.perf_counter() - t0:.1f} s.', flush=True)
    p = output_dir(db, rows) / 'dataset_metadata.json'
    p.write_text(json.dumps({**metadata(db, rows), 'load_success': True}, indent=2), encoding='utf-8')


def run(db, rows, repeats, warmups, batch_size, state, label, only_query=None, skip_preflight=False):
    if repeats < 1 or warmups < 0: raise SystemExit('Invalid repetitions/warmups')
    if skip_preflight and not (state == 'post-reboot' and only_query and repeats == 1 and warmups == 0):
        raise SystemExit('--skip-preflight requires post-reboot, one --query, --repeats 1, --warmups 0')
    with closing(connect(db)) as con:
        print(f'{db} server version: {version(db, con)}', flush=True)
        if not skip_preflight:
            verify(db, con, rows)
        p = output_dir(db, rows)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        suffix = f'{state}_{label}_{stamp}'
        raw_path = p / f'raw_{suffix}.csv'
        sum_path = p / f'summary_{suffix}.csv'
        fields = ['timestamp_utc','host_id','guest_os','db','server_version',
                  'table_rows','query','selectivity_pct','expected_rows',
                  'run','cache_state','run_label','latency_ms','returned_rows','id_checksum']
        sversion = version(db, con)
        all_results = []
        active_tests = [t for t in TESTS if only_query is None or t[1] == only_query]
        with raw_path.open('w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            for threshold, name, pct in active_tests:
                expected = rows * threshold // 1000
                print(f'{db}: {name}; expecting {expected:,} full rows', flush=True)
                checksum_reference = None
                for i in range(warmups + repeats):
                    ms, actual, checksum = fetch(db, con, threshold, batch_size)
                    if actual != expected:
                        raise RuntimeError(f'Expected {expected:,}, received {actual:,} for {name}')
                    if checksum_reference is None: checksum_reference = checksum
                    if checksum != checksum_reference:
                        raise RuntimeError(f'Checksum changed within {name}: {checksum}')
                    if i < warmups:
                        print(f'  warmup {i+1}: {ms:,.1f} ms (not recorded)', flush=True)
                        continue
                    record = {
                        'timestamp_utc': datetime.now(timezone.utc).isoformat(),
                        'host_id': env('BENCH_HOST_ID'), 'guest_os': env('BENCH_OS'),
                        'db': db, 'server_version': sversion,
                        'table_rows': rows, 'query': name,
                        'selectivity_pct': pct, 'expected_rows': expected,
                        'run': i - warmups + 1, 'cache_state': state,
                        'run_label': label, 'latency_ms': round(ms, 3),
                        'returned_rows': actual, 'id_checksum': checksum,
                    }
                    writer.writerow(record)
                    f.flush()
                    all_results.append(record)
                    print(f'  measured {record["run"]}/{repeats}: {ms:,.1f} ms', flush=True)
        fields2 = ['host_id','guest_os','db','server_version','table_rows','query',
                   'selectivity_pct','returned_rows','cache_state','run_label','n',
                   'mean_ms','median_ms','stddev_ms','min_ms','max_ms']
        with sum_path.open('w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=fields2)
            writer.writeheader()
            for _, qname, pct in active_tests:
                vals = [r['latency_ms'] for r in all_results if r['query'] == qname]
                match = next(r for r in all_results if r['query'] == qname)
                writer.writerow({
                    'host_id': match['host_id'], 'guest_os': match['guest_os'],
                    'db': db, 'server_version': sversion, 'table_rows': rows,
                    'query': qname, 'selectivity_pct': pct,
                    'returned_rows': match['returned_rows'], 'cache_state': state,
                    'run_label': label, 'n': len(vals),
                    'mean_ms': round(statistics.mean(vals),3),
                    'median_ms': round(statistics.median(vals),3),
                    'stddev_ms': round(statistics.stdev(vals),3) if len(vals)>1 else 0,
                    'min_ms': min(vals), 'max_ms': max(vals)
                })
        info = {**metadata(db, rows), 'server_version': sversion, 'only_query':only_query,
                'repeats': repeats, 'warmups': warmups,
                'batch_size': batch_size, 'cache_state': state, 'run_label':label,
                'preflight_skipped': skip_preflight,
                'statement_template':'SELECT id,category,amount,payload FROM bench_data WHERE category < ?',
                'raw_csv':str(raw_path.relative_to(ROOT)), 'summary_csv':str(sum_path.relative_to(ROOT))}
        (p / f'metadata_{suffix}.json').write_text(json.dumps(info,indent=2),encoding='utf-8')
        print(f'\nSaved raw: {raw_path}\nSaved summary: {sum_path}', flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest='cmd', required=True)
    for cmd in ('check','load','verify','run'):
        sp = sub.add_parser(cmd)
        sp.add_argument('--db',choices=('mysql','postgresql'),required=True)
        if cmd in ('load','verify','run'):
            sp.add_argument('--rows',type=int,required=True)
        if cmd == 'run':
            sp.add_argument('--repeats',type=int,default=5)
            sp.add_argument('--warmups',type=int,default=1)
            sp.add_argument('--batch-size',type=int,default=10_000)
            sp.add_argument('--cache-state',choices=('warmed','post-reboot','uncontrolled'),default='warmed')
            sp.add_argument('--run-label',default='main')
            sp.add_argument('--query', choices=[t[1] for t in TESTS], help='Select just one workload (important for post-reboot runs)')
            sp.add_argument('--skip-preflight',action='store_true',help='Reboot-cold use ONLY; verify dataset prior to reboot')
    a = ap.parse_args()
    if a.cmd == 'check': check(a.db)
    elif a.cmd == 'load': load(a.db, a.rows)
    elif a.cmd == 'verify':
        with connect(a.db) as con: verify(a.db, con, a.rows)
    else: run(a.db, a.rows, a.repeats, a.warmups, a.batch_size, a.cache_state, a.run_label, a.query, a.skip_preflight)

if __name__ == '__main__': main()
