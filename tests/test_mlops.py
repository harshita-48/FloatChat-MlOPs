import json
import sqlite3
from contextlib import closing

import httpx
import mlflow
import pytest

from app.anomalies import AnomalyOptions
from app.config import Settings
from app.database import initialize, insert_rows
from app.llm import GroqClient, ModelError
from app.main import create_app
from app.mlflow_tracking import (
    ANOMALY_EXPERIMENT,
    EVAL_EXPERIMENT,
    normalize_tracking_uri,
    run_anomaly_sweep,
    run_nl2sql_evaluation,
)
from app.netcdf import parse_netcdf
from app.telemetry import InferenceLogger, summarize_logs
from conftest import session_headers


def test_intelligence_endpoints_return_valid_non_empty_results(app_client, make_nc):
    app, client = app_client
    h = session_headers(client)

    # Latest observation on permanent collection
    latest = client.post('/api/intelligence/latest', headers=h, json={'source': 'permanent'})
    assert latest.status_code == 200
    obs = latest.json()['observation']
    assert obs['float_id'] == '2900001'
    assert obs['temperature_c'] == 1.0
    assert obs['pressure_dbar'] == 0.0

    # Depth explorer
    depth = client.post(
        '/api/intelligence/depth',
        headers=h,
        json={'source': 'permanent', 'variable': 'temperature_c', 'max_pressure': 500},
    )
    assert depth.status_code == 200
    assert len(depth.json()['rows']) == 3
    assert 'dbar' in depth.json()['axis_note']

    # Scientific report
    report = client.post('/api/intelligence/report', headers=h, json={'source': 'permanent'})
    assert report.status_code == 200
    rbody = report.json()
    assert rbody['coverage']['observations'] == 3
    assert rbody['summary']['mean_temperature_c'] == 2.0
    assert len(rbody['limitations']) >= 3

    # Multi-float comparison in isolated upload workspace
    up = client.put(
        '/api/upload',
        params={'filename': 'cmp.nc'},
        headers={**h, 'Content-Type': 'application/octet-stream'},
        content=make_nc(temperatures=(12, 14, 16)),
    )
    assert up.status_code == 200
    uid = up.json()['id']

    cmp_resp = client.post(
        '/api/intelligence/compare',
        headers=h,
        json={'source': 'upload', 'upload_id': uid, 'float_ids': ['2900001', '9999999']},
    )
    assert cmp_resp.status_code == 200
    rows = cmp_resp.json()['rows']
    assert len(rows) == 1 and rows[0]['mean_temperature_c'] == 14.0


def test_groq_retry_backoff_and_model_version_metadata():
    attempts = []
    sleeps = []

    def handler(request):
        attempts.append(request)
        if len(attempts) == 1:
            return httpx.Response(429, json={'error': 'rate limit'})
        if len(attempts) == 2:
            return httpx.Response(503, json={'error': 'temporary unavailable'})
        return httpx.Response(
            200,
            json={
                'id': 'chatcmpl-test-123',
                'model': 'openai/gpt-oss-120b',
                'system_fingerprint': 'fp_abc123',
                'usage': {'prompt_tokens': 120, 'completion_tokens': 45, 'total_tokens': 165},
                'choices': [{'message': {'content': json.dumps({'sql': 'SELECT 1', 'chart': 'none'})}}],
            },
        )

    client = GroqClient(
        'secret-key',
        'openai/gpt-oss-120b',
        transport=httpx.MockTransport(handler),
        max_retries=2,
        backoff_base=0.25,
        sleep_fn=sleeps.append,
    )
    out = client.complete('sys', {'q': 'test'})
    assert out['sql'] == 'SELECT 1'
    assert len(attempts) == 3
    assert len(sleeps) == 2 and sleeps[1] > sleeps[0]
    assert client.last_meta['response_model'] == 'openai/gpt-oss-120b'
    assert client.last_meta['total_tokens'] == 165
    assert client.last_meta['retries'] == 2

    # 401 should fail immediately without retrying
    auth_calls = []
    bad_client = GroqClient(
        'bad-key',
        'openai/gpt-oss-120b',
        transport=httpx.MockTransport(lambda req: (auth_calls.append(req), httpx.Response(401))[1]),
        max_retries=2,
        sleep_fn=lambda _: None,
    )
    with pytest.raises(ModelError, match='rejected'):
        bad_client.complete('sys', {'q': 'test'})
    assert len(auth_calls) == 1


