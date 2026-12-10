"""Offline, lossless export. Never called during a measured window."""
import csv
import json
import math
from pathlib import Path
import statistics
from collections import Counter

from .benchmark_engine import STRATEGIES, deltas


def lossless(value, key=''):
    if value is None:
        return None
    if isinstance(value, dict):
        return {k: lossless(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [lossless(v) for v in value]
    if key.endswith('_ns'):
        return str(value)
    return value


def percentile(values, p):
    """Nearest rank, ceil(p*n), preserving the tail for small samples."""
    return sorted(values)[max(0, math.ceil(p * len(values)) - 1)] if values else None


def summarize(rows):
    result = {}
    strategies = (*STRATEGIES, 'already_open') if any(r['strategy']=='already_open' for r in rows) else STRATEGIES
    for strategy in strategies:
        samples = [r for r in rows if r['strategy'] == strategy and not r['warmup']]
        successful = [r for r in samples if r['status'] == 'SUCCESS']
        within = [r for r in successful if r.get('action_ack_ns') is not None
                  and r.get('deadline_ns') is not None
                  and int(r['action_ack_ns']) <= int(r['deadline_ns'])]
        metrics = {}
        for name in deltas({}):
            values = [deltas(r)[name] for r in successful if deltas(r)[name] is not None]
            metrics[name] = dict(n=len(values), p50=percentile(values, .5),
                p90=percentile(values, .9), p95=percentile(values, .95),
                minimum=min(values) if values else None, maximum=max(values) if values else None,
                mean=statistics.mean(values) if values else None)
        calls = sum(sum(r.get('calls', {}).values()) for r in samples)
        result[strategy] = dict(started=len(samples), outcomes=dict(Counter(r['status'] for r in samples)),
            success_within_deadline=len(within), denominator=len(samples),
            success_rate=len(within)/len(samples) if samples else None,
            calls=calls, calls_per_success=calls/len(successful) if successful else None,
            polls=sum(r['poll_count'] for r in samples),
            winners=dict(Counter(r['detection_source'] for r in successful)),
            ambiguous=sum(r['status'] == 'UNKNOWN_OUTCOME' for r in samples),
            duplicate_candidates=sum(r['duplicate_candidate_count'] for r in samples),
            duplicate_messages=sum(r.get('duplicate_message_count') or 0 for r in samples),
            unverified_messages=sum(r.get('duplicate_message_count') is None for r in samples),
            overflow=sum(r['telemetry_overflow_count'] for r in samples), metrics=metrics)
    return result


def write_summary(folder, manifest, rows):
    summary = summarize(rows)
    lines = ['# Benchmark local do Queuebot', '',
             f"Execução: {manifest['run_id']}. Estado: {manifest.get('status', 'unknown')}.", '',
             'Percentis: nearest rank (ceil(p*n)). Aquecimento separado; latências condicionadas a SUCCESS.',
             'Com poucas amostras, p95 é apenas descritivo e instável; uma rodada não demonstra vantagem.',
             'Timestamps *_ns são strings decimais, sem perda de precisão em JavaScript.', '',
             '| Estratégia | Iniciadas | Sucesso no prazo | Falhas/estados | Consultas | p95 reação (ms) | p95 conclusão (ms) |',
             '| --- | ---: | --- | --- | ---: | ---: | ---: |']
    for name, data in summary.items():
        fmt = lambda v: '—' if v is None else f'{v:.3f}'
        lines.append(f"| {name} | {data['started']} | {data['success_within_deadline']}/{data['denominator']} | "
                     f"{json.dumps(data['outcomes'], ensure_ascii=False)} | {data['polls']} | "
                     f"{fmt(data['metrics']['reaction_ms']['p95'])} | {fmt(data['metrics']['completion_ms']['p95'])} |")
    lines += ['', f"Planejadas (inclui aquecimento): {manifest.get('planned_trials', '—')}; "
              f"registradas: {len(rows)}.", '',
              'T0 é solicitação local; T4 é retorno da API. Nenhum deles é o instante de inserção no servidor.',
              'Delta negativo entre observação e ack administrativo é válido. Timeouts não viram amostras de latência.',
              'Não há p99 nem declaração de vencedora: definir metas do produto e avaliar variabilidade antes de escolher.',
              'Histórico de reconciliação limitado a 100 mensagens: janela incompleta permanece inconclusiva.',
              'Chamadas são invocações da aplicação; tráfego interno e retries internos não observáveis não são contados.',
              'Comparação por blocos disponível em trials.csv; sem inferência estatística automática.', '',
              '## Custos, concorrência e observabilidade', '']
    for name, data in summary.items():
        lines.append(f"- {name}: {data['calls']} chamadas; chamadas/sucesso={data['calls_per_success']}; "
                     f"vitórias={data['winners']}; candidatos repetidos={data['duplicate_candidates']}; "
                     f"mensagens extras={data['duplicate_messages']}; verificações ausentes={data['unverified_messages']}; "
                     f"eventos perdidos={data['overflow']}; inconclusivas={data['ambiguous']}.")
    lines += ['', '## Comparação pareada por bloco', '',
              'Diferenças em ms contra reactive; negativo favorece a alternativa. Só pares confirmados, sem aquecimento.']
    measured = [r for r in rows if not r['warmup']]
    for strategy in ('active_limited', 'hybrid'):
        for metric in ('reaction_ms', 'completion_ms'):
            differences = []
            for block in sorted({r['block_id'] for r in measured}):
                pair = {r['strategy']:r for r in measured if r['block_id']==block and r['status']=='SUCCESS'}
                if 'reactive' in pair and strategy in pair:
                    baseline, alternative = deltas(pair['reactive'])[metric], deltas(pair[strategy])[metric]
                    if baseline is not None and alternative is not None:
                        differences.append(alternative-baseline)
            value = f'{statistics.median(differences):.3f}' if differences else '—'
            lines.append(f'- {strategy}, {metric}: {len(differences)} pares; mediana da diferença={value}.')
    lines += ['', '## Encerramento', '',
              f"Restauração: {manifest.get('restoration', 'não executada')}. "
              f"Motivo: {manifest.get('stop_reason') or '—'}."]
    (folder/'summary.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    (folder/'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    return summary


def export(folder, manifest, trials):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    rows = [t.record() for t in trials]
    (folder/'manifest.json').write_text(json.dumps(lossless(manifest), ensure_ascii=False, indent=2), encoding='utf-8')
    with (folder/'trials.jsonl').open('w', encoding='utf-8') as f:
        for row in rows:
            f.write(json.dumps(lossless(row), ensure_ascii=False)+'\n')
    with (folder/'events.jsonl').open('w', encoding='utf-8') as f:
        for trial in trials:
            for event in trial.events:
                f.write(json.dumps(lossless(event), ensure_ascii=False)+'\n')
    with (folder/'trials.csv').open('w', encoding='utf-8-sig', newline='') as f:
        keys = [k for k in (rows[0] if rows else {}) if k != 'calls']
        writer = csv.DictWriter(f, fieldnames=keys + list(deltas({})))
        writer.writeheader()
        for row in rows:
            writer.writerow({**{k: lossless(row[k], k) for k in keys}, **deltas(row)})
    write_summary(folder, manifest, rows)


def report(folder):
    folder = Path(folder)
    manifest = json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
    rows = [json.loads(line) for line in (folder/'trials.jsonl').read_text(encoding='utf-8').splitlines() if line]
    return write_summary(folder, manifest, rows)
