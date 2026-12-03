"""Compare controlled experiments without mixing simulation and real sends."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path
import statistics

from local_config import private_home

METRICS = ('open_request_to_dispatch_ms','event_to_send_ms','dispatch_to_enqueue_ms',
    'serialization_and_enqueue_ms','enqueue_to_response_ms','send_to_ack_ms')


def numeric(value):
    try:
        return isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) and value>=0
    except OverflowError:
        return False


def distribution(values):
    values=sorted(float(v) for v in values if numeric(v))
    if not values:
        return dict(n=0,p50=None,p95=None,maximum=None)
    position=(len(values)-1)*.95
    p95=values[math.floor(position)]+(values[math.ceil(position)]-values[math.floor(position)])*(position%1)
    return dict(n=len(values),p50=statistics.median(values),p95=p95,maximum=values[-1])


def analyze(reports):
    buckets=defaultdict(list)
    duplicates=invalid=0
    seen=set()
    for report in reports:
        if (not isinstance(report,dict) or report.get('version') not in (1,2)
                or type(report.get('send')) is not bool or not isinstance(report.get('participants'),list)):
            invalid+=1
            continue
        fingerprint=hashlib.sha256(json.dumps(report,sort_keys=True,ensure_ascii=False).encode()).digest()
        if fingerprint in seen:
            duplicates+=1
            continue
        seen.add(fingerprint)
        runtime=report.get('runtime') or {}
        if not isinstance(runtime,dict):
            invalid+=1
            continue
        # Different measurement versions/runtime profiles are not pooled for attribution.
        key=(str(report.get('location','unknown')),report['send'],report['version'],
            str(runtime.get('python','unknown')),str(runtime.get('telethon','unknown')),
            str(runtime.get('crypto_backend','unknown')))
        buckets[key].append(report)
    cohorts=[]
    for (location,send,version,python,telethon,crypto),batch in sorted(buckets.items()):
        outcomes=Counter()
        rows=[]
        spreads=[]
        labels=defaultdict(list)
        complete=[r for r in batch if r.get('result')=='complete']
        for r in batch:
            outcomes.update(str(p.get('status','unknown')) for p in r['participants'] if isinstance(p,dict))
        expected='confirmed' if send else 'simulated'
        for r in complete:
            valid=[p for p in r['participants'] if isinstance(p,dict) and p.get('status')==expected]
            rows.extend(valid)
            arrivals=[p['open_request_to_dispatch_ms'] for p in valid if numeric(p.get('open_request_to_dispatch_ms'))]
            if len(arrivals)>=2:
                spreads.append(max(arrivals)-min(arrivals))
            for p in valid:
                labels[str(p.get('participant','unknown'))].append(p)
        def stats(items):
            return {metric:distribution([p.get(metric) for p in items]) for metric in METRICS}
        cohorts.append(dict(location=location,send=send,measurement_version=version,
            python=python,telethon=telethon,crypto_backend=crypto,reports=len(batch),complete_reports=len(complete),
            outcomes=dict(outcomes),metrics=stats(rows),
            within_run_arrival_spread_ms=distribution(spreads),
            participants={label:stats(items) for label,items in sorted(labels.items())},
            warning='Amostra pequena: colete pelo menos cinco execucoes completas.' if len(complete)<5
                else 'P95 em amostras pequenas e instavel; compare tambem mediana e cada execucao.'))
    return dict(cohorts=cohorts,duplicates_ignored=duplicates,invalid_reports=invalid,
        interpretation='Abertura->callback inclui a RPC de abertura; enqueue->resposta nao separa rede, Telegram e filas locais. Nenhuma metrica prova ganho de posicao em grupo real.')


def main():
    parser=argparse.ArgumentParser(description='Consolida relatorios privados do teste controlado.')
    parser.add_argument('--directory',type=Path,default=private_home()/'diagnostics'/'results')
    parser.add_argument('--location',help='Filtrar pelo ambiente identificado no teste.')
    args=parser.parse_args()
    reports=[]
    unreadable=0
    for path in sorted(args.directory.glob('queue-probe-*.json')):
        try:
            report=json.loads(path.read_text(encoding='utf-8'))
            if not args.location or isinstance(report,dict) and report.get('location')==args.location:
                reports.append(report)
        except (OSError,ValueError):
            unreadable+=1
    if not reports:
        print('Nenhum relatorio de experimento encontrado. Execute a bateria controlada primeiro.')
        return 2
    result=analyze(reports)
    result['unreadable_files']=unreadable
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0


if __name__=='__main__':raise SystemExit(main())
