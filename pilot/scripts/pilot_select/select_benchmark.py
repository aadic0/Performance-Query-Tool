#!/usr/bin/env python3
"""SENG 533 SELECT-only SQL pilot: .1%, 1%, 10% full-row retrieval."""
import argparse, csv, json, os, platform, statistics, time
from datetime import datetime, timezone
from pathlib import Path
import pymysql
import psycopg
from pymysql.cursors import SSCursor

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'results'
PASS = os.getenv('BENCH_PASS')
CHUNK = 100000


def connect():
    if not PASS:
        raise SystemExit('Missing BENCH_PASS. Run: source .bench_env')
    return {
        'mysql': pymysql.connect(host='127.0.0.1', user='bench', password=PASS,
                                 database='seng533', autocommit=True, read_timeout=7200,
                                 write_timeout=7200),
        'postgresql': psycopg.connect(host='127.0.0.1', user='bench', password=PASS,
                                      dbname='seng533', autocommit=False),
    }


def mysql_number_source(conn):
    with conn.cursor() as c:
        c.execute('CREATE TABLE IF NOT EXISTS bench_numbers (n INTEGER PRIMARY KEY)')
        c.execute('SELECT COUNT(*) FROM bench_numbers')
        n = c.fetchone()[0]
        if n == CHUNK:
            return
        print('Creating MySQL helper number table (100,000 rows) ...', flush=True)
        c.execute('TRUNCATE TABLE bench_numbers')
        c.execute('CREATE TEMPORARY TABLE bench_digits (d INT PRIMARY KEY)')
        c.executemany('INSERT INTO bench_digits (d) VALUES (%s)', [(i,) for i in range(10)])
        c.execute('''INSERT INTO bench_numbers(n)
             SELECT a.d + 10*b.d + 100*c.d + 1000*d.d + 10000*e.d
             FROM bench_digits a CROSS JOIN bench_digits b CROSS JOIN bench_digits c
             CROSS JOIN bench_digits d CROSS JOIN bench_digits e''')
        c.execute('DROP TEMPORARY TABLE bench_digits')


def load_mysql(conn, rows):
    mysql_number_source(conn)
    with conn.cursor() as c:
        c.execute('DROP TABLE IF EXISTS bench_data')
        c.execute('''CREATE TABLE bench_data (
            id BIGINT NOT NULL PRIMARY KEY,
            category INTEGER NOT NULL,
            amount INTEGER NOT NULL,
            payload VARCHAR(24) NOT NULL
        ) ENGINE=InnoDB''')
        for start in range(1, rows + 1, CHUNK):
            size = min(CHUNK, rows - start + 1)
            c.execute('''INSERT INTO bench_data (id, category, amount, payload)
                SELECT %s + n, MOD(%s + n, 1000), MOD(%s + n, 10000),
                       LPAD(CAST(%s + n AS CHAR), 16, '0')
                FROM bench_numbers WHERE n < %s''',
                (start, start, start, start, size))
            if start == 1 or (start - 1) % 1000000 == 0 or start + size - 1 == rows:
                print(f'  MySQL rows inserted: {start + size - 1:,}/{rows:,}', flush=True)
        c.execute('ANALYZE TABLE bench_data')


def load_postgres(conn, rows):
    with conn.cursor() as c:
        c.execute('DROP TABLE IF EXISTS bench_data')
        c.execute('''CREATE TABLE bench_data (
            id BIGINT PRIMARY KEY,
            category INTEGER NOT NULL,
            amount INTEGER NOT NULL,
            payload VARCHAR(24) NOT NULL
        )''')
        conn.commit()
        for start in range(1, rows + 1, CHUNK):
            stop = min(start + CHUNK - 1, rows)
            c.execute('''INSERT INTO bench_data(id, category, amount, payload)
                SELECT n, (n % 1000)::integer, (n % 10000)::integer,
                       lpad(n::text, 16, '0')
                FROM generate_series(%s::bigint, %s::bigint) AS n''', (start, stop))
            conn.commit()
            if start == 1 or (start - 1) % 1000000 == 0 or stop == rows:
                print(f'  PostgreSQL rows inserted: {stop:,}/{rows:,}', flush=True)
        c.execute('ANALYZE bench_data')
        conn.commit()


