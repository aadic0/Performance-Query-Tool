#!/usr/bin/env python3
"""Small, repeatable MySQL vs PostgreSQL benchmark on one Ubuntu host.
Usage: python benchmark.py load --rows 100000
       python benchmark.py run --repeats 5
       python benchmark.py plot
"""
import argparse
import csv
import io
import os
from pathlib import Path
import random
import statistics
import time
from datetime import datetime, timezone

import pymysql
import psycopg

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'results'
PASS = os.environ.get('BENCH_PASS')


def connections():
    if not PASS:
        raise SystemExit('BENCH_PASS not set. Run: source .bench_env')
    return {
        'mysql': pymysql.connect(host='127.0.0.1', user='bench', password=PASS,
                                 database='seng533', autocommit=False),
        'postgresql': psycopg.connect(host='127.0.0.1', user='bench', password=PASS,
                                      dbname='seng533'),
    }


def rows_for(start, stop):
    for n in range(start, stop):
        yield (n, n % 100, n % 1000, f'row-{n:08d}-' + 'x' * 48)


def load(row_count):
    if row_count < 100 or row_count > 10_000_000:
        raise SystemExit('Choose a row count between 100 and 10,000,000')
    conns = connections()
    try:
        for db, conn in conns.items():
            print(f'Loading {row_count:,} identical rows into {db}...', flush=True)
            start = time.perf_counter()
            with conn.cursor() as cur:
                cur.execute('DROP TABLE IF EXISTS bench_data')
                cur.execute('CREATE TABLE bench_data ('
                            'id INTEGER PRIMARY KEY, category INTEGER NOT NULL, '
                            'amount INTEGER NOT NULL, payload VARCHAR(80) NOT NULL)')
                conn.commit()
                for i in range(1, row_count + 1, 10000):
                    batch = list(rows_for(i, min(i + 10000, row_count + 1)))
                    if db == 'mysql':
                        cur.executemany('INSERT INTO bench_data (id, category, amount, payload) '
                                        'VALUES (%s, %s, %s, %s)', batch)
                    else:
                        with cur.copy('COPY bench_data (id, category, amount, payload) FROM STDIN') as cp:
                            for record in batch:
                                cp.write_row(record)
                    conn.commit()
                cur.execute('SELECT COUNT(*), MIN(id), MAX(id) FROM bench_data')
                count, lo, hi = cur.fetchone()
                if (count, lo, hi) != (row_count, 1, row_count):
                    raise RuntimeError(f'Validation failed: {db} {(count, lo, hi)}')
            if db == 'postgresql':
                with conn.cursor() as cur:
                    cur.execute('ANALYZE bench_data')
                conn.commit()
            print(f'  verified {count:,} rows in {time.perf_counter()-start:.1f}s')
    finally:
        for conn in conns.values():
            conn.close()


QUERIES = {
    'count_1pct': 'SELECT COUNT(*) FROM bench_data WHERE category = 1',
    'avg_10pct': 'SELECT AVG(amount) FROM bench_data WHERE category < 10',
    'fetch_1pct': 'SELECT id, amount, payload FROM bench_data WHERE category = 1',
}


def execute(conn, sql):
    with conn.cursor() as cur:
        start = time.perf_counter_ns()
        cur.execute(sql)
        data = cur.fetchall()  # includes materializing whole result, not just issuing SQL
        millis = (time.perf_counter_ns() - start) / 1_000_000
    return millis, len(data), str(data[0]) if data else ''


