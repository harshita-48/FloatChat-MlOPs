"""Local MLflow experiment tracking for Argo anomaly screening and NL2SQL evaluation."""
import json
import math
import time
from pathlib import Path

import mlflow
from fastapi.testclient import TestClient

from .anomalies import VARIABLES, AnomalyOptions, detect_anomalies
from .telemetry import summarize_logs

ANOMALY_EXPERIMENT = 'floatchat-anomaly-screening'
EVAL_EXPERIMENT = 'floatchat-nl2sql-eval'


def normalize_tracking_uri(tracking_uri: str | Path) -> str:
    value = str(tracking_uri)
    if value.startswith(('file:', 'http:', 'https:', 'sqlite:')):
        return value
    return Path(value).resolve().as_uri()


def log_anomaly_run(result: dict, *, tracking_uri: str | Path, run_name: str | None = None) -> str:
    """Log one executed anomaly screening result to local MLflow."""
    mlflow.set_tracking_uri(normalize_tracking_uri(tracking_uri))
    mlflow.set_experiment(ANOMALY_EXPERIMENT)

    meta = result.get('anomaly') or {}
    options = meta.get('options') or {}
    variable = options.get('variable', 'temperature_c')
    scale_floor = VARIABLES.get(variable, (None, None, 0.05))[2]
    assessed = int(meta.get('assessed') or 0)
    flagged = int(meta.get('flagged') or 0)
    name = run_name or f"{options.get('method', 'peers')}-{variable}-t{options.get('threshold', 3.5)}"

    with mlflow.start_run(run_name=name) as run:
        mlflow.set_tags({
            'project_type': 'external-api-hybrid',
            'engine': 'anomaly',
            'source': str(result.get('source') or result.get('source_label') or 'permanent'),
        })
        mlflow.log_params({
            'variable': variable,
            'method': options.get('method', 'peers'),
            'threshold': options.get('threshold', 3.5),
            'float_id': options.get('float_id') or 'all',
            'min_pressure': options.get('min_pressure', 0),
            'max_pressure': options.get('max_pressure', 12000),
            'scale_floor': scale_floor,
        })
        mlflow.log_metrics({
            'loaded_records': int(meta.get('loaded') or 0),
            'assessed_records': assessed,
            'flagged_records': flagged,
            'unassessed_records': int(meta.get('unassessed') or 0),
            'flagged_rate': round(flagged / assessed, 6) if assessed else 0.0,
            'elapsed_ms': float(result.get('elapsed_ms') or 0),
        })
        summary = {
            'answer': result.get('answer'),
            'status': meta.get('status'),
            'record_kind': meta.get('record_kind'),
            'top_candidates': result.get('rows', [])[:20],
        }
        mlflow.log_dict(summary, 'anomaly_summary.json')
        return run.info.run_id


def run_anomaly_sweep(
    conn,
    options_list: list[AnomalyOptions],
    source_label: str = 'the permanent ARGO collection',
    *,
    tracking_uri: str | Path,
    max_records: int = 1_000_000,
) -> list[dict]:
    """Execute a parameter sweep of anomaly detectors and log each run to MLflow."""
    runs = []
    for options in options_list:
        result = detect_anomalies(conn, options, source_label, max_records=max_records)
        result['source'] = 'permanent'
        run_id = log_anomaly_run(result, tracking_uri=tracking_uri)
        runs.append({
            'run_id': run_id,
            'options': options.model_dump(),
            'assessed': result['anomaly']['assessed'],
            'flagged': result['anomaly']['flagged'],
            'elapsed_ms': result['elapsed_ms'],
        })
    return runs


def run_nl2sql_evaluation(
    app,
    golden_items: list[dict],
    *,
    tracking_uri: str | Path,
    run_name: str = 'golden-eval',
) -> dict:
    """Evaluate /api/chat and /api/intelligence/* against a curated golden question set."""
    mlflow.set_tracking_uri(normalize_tracking_uri(tracking_uri))
    mlflow.set_experiment(EVAL_EXPERIMENT)

    latencies: list[float] = []
    outcomes = []
    passed = 0
    sql_valid = 0
    sql_total = 0

    with TestClient(app) as client:
        session = client.post('/api/session')
        session.raise_for_status()
        headers = {'X-Session-ID': session.json()['session_id']}
        ai_enabled = session.json().get('ai_enabled', False)
        model_name = session.json().get('model', 'example')

        for item in golden_items:
            t0 = time.perf_counter()
            resp = client.post(
                '/api/chat',
                headers=headers,
                json={'question': item['question'], 'source': 'permanent'},
            )
            dt_ms = round((time.perf_counter() - t0) * 1000, 2)
            latencies.append(dt_ms)
            body = resp.json()
            expected_kind = item.get('expected_kind', 'result')
            expected_engine = item.get('expected_engine')

            ok = resp.status_code == 200 and body.get('kind') == expected_kind
            if expected_engine and body.get('engine') != expected_engine:
                ok = False
            if expected_kind == 'result' and item.get('expect_non_empty', True):
                ok = ok and len(body.get('rows') or []) > 0
            if body.get('sql'):
                sql_total += 1
                if resp.status_code == 200:
                    sql_valid += 1
            if ok:
                passed += 1

            outcomes.append({
                'question': item['question'],
                'status_code': resp.status_code,
                'kind': body.get('kind'),
                'engine': body.get('engine'),
                'row_count': len(body.get('rows') or []),
                'elapsed_ms': dt_ms,
                'passed': ok,
            })

    latencies.sort()
    p95 = latencies[min(len(latencies) - 1, math.ceil(0.95 * len(latencies)) - 1)] if latencies else 0.0
    telemetry_summary = summarize_logs(app.state.telemetry.path)
    total = len(golden_items)

    with mlflow.start_run(run_name=run_name) as run:
        mlflow.set_tags({
            'project_type': 'external-api-hybrid',
            'mode': 'groq' if ai_enabled else 'example-and-local',
        })
        mlflow.log_params({
            'model': model_name if ai_enabled else 'curated-sql+local-anomaly',
            'ai_enabled': ai_enabled,
            'question_count': total,
        })
        mlflow.log_metrics({
            'eval_pass_rate': round(passed / total, 4) if total else 0.0,
            'sql_valid_rate': round(sql_valid / sql_total, 4) if sql_total else 1.0,
            'avg_latency_ms': round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
            'p95_latency_ms': round(p95, 2),
            'tokens_total': int(telemetry_summary.get('tokens_total') or 0),
        })
        mlflow.log_dict({'outcomes': outcomes, 'telemetry': telemetry_summary}, 'eval_results.json')
        return {
            'run_id': run.info.run_id,
            'passed': passed,
            'total': total,
            'eval_pass_rate': round(passed / total, 4) if total else 0.0,
            'avg_latency_ms': round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
            'p95_latency_ms': round(p95, 2),
            'outcomes': outcomes,
        }