def verify(conn, rows):
    with conn.cursor() as c:
        c.execute('SELECT COUNT(*), MIN(id), MAX(id) FROM bench_data')
        result = c.fetchone()
        if tuple(result) != (rows, 1, rows):
            raise RuntimeError(f'Dataset verification failed: {result}, expected {(rows,1,rows)}')
        for k in [1, 10, 100]:
            c.execute('SELECT COUNT(*) FROM bench_data WHERE category < %s', (k,))
            actual = c.fetchone()[0]
            expected = (rows // 1000) * k  # required sizes divisible by 1000
            if actual != expected:
                raise RuntimeError(f'Selectivity failed: {actual} != {expected}')


def table_rows(conn):
    with conn.cursor() as c:
        c.execute('SELECT COUNT(*) FROM bench_data')
        return c.fetchone()[0]


def select_fetch(conn, engine, threshold):
    sql = 'SELECT id, category, amount, payload FROM bench_data WHERE category < %s'
    count = 0
    checksum = 0
    started = time.perf_counter()
    if engine == 'mysql':
        with conn.cursor(SSCursor) as c:
            c.execute(sql, (threshold,))
            while True:
                batch = c.fetchmany(10000)
                if not batch:
                    break
                count += len(batch)
                checksum += sum(row[0] for row in batch)
    else:
        # psycopg3 server-side cursor; its fetchmany batches do not store all rows in RAM
        with conn.cursor(name=f'seng533_{time.monotonic_ns()}') as c:
            c.execute(sql, (threshold,))
            while True:
                batch = c.fetchmany(10000)
                if not batch:
                    break
                count += len(batch)
                checksum += sum(row[0] for row in batch)
        conn.rollback()  # ends read-only transaction
    return (time.perf_counter() - started) * 1000, count, checksum


def load(args):
    rows = args.rows
    if rows not in (1000000, 10000000, 50000000):
        raise SystemExit('Choose --rows 1000000, 10000000 or 50000000')
    print('WARNING: Replaces bench_data in both DBs. Existing CSV result files are kept.')
    print('WARNING: Larger datasets may consume several GB of disk space per database.')
    conns = connect()
    try:
        for engine, conn in conns.items():
            print(f'Loading {rows:,} rows into {engine} ...', flush=True)
            t0 = time.perf_counter()
            if engine == 'mysql':
                load_mysql(conn, rows)
            else:
                load_postgres(conn, rows)
            verify(conn, rows)
            if engine == 'postgresql':
                conn.rollback()
            print(f'{engine}: verified {rows:,} rows in {time.perf_counter()-t0:.1f}s', flush=True)
        OUT.mkdir(exist_ok=True)
        (OUT / 'active_dataset.json').write_text(json.dumps({'rows': rows, 'created_utc':datetime.now(timezone.utc).isoformat()}, indent=2))
    finally:
        for c in conns.values():
            c.close()


def run(args):
    conns = connect()
    try:
        sizes = {engine: table_rows(conn) for engine, conn in conns.items()}
        if len(set(sizes.values())) != 1:
            raise RuntimeError(f'Both databases need matching table sizes: {sizes}')
        rows = next(iter(sizes.values()))
        if rows not in (1000000, 10000000, 50000000):
            raise RuntimeError(f'Unexpected table size: {rows}')
        # End table_rows SELECT transaction in PostgreSQL before starting named cursors.
        conns['postgresql'].rollback()
        OUT.mkdir(exist_ok=True)
        timestamp = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')
        path = OUT / f'raw_{rows}_{timestamp}.csv'
        fields = ['timestamp_utc','db','table_rows','query','selectivity_pct','expected_rows',
                  'run','latency_ms','returned_rows','id_checksum']
        results = []
        with path.open('w', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            # Rotate DB order across workloads to reduce order effects.
            for threshold, name, percentage in [(1,'select_0_1pct',0.1), (10,'select_1pct',1.0), (100,'select_10pct',10.0)]:
                expected = rows * threshold // 1000
                for engine in ('mysql','postgresql'):
                    conn = conns[engine]
                    print(f'{engine}: {name} ({expected:,} returned rows). Warmups: {args.warmups}, repetitions: {args.repeats}', flush=True)
                    for i in range(args.warmups + args.repeats):
                        ms, actual, checksum = select_fetch(conn, engine, threshold)
                        if actual != expected:
                            raise RuntimeError(f'Wrong result count {engine} {name}: {actual} != {expected}')
                        if i < args.warmups:
                            print(f'  warmup {i+1}: {ms:,.1f} ms', flush=True)
                            continue
                        record = {'timestamp_utc': datetime.now(timezone.utc).isoformat(),
                                  'db':engine, 'table_rows':rows, 'query':name,
                                  'selectivity_pct':percentage,'expected_rows':expected,
                                  'run':i-args.warmups+1, 'latency_ms':round(ms,3),
                                  'returned_rows':actual, 'id_checksum':checksum}
                        writer.writerow(record)
                        f.flush()
                        results.append(record)
                        print(f'  run {record["run"]}: {ms:,.1f} ms, {actual:,} rows', flush=True)
        summary_path = OUT / f'summary_{rows}_{timestamp}.csv'
        with summary_path.open('w', newline='') as f:
            cols = ['db','table_rows','query','selectivity_pct','returned_rows','n','mean_ms','median_ms','stddev_ms','min_ms','max_ms']
            writer = csv.DictWriter(f, fieldnames=cols)
            writer.writeheader()
            for threshold, name, pct in [(1,'select_0_1pct',0.1), (10,'select_1pct',1.0), (100,'select_10pct',10.0)]:
                for engine in ('mysql','postgresql'):
                    vals = [r['latency_ms'] for r in results if r['db']==engine and r['query']==name]
                    writer.writerow({'db':engine,'table_rows':rows,'query':name,'selectivity_pct':pct,
                                     'returned_rows':rows*threshold//1000,'n':len(vals),
                                     'mean_ms':round(statistics.mean(vals),3),
                                     'median_ms':round(statistics.median(vals),3),
                                     'stddev_ms':round(statistics.stdev(vals),3) if len(vals)>1 else 0,
                                     'min_ms':min(vals),'max_ms':max(vals)})
        print(f'\nSaved:\n {path}\n {summary_path}', flush=True)
    finally:
        for c in conns.values():
            c.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    subs=parser.add_subparsers(dest='cmd',required=True)
    p=subs.add_parser('load'); p.add_argument('--rows',type=int,required=True)
    p=subs.add_parser('run'); p.add_argument('--repeats',type=int,default=5); p.add_argument('--warmups',type=int,default=1)
    args=parser.parse_args()
    if args.cmd=='load':load(args)
    else:run(args)

if __name__=='__main__':main()