def run(repeats):
    if repeats < 2:
        raise SystemExit('Use at least 2 repeats')
    OUT.mkdir(exist_ok=True)
    conns = connections()
    try:
        counts = {}
        versions = {}
        for db, conn in conns.items():
            with conn.cursor() as cur:
                cur.execute('SELECT COUNT(*) FROM bench_data')
                counts[db] = cur.fetchone()[0]
                cur.execute('SELECT VERSION()')
                versions[db] = str(cur.fetchone()[0]).split(' ')[0]
        if counts['mysql'] != counts['postgresql'] or counts['mysql'] == 0:
            raise SystemExit(f'Row counts must match and be nonzero: {counts}. Run load first.')
        print('Database versions:', versions)
        print('Rows per database:', counts['mysql'])
        print('Note: warm-cache, same-host, exploratory benchmark only.')
        jobs = [(db, name) for db in conns for name in QUERIES]
        results = []
        # One untimed warm-up per query and database.
        for db, name in jobs:
            execute(conns[db], QUERIES[name])
        # Rotate order within every repetition to reduce fixed-order effects.
        rng = random.Random(533)
        for rep in range(1, repeats + 1):
            rng.shuffle(jobs)
            for db, name in jobs:
                ms, returned, first = execute(conns[db], QUERIES[name])
                results.append({'timestamp_utc': datetime.now(timezone.utc).isoformat(),
                                'database': db, 'version': versions[db],
                                'table_rows': counts[db], 'query': name, 'repeat': rep,
                                'latency_ms': round(ms, 4),
                                'result_rows': returned, 'first_row': first})
                print(f'{db:11s} {name:12s} rep={rep}  {ms:9.3f} ms')
        stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        raw = OUT / f'raw_{stamp}.csv'
        with raw.open('w', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=list(results[0]))
            writer.writeheader()
            writer.writerows(results)
        summary = OUT / f'summary_{stamp}.csv'
        with summary.open('w', newline='') as f:
            writer = csv.writer(f)
            writer.writerow(['database', 'query', 'n', 'mean_ms', 'median_ms', 'min_ms', 'max_ms', 'stddev_ms'])
            for db, name in sorted(set((r['database'], r['query']) for r in results)):
                vals = [r['latency_ms'] for r in results if r['database'] == db and r['query'] == name]
                writer.writerow([db, name, len(vals), round(statistics.mean(vals), 4),
                                 round(statistics.median(vals), 4), round(min(vals), 4),
                                 round(max(vals), 4), round(statistics.stdev(vals), 4)])
        print(f'\nSaved: {raw}\nSaved: {summary}')
    finally:
        for conn in conns.values():
            conn.close()


def plot(path):
    import matplotlib.pyplot as plt
    if path is None:
        files = sorted(OUT.glob('summary_*.csv'))
        if not files:
            raise SystemExit('No summary CSV found. Run benchmark first.')
        path = files[-1]
    with open(path, newline='') as f:
        records = list(csv.DictReader(f))
    queries = list(QUERIES)
    x = list(range(len(queries)))
    fig, ax = plt.subplots(figsize=(9, 5))
    for index, db in enumerate(['mysql', 'postgresql']):
        vals = [float(next(r['mean_ms'] for r in records if r['database'] == db and r['query'] == q)) for q in queries]
        positions = [n + (-0.18 if index == 0 else 0.18) for n in x]
        ax.bar(positions, vals, width=0.35, label=db)
    ax.set_xticks(x, queries)
    ax.set_ylabel('Mean client-observed latency (ms)')
    ax.set_title('Exploratory warm-cache SQL benchmark (same Ubuntu host)')
    ax.legend()
    fig.tight_layout()
    target = OUT / (Path(path).stem.replace('summary_', 'chart_') + '.png')
    fig.savefig(target, dpi=180)
    print(f'Saved: {target}')


def main():
    parser = argparse.ArgumentParser()
    subs = parser.add_subparsers(dest='action', required=True)
    p = subs.add_parser('load')
    p.add_argument('--rows', type=int, default=100000)
    p = subs.add_parser('run')
    p.add_argument('--repeats', type=int, default=5)
    p = subs.add_parser('plot')
    p.add_argument('--summary', type=Path)
    args = parser.parse_args()
    if args.action == 'load':
        load(args.rows)
    elif args.action == 'run':
        run(args.repeats)
    else:
        plot(args.summary)


if __name__ == '__main__':
    main()
