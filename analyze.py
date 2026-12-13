#!/usr/bin/env python3
"""Aggregate all raw_*.csv files under a tree, compute 95% t intervals and plot.
Usage: python analyze.py --input results --out analysis
All distinct host/OS/database labels are retained to expose cross-host confounding.
"""
import argparse
import csv
import math
import statistics
from collections import defaultdict
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from scipy.stats import t


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--input',default='results')
    p.add_argument('--out',default='analysis')
    a = p.parse_args()
    inp,out = Path(a.input),Path(a.out)
    out.mkdir(parents=True,exist_ok=True)
    files=list(inp.rglob('raw_*.csv'))
    if not files: raise SystemExit(f'No raw_*.csv under {inp}')
    rows=[]
    for f in files:
        with f.open(newline='',encoding='utf-8-sig') as h:
            for r in csv.DictReader(h):
                if 'guest_os' not in r: continue  # pilot CSV uses a different schema
                r['source_file'] = str(f)
                rows.append(r)
    if not rows: raise SystemExit('No new-format raw rows found')
    fields=list(rows[0])
    with (out/'all_raw.csv').open('w',newline='',encoding='utf-8') as h:
        w=csv.DictWriter(h,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(rows)
    groups=defaultdict(list)
    # Don't pool physically separate hosts or different run labels/cache states.
    for r in rows:
        key=(r['host_id'],r['guest_os'],r['db'],int(r['table_rows']),r['query'],
             r['cache_state'],r['run_label'],r['source_file'])
        groups[key].append(float(r['latency_ms']))
    summaries=[]
    for (host,osname,db,nrows,q,cache,label,source),vals in sorted(groups.items()):
        n=len(vals);mean=statistics.mean(vals);std=statistics.stdev(vals) if n>1 else float('nan')
        half=t.ppf(.975,n-1)*std/math.sqrt(n) if n>1 else float('nan')
        sv=sorted(vals)
        # With five repetitions, these percentiles are descriptive only, not reliable tails.
        def percentile(p):
            z=(len(sv)-1)*p
            lo=math.floor(z);hi=math.ceil(z)
            return sv[lo]+(sv[hi]-sv[lo])*(z-lo)
        summaries.append(dict(host_id=host,guest_os=osname,db=db,table_rows=nrows,
            query=q,cache_state=cache,run_label=label,source_file=source,n=n,
            mean_ms=mean,median_ms=statistics.median(vals),stddev_ms=std,
            ci95_lower_ms=mean-half,ci95_upper_ms=mean+half,
            p95_ms=percentile(.95),p99_ms=percentile(.99),min_ms=min(vals),max_ms=max(vals)))
    cols=list(summaries[0])
    with (out/'summary_95ci.csv').open('w',newline='',encoding='utf-8') as h:
        w=csv.DictWriter(h,fieldnames=cols);w.writeheader();w.writerows(summaries)
    # Plot only warmed baseline measurements. Distinguish all host names in legend.
    for q in ('select_0_1pct','select_1pct','select_10pct'):
        fig,ax=plt.subplots(figsize=(10,6))
        curves=defaultdict(dict)
        for r in summaries:
            if r['query'] != q or r['cache_state'] != 'warmed' or r['run_label'] != 'main':continue
            key=f"{r['host_id']} / {r['guest_os']} / {r['db']}"
            curves[key][r['table_rows']]=r['mean_ms']
        for key,values in sorted(curves.items()):
            xs=sorted(values)
            ax.plot(xs,[values[x] for x in xs],marker='o',label=key)
        ax.set_xscale('log');ax.set_yscale('log')
        ax.set_xticks([100000,1000000,10000000,50000000])
        ax.set_xticklabels(['100K','1M','10M','50M'])
        ax.set_xlabel('Table size (rows)')
        ax.set_ylabel('Mean client-observed latency (ms, logarithmic scale)')
        ax.set_title(f'SQL {q} | Same SELECT semantics per guest')
        ax.grid(True,which='both',alpha=.25)
        if curves: ax.legend(fontsize=8)
        fig.tight_layout()
        fig.savefig(out/f'{q}_latency_vs_size.png',dpi=180)
        plt.close(fig)
    print('Input files:',len(files),'Raw observations:',len(rows),'Groups:',len(summaries))
    print('Saved:',out/'all_raw.csv',out/'summary_95ci.csv')
    print('Plots:',len(list(out.glob('*.png'))))

if __name__=='__main__':main()
