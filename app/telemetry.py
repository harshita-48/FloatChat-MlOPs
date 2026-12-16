"""Structured JSONL inference, retry, and operational telemetry (never logs API keys)."""
import json
import math
import threading
from datetime import datetime, timezone
from pathlib import Path


class InferenceLogger:
    """Thread-safe append-only JSONL logger for chat, anomaly, and API telemetry."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def log(self, event: str, **fields) -> dict:
        record = {
            'timestamp': datetime.now(timezone.utc).isoformat(),
            'event': event,
            **fields,
        }
        line = json.dumps(record, default=str)
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open('a', encoding='utf-8') as handle:
                handle.write(line + '\n')
        return record


def summarize_logs(path: Path, limit: int = 5000) -> dict:
    """Compute latency, success-rate, retry, and token usage metrics from JSONL logs."""
    path = Path(path)
    if not path.exists():
        return {
            'total_events': 0,
            'by_event': {},
            'by_status': {},
            'success_rate': None,
            'retries_total': 0,
            'sql_repairs_total': 0,
            'fallbacks_total': 0,
            'tokens_total': 0,
            'avg_latency_ms': None,
            'p95_latency_ms': None,
            'models_observed': [],
        }

    records = []
    with path.open('r', encoding='utf-8') as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                records.append(json.loads(text))
            except json.JSONDecodeError:
                continue
    records = records[-limit:]

    by_event: dict[str, int] = {}
    by_status: dict[str, int] = {}
    latencies: list[float] = []
    retries = 0
    repairs = 0
    fallbacks = 0
    tokens = 0
    models: set[str] = set()

    for rec in records:
        ev = str(rec.get('event') or 'unknown')
        st = str(rec.get('status') or 'unknown')
        by_event[ev] = by_event.get(ev, 0) + 1
        by_status[st] = by_status.get(st, 0) + 1
        if isinstance(rec.get('elapsed_ms'), (int, float)) and math.isfinite(rec['elapsed_ms']):
            latencies.append(float(rec['elapsed_ms']))
        retries += int(rec.get('retries') or 0)
        repairs += int(rec.get('sql_repairs') or 0)
        if st == 'fallback' or rec.get('fallback_used'):
            fallbacks += 1
        tokens += int(rec.get('total_tokens') or 0)
        for key in ('response_model', 'requested_model'):
            if rec.get(key):
                models.add(str(rec[key]))

    latencies.sort()
    ok_count = sum(by_status.get(k, 0) for k in ('ok', 'clarification', 'fallback'))
    total = len(records)
    p95 = latencies[min(len(latencies) - 1, math.ceil(0.95 * len(latencies)) - 1)] if latencies else None

    return {
        'total_events': total,
        'by_event': by_event,
        'by_status': by_status,
        'success_rate': round(ok_count / total, 4) if total else None,
        'retries_total': retries,
        'sql_repairs_total': repairs,
        'fallbacks_total': fallbacks,
        'tokens_total': tokens,
        'avg_latency_ms': round(sum(latencies) / len(latencies), 2) if latencies else None,
        'p95_latency_ms': round(p95, 2) if p95 is not None else None,
        'models_observed': sorted(models),
    }