def test_structured_inference_logging_and_metrics_endpoint(tmp_path, make_nc):
    from app.database import ingest

    db_path = tmp_path / 'perm.sqlite3'
    log_dir = tmp_path / 'logs'
    settings = Settings(database=db_path, api_key='', log_dir=log_dir)
    ingest(db_path, parse_netcdf(make_nc(temperatures=(10, 20, 30)), 'perm.nc'))

    app = create_app(settings)
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            payload = {'sql': 'SELECT AVG(temperature_c) AS mean_temp FROM observations', 'chart': 'none'}
            return httpx.Response(
                200,
                json={
                    'id': 'cmpl-1',
                    'model': 'openai/gpt-oss-120b',
                    'usage': {'prompt_tokens': 50, 'completion_tokens': 20, 'total_tokens': 70},
                    'choices': [{'message': {'content': json.dumps(payload)}}],
                },
            )
        # Fail summarization to verify fallback logging
        return httpx.Response(503)

    app.state.client_factory = lambda key, model: GroqClient(
        key, model, transport=httpx.MockTransport(handler), max_retries=0, sleep_fn=lambda _: None
    )

    from fastapi.testclient import TestClient

    with TestClient(app) as client:
        h = session_headers(client)
        # 1. Example query
        r1 = client.post('/api/chat', headers=h, json={'question': 'Summarize this dataset', 'source': 'permanent'})
        assert r1.status_code == 200
        # 2. Groq query that falls back to factual summary
        client.put('/api/settings', headers=h, json={'api_key': 'gsk_super_secret_should_not_log', 'model': 'openai/gpt-oss-120b'})
        r2 = client.post('/api/chat', headers=h, json={'question': 'Average temp?', 'source': 'permanent'})
        assert r2.status_code == 200
        assert any('AI explanation was unavailable' in w for w in r2.json()['warnings'])
        # 3. Anomaly scan
        r3 = client.post('/api/anomalies', headers=h, json={'source': 'permanent', 'options': {'method': 'peers'}})
        assert r3.status_code == 200

        metrics_resp = client.get('/api/metrics')
        assert metrics_resp.status_code == 200
        tele = metrics_resp.json()['telemetry']
        assert tele['total_events'] == 3
        assert tele['fallbacks_total'] == 1
        assert tele['tokens_total'] == 70
        assert 'openai/gpt-oss-120b' in tele['models_observed']

    log_text = (log_dir / 'inference.jsonl').read_text(encoding='utf-8')
    assert 'gsk_super_secret_should_not_log' not in log_text
    assert len(log_text.strip().splitlines()) == 3


def test_local_mlflow_tracking_anomaly_and_eval(tmp_path, make_nc):
    from app.database import ingest

    db_path = tmp_path / 'perm.sqlite3'
    log_dir = tmp_path / 'logs'
    tracking_uri = normalize_tracking_uri(tmp_path / 'mlruns')
    settings = Settings(database=db_path, api_key='', log_dir=log_dir, mlflow_tracking_uri=tracking_uri)
    ingest(db_path, parse_netcdf(make_nc(temperatures=(10, 20, 30)), 'perm.nc'))

    # 1. Anomaly sweep in MLflow
    with closing(sqlite3.connect(db_path)) as conn:
        runs = run_anomaly_sweep(
            conn,
            [AnomalyOptions(variable='temperature_c', method='peers', threshold=3.5)],
            tracking_uri=tracking_uri,
        )
    assert len(runs) == 1

    # 2. Golden NL2SQL evaluation in MLflow
    app = create_app(settings)
    golden = [
        {'question': 'Summarize this dataset', 'expected_kind': 'result', 'expected_engine': 'example', 'expect_non_empty': True},
        {'question': 'Find temperature anomalies', 'expected_kind': 'result', 'expected_engine': 'anomaly', 'expect_non_empty': False},
        {'question': 'What is the temperature at 500 metres depth?', 'expected_kind': 'clarification', 'expect_non_empty': False},
    ]
    eval_out = run_nl2sql_evaluation(app, golden, tracking_uri=tracking_uri, run_name='unit-eval')
    assert eval_out['eval_pass_rate'] == 1.0

    mlflow.set_tracking_uri(tracking_uri)
    client = mlflow.tracking.MlflowClient(tracking_uri=tracking_uri)
    exp_anom = client.get_experiment_by_name(ANOMALY_EXPERIMENT)
    exp_eval = client.get_experiment_by_name(EVAL_EXPERIMENT)
    assert exp_anom is not None and exp_eval is not None
    assert len(client.search_runs([exp_anom.experiment_id])) == 1
    eval_runs = client.search_runs([exp_eval.experiment_id])
    assert len(eval_runs) == 1
    assert eval_runs[0].data.metrics['eval_pass_rate'] == 1.0
