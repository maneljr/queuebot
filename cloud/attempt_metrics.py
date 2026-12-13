"""Build a compact diagnostic trace after a scheduled round has stopped."""
from math import ceil
from statistics import median


def distribution(values):
    if not values:
        return None
    ordered = sorted(values)
    return dict(count=len(values), median_ms=round(median(ordered), 6),
                p95_ms=ordered[ceil(.95 * len(values)) - 1], max_ms=ordered[-1],
                last_ms=values[-1])


def summarize(result):
    attempts = result.get('attempts')
    if not attempts:
        return None
    first = attempts[0]['request_ns']
    start = result.get('first_offset_ms')
    previous = None
    rows, refusals, gaps = [], [], []
    for attempt in attempts:
        sent = attempt['request_ns']
        end = attempt['ack_ns'] if attempt['ack_ns'] is not None else attempt['error_ns']
        duration = (end - sent) / 1e6 if end is not None else None
        gap = (sent - previous) / 1e6 if previous is not None else None
        if gap is not None:
            gaps.append(gap)
        previous = None
        if attempt['outcome'] == 'refused_closed' and duration is not None:
            refusals.append(duration)
            previous = end
        rows.append(dict(elapsed_ms=(sent-first)/1e6, duration_ms=duration,
                         gap_ms=gap, outcome=attempt['outcome'], error=attempt['error_type']))
    accepted = rows[-1]['outcome'] == 'accepted'
    return dict(version=1, first_offset_ms=start, window_delay_ms=result.get('window_delay_ms'),
                accepted_offset_ms=round(start + rows[-1]['elapsed_ms'], 6)
                if accepted and start is not None else None,
                refusal=distribution(refusals), gap=distribution(gaps), attempts=rows)
