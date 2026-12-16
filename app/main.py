import asyncio
import secrets
import time
from contextlib import asynccontextmanager, nullcontext, suppress
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .anomalies import ANOMALY_EXAMPLES, AnomalyOptions, detect_anomalies
from .config import ROOT, Settings
from .database import QueryError, dataset_stats, execute_query, initialize_permanent, permanent_connection
from .examples import EXAMPLES
from .discovery import ActivateFile, ArgoDiscovery, DiscoveryError, FileSelection, RegionSearch
from .llm import GroqClient, ModelError, fallback_summary, make_plan
from .netcdf import DataError, parse_netcdf
from .schema import COLUMNS
from .sessions import SessionError, SessionStore, WorkspaceError
from .telemetry import InferenceLogger, summarize_logs


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    source: Literal['permanent', 'upload']
    upload_id: str | None = None


class Credentials(BaseModel):
    api_key: str = Field(default='', max_length=500)
    model: str = Field(default='openai/gpt-oss-120b', min_length=1, max_length=120, pattern=r'^[a-zA-Z0-9_./-]+$')


class AnomalyRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    source: Literal['permanent', 'upload']
    upload_id: str | None = None
    options: AnomalyOptions = Field(default_factory=AnomalyOptions)


class WorkspaceRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    source: Literal['permanent', 'upload'] = 'permanent'
    upload_id: str | None = None


class CompareRequest(WorkspaceRequest):
    float_ids: list[str] = Field(min_length=2, max_length=8)


class DepthRequest(WorkspaceRequest):
    float_id: str | None = Field(default=None, max_length=32)
    variable: Literal['temperature_c', 'salinity_psu'] = 'temperature_c'
    max_pressure: float = Field(default=2000, ge=0, le=12000)



def create_app(settings=None):
    settings = settings or Settings()
    store = SessionStore(settings)

    @asynccontextmanager
    async def lifespan(app):
        initialize_permanent(settings.database)

        async def reap():
            while True:
                await asyncio.sleep(15)
                await run_in_threadpool(store.cleanup)

        task = asyncio.create_task(reap())
        yield
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        store.cleanup(all_sessions=True)

    app = FastAPI(title='FloatChat', version='2.1.0', lifespan=lifespan)
    telemetry = InferenceLogger(settings.log_dir / 'inference.jsonl')
    app.state.settings = settings
    app.state.sessions = store
    app.state.telemetry = telemetry
    app.state.client_factory = GroqClient
    app.state.discovery = ArgoDiscovery()
    app.state.upload_lock = asyncio.Lock()
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=['localhost', '127.0.0.1', '[::1]', 'testserver'])

    @app.middleware('http')
    async def headers_and_origin(request, call_next):
        origin = request.headers.get('origin')
        if origin and urlparse(origin).netloc != request.headers.get('host'):
            return JSONResponse({'detail': 'Cross-origin access is not allowed.'}, status_code=403)
        if request.url.path.startswith('/api/') and request.method in ('POST', 'PUT') and request.url.path != '/api/upload':
            try:
                declared_length = int(request.headers.get('content-length', '0') or 0)
            except ValueError:
                return JSONResponse({'detail': 'Invalid content length.'}, status_code=400)
            if declared_length > 16_384:
                return JSONResponse({'detail': 'Request is too large.'}, status_code=413)
        response = await call_next(request)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'"
        if request.url.path in ('/docs', '/redoc'):
            response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; style-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; img-src 'self' data: https://fastapi.tiangolo.com; connect-src 'self'; frame-ancestors 'none'; worker-src blob:; base-uri 'self'"
        if request.url.path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-store'
        return response

    @app.exception_handler(SessionError)
    async def session_error(request, exc):
        return JSONResponse({'detail': str(exc)}, status_code=410)

    @app.exception_handler(DataError)
    async def data_error(request, exc):
        return JSONResponse({'detail': str(exc)}, status_code=422)

    @app.exception_handler(ModelError)
    async def model_error(request, exc):
        return JSONResponse({'detail': str(exc)}, status_code=502)

    @app.exception_handler(QueryError)
    async def query_error(request, exc):
        return JSONResponse({'detail': str(exc)}, status_code=422)

    @app.exception_handler(DiscoveryError)
    async def discovery_error(request, exc):
        return JSONResponse({'detail': str(exc)}, status_code=502)

    @app.exception_handler(WorkspaceError)
    async def workspace_error(request, exc):
        return JSONResponse({'detail': str(exc)}, status_code=409)

    def permanent_stats():
        with permanent_connection(settings.database) as conn:
            return dataset_stats(conn)

    def session_payload(session):
        return {'session_id': session.token, 'upload': session.upload, 'pending': session.pending,
                'ai_enabled': bool(session.api_key or settings.api_key),
                'model': session.model or settings.model,
                'session_minutes': settings.session_seconds // 60,
                'max_upload_mb': settings.max_upload_bytes // (1024 * 1024)}

    @app.get('/api/health')
    def health():
        return {'status': 'ok', 'service': 'FloatChat'}

    @app.get('/api/metrics')
    def metrics():
        return {
            'service': 'FloatChat',
            'model': settings.model,
            'telemetry': summarize_logs(telemetry.path),
            'dataset': permanent_stats(),
        }

    @app.post('/api/session')
    def create_session():
        return session_payload(store.create())

    @app.get('/api/session')
    def get_session(x_session_id: str = Header()):
        session = store.get(x_session_id)
        with session.lock:
            return session_payload(session)

    @app.delete('/api/session')
    def delete_session(x_session_id: str = Header()):
        store.remove(store.get(x_session_id))
        return {'deleted': True}

    @app.put('/api/settings')
    def configure(credentials: Credentials, x_session_id: str = Header()):
        session = store.get(x_session_id)
        with session.lock:
            session.api_key = credentials.api_key.strip()
            session.model = credentials.model
            return {'ai_enabled': bool(session.api_key or settings.api_key), 'model': session.model}

    @app.get('/api/catalog')
    def catalog():
        with permanent_connection(settings.database) as conn:
            stats = dataset_stats(conn)
            files = [dict(row) for row in conn.execute('SELECT filename, rows, imported_at, origin FROM imports ORDER BY imported_at DESC')]
        return {'stats': stats, 'files': files, 'columns': COLUMNS,
                'examples': [e['question'] for e in EXAMPLES] + ANOMALY_EXAMPLES}

    @app.get('/api/overview')
    def overview(source: Literal['permanent', 'upload'] = 'permanent', x_session_id: str = Header()):
        session = store.get(x_session_id)
        with session.lock:
            if source == 'upload' and not session.connection:
                raise HTTPException(409, 'Upload an Argo .nc file first.')
            context = permanent_connection(settings.database) if source == 'permanent' else nullcontext(session.connection)
            with context as conn:
                stats = dataset_stats(conn)
                points = execute_query(conn, EXAMPLES[1]['sql'])
        return {'stats': stats, 'points': points['rows']}

    @app.put('/api/upload')
    async def upload(request: Request, filename: str, x_session_id: str = Header()):
        session = store.get(x_session_id)
        filename = Path(filename.replace('\\', '/')).name
        if not filename.lower().endswith('.nc') or len(filename) > 180:
            raise HTTPException(422, 'Choose an Argo profile file ending in .nc (filename at most 180 characters).')
        try:
            size = int(request.headers.get('content-length', '0'))
        except ValueError:
            raise HTTPException(400, 'Invalid content length.')
        if size > settings.max_upload_bytes:
            raise HTTPException(413, 'This file exceeds the upload size limit.')
        if app.state.upload_lock.locked():
            raise HTTPException(429, 'Another file is being processed. Please try again in a moment.')
        async with app.state.upload_lock:
            content = bytearray()
            try:
                async with asyncio.timeout(60):
                    async for chunk in request.stream():
                        if len(content) + len(chunk) > settings.max_upload_bytes:
                            raise HTTPException(413, 'This file exceeds the upload size limit.')
                        content.extend(chunk)
            except TimeoutError:
                raise HTTPException(408, 'Upload timed out. Please try again.')
            parsed = await run_in_threadpool(parse_netcdf, bytes(content), filename, settings.max_rows)
            content.clear()
            # Recheck that the session wasn't removed while parsing.
            store.get(x_session_id)
            result = await run_in_threadpool(store.install_upload, session, parsed)
        return result

    @app.get('/api/global-latest')
    def global_latest(x_session_id: str = Header()):
        # This is a live catalogue lookup, separate from the permanent sample database.
        store.get(x_session_id)
        candidates = app.state.discovery.latest_global_candidates(days=30, limit=20)
        failures = 0
        for candidate in candidates:
            try:
                content, filename, origin = app.state.discovery.download(candidate, 'profile',
                                                                           settings.max_upload_bytes)
                parsed = parse_netcdf(content, filename, settings.max_rows)
                del content
                idx = {name: i for i, name in enumerate(COLUMNS)}
                paired = []
                for row in parsed.rows:
                    temp, pres = row[idx['temperature_c']], row[idx['pressure_dbar']]
                    if temp is None or pres is None:
                        continue
                    paired.append({
                        'pressure_dbar': pres, 'temperature_c': temp,
                        'pressure_qc': row[idx['pressure_qc']],
                        'temperature_qc': row[idx['temperature_qc']],
                        'level_index': row[idx['level_index']]
                    })
                if not paired:
                    failures += 1
                    continue
                # Keep the complete vertical profile; values are paired at the same level.
                paired.sort(key=lambda x: (x['pressure_dbar'], x['level_index']))
                return {
                    'status': 'ok',
                    'label': 'Latest available global Argo observation',
                    'float_id': candidate['float_id'],
                    'profile_time': candidate['profile_time'],
                    'latitude': candidate['latitude'], 'longitude': candidate['longitude'],
                    'cycle_number': next((r[idx['cycle_number']] for r in parsed.rows if r[idx['cycle_number']] is not None), None),
                    'measurements': paired,
                    'measurement_count': len(paired),
                    'source': 'Ifremer Argo GDAC profile index and NetCDF profile',
                    'source_url': origin,
                    'checked_at': __import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat(),
                    'quality_note': 'Only temperature and pressure values with Argo QC flags 1 or 2 are included.',
                    'skipped_newer_profiles': failures
                }
            except (DiscoveryError, DataError):
                failures += 1
                continue
        raise HTTPException(502, 'Could not retrieve a usable recent global profile. Please refresh and try again.')

    @app.post('/api/discovery/search')
    def discover(body: RegionSearch, x_session_id: str = Header()):
        session = store.get(x_session_id)
        revision = secrets.token_urlsafe(16)
        with session.lock:
            session.discovery_revision = revision
            session.choices = {}
            session.discard_pending()
        result = app.state.discovery.search(body)
        store.get(x_session_id)
        with session.lock:
            if session.discovery_revision != revision:
                raise HTTPException(409, 'A newer region search replaced this one.')
            for choice in result['floats']:
                choice['choice_id'] = secrets.token_urlsafe(16)
                session.choices[choice['choice_id']] = dict(choice)
                choice.pop('path', None)
        return result

    @app.post('/api/discovery/prepare')
    async def prepare(body: FileSelection, x_session_id: str = Header()):
        session = store.get(x_session_id)
        if app.state.upload_lock.locked():
            raise HTTPException(429, 'Another file is being prepared. Please retry in a moment.')
        async with app.state.upload_lock:
            with session.lock:
                choice = session.choices.get(body.choice_id)
                if not choice:
                    raise HTTPException(409, 'This float is not in your current search. Search again.')
                revision = secrets.token_urlsafe(16)
                session.discovery_revision = revision
                session.discard_pending()
            content, filename, origin = await run_in_threadpool(
                app.state.discovery.download, choice, body.scope, settings.max_upload_bytes)
            parsed = await run_in_threadpool(parse_netcdf, content, filename, settings.max_rows)
            del content
            if {row[1] for row in parsed.rows} != {choice['float_id']}:
                raise DiscoveryError('The downloaded file does not match the selected float.')
            store.get(x_session_id)
            provenance = {'url': origin, 'scope': body.scope, 'float_id': choice['float_id'],
                          'region_first_observed': choice['first_observed'],
                          'region_last_observed': choice['last_observed']}
            return await run_in_threadpool(store.install_upload, session, parsed,
                                           staged=True, provenance=provenance, revision=revision)

    @app.post('/api/discovery/upload')
    def activate(body: ActivateFile, x_session_id: str = Header()):
        return store.activate(store.get(x_session_id), body.ready_id)

    @app.delete('/api/discovery/selection')
    def clear_selection(x_session_id: str = Header()):
        session = store.get(x_session_id)
        with session.lock:
            session.discovery_revision = secrets.token_urlsafe(16)
            session.discard_pending()
        return {'deleted': True}

    @app.delete('/api/upload')
    def remove_upload(x_session_id: str = Header()):
        session = store.get(x_session_id)
        with session.lock:
            session.discard_upload()
            session.discard_pending()
            session.discovery_revision = secrets.token_urlsafe(16)
        return {'deleted': True}

    @app.delete('/api/history')
    def clear_history(source: Literal['permanent', 'upload'], x_session_id: str = Header()):
        session = store.get(x_session_id)
        with session.lock:
            session.history[source] = []
        return {'deleted': True}

    def check_upload(session, source, upload_id):
        if source == 'upload':
            if not session.connection or not session.upload:
                raise HTTPException(409, 'No temporary file is loaded. Upload your .nc file first.')
            if upload_id != session.upload['id']:
                raise HTTPException(409, 'The uploaded file changed. Refresh its details before asking again.')

    def anomaly_result(conn, options, session, source, upload_id, question):
        label = 'the permanent ARGO collection' if source == 'permanent' else session.upload['filename']
        result = detect_anomalies(conn, options, label, max_records=settings.max_anomaly_records)
        result.update(source=source, upload_id=upload_id if source == 'upload' else None)
        if source == 'upload':
            result['warnings'] = list(session.upload['warnings'])
        history = session.history[source]
        history.append({'question': question, 'analysis_options': options.model_dump(),
                        'analysis_summary': result['answer']})
        del history[:-6]
        anomaly_meta = result.get('anomaly') or {}
        telemetry.log(
            'anomaly',
            source=source,
            engine='anomaly',
            status='ok',
            variable=options.variable,
            method=options.method,
            threshold=options.threshold,
            assessed=anomaly_meta.get('assessed', 0),
            flagged=anomaly_meta.get('flagged', 0),
            unassessed=anomaly_meta.get('unassessed', 0),
            elapsed_ms=result.get('elapsed_ms', 0),
        )
        if settings.mlflow_live:
            try:
                from .mlflow_tracking import log_anomaly_run
                log_anomaly_run(result, tracking_uri=settings.mlflow_tracking_uri)
            except Exception:
                pass
        return result

    @app.post('/api/anomalies')
    def anomalies(body: AnomalyRequest, x_session_id: str = Header()):
        session = store.get(x_session_id)
        with session.lock:
            check_upload(session, body.source, body.upload_id)
            context = permanent_connection(settings.database) if body.source == 'permanent' else nullcontext(session.connection)
            with context as conn:
                return anomaly_result(conn, body.options, session, body.source, body.upload_id,
                                      f'Anomaly scan: {body.options.variable}, {body.options.method}')

    def workspace_connection(body, session):
        check_upload(session, body.source, body.upload_id)
        return permanent_connection(settings.database) if body.source == 'permanent' else nullcontext(session.connection)

    @app.post('/api/intelligence/latest')
    def latest_observation(body: WorkspaceRequest, x_session_id: str = Header()):
        session = store.get(x_session_id)
        with session.lock:
            with workspace_connection(body, session) as conn:
                conn.row_factory = __import__('sqlite3').Row
                row = conn.execute('''SELECT float_id, profile_id, cycle_number, profile_time, latitude, longitude,
                    pressure_dbar, temperature_c, salinity_psu, oxygen_umol_kg, temperature_qc, salinity_qc
                    FROM observations WHERE profile_time IS NOT NULL AND (temperature_c IS NOT NULL OR salinity_psu IS NOT NULL)
                    ORDER BY profile_time DESC, profile_id DESC, pressure_dbar ASC LIMIT 1''').fetchone()
                return {'observation': dict(row) if row else None,
                        'note': 'Latest available quality-controlled Argo measurement in this selected dataset; not necessarily a real-time or today measurement.',
                        'source': body.source}

    @app.post('/api/intelligence/compare')
    def compare_floats(body: CompareRequest, x_session_id: str = Header()):
        session = store.get(x_session_id)
        ids = list(dict.fromkeys(v.strip() for v in body.float_ids if v.strip()))
        if len(ids) < 2:
            raise HTTPException(422, 'Enter at least two different float IDs.')
        if len(ids) > 8:
            raise HTTPException(422, 'Compare up to eight floats at a time.')
        with session.lock:
            with workspace_connection(body, session) as conn:
                conn.row_factory = __import__('sqlite3').Row
                placeholders = ','.join('?' for _ in ids)
                rows = conn.execute(f'''SELECT float_id, COUNT(DISTINCT profile_id) AS profiles,
                    COUNT(temperature_c) AS temperature_readings, ROUND(AVG(temperature_c),3) AS mean_temperature_c,
                    ROUND(MIN(temperature_c),3) AS min_temperature_c, ROUND(MAX(temperature_c),3) AS max_temperature_c,
                    COUNT(salinity_psu) AS salinity_readings, ROUND(AVG(salinity_psu),3) AS mean_salinity_psu,
                    MAX(profile_time) AS latest_observation
                    FROM observations WHERE float_id IN ({placeholders}) GROUP BY float_id ORDER BY float_id''', ids).fetchall()
                return {'rows':[dict(r) for r in rows], 'requested':ids, 'source':body.source,
                        'note':'Means summarize available quality-controlled readings and are not latest individual measurements.'}

    @app.post('/api/intelligence/depth')
    def depth_explorer(body: DepthRequest, x_session_id: str = Header()):
        session = store.get(x_session_id)
        variable = body.variable
        with session.lock:
            with workspace_connection(body, session) as conn:
                conn.row_factory = __import__('sqlite3').Row
                where = 'pressure_dbar IS NOT NULL AND pressure_dbar BETWEEN 0 AND ? AND '+variable+' IS NOT NULL'
                params = [body.max_pressure]
                if body.float_id:
                    where += ' AND float_id = ?'; params.append(body.float_id.strip())
                rows = conn.execute(f'''SELECT CAST(ROUND(pressure_dbar/50.0)*50 AS INTEGER) AS pressure_bin_dbar,
                    ROUND(AVG({variable}),4) AS mean_value, COUNT({variable}) AS sample_count
                    FROM observations WHERE {where} GROUP BY pressure_bin_dbar ORDER BY pressure_bin_dbar LIMIT 250''', params).fetchall()
                return {'variable':variable,'float_id':body.float_id,'rows':[dict(r) for r in rows],
                        'axis_note':'Pressure is reported in dbar, not metres of depth. Values are 50 dbar bins.', 'source':body.source}

    @app.post('/api/intelligence/report')
    def scientific_report(body: WorkspaceRequest, x_session_id: str = Header()):
        session = store.get(x_session_id)
        with session.lock:
            with workspace_connection(body, session) as conn:
                stats = dataset_stats(conn)
                conn.row_factory = __import__('sqlite3').Row
                latest = conn.execute('''SELECT float_id, profile_time, latitude, longitude, pressure_dbar,
                    temperature_c, salinity_psu FROM observations WHERE profile_time IS NOT NULL
                    AND (temperature_c IS NOT NULL OR salinity_psu IS NOT NULL)
                    ORDER BY profile_time DESC, profile_id DESC LIMIT 1''').fetchone()
                means = conn.execute('''SELECT COUNT(temperature_c) AS temperature_samples, ROUND(AVG(temperature_c),3) AS mean_temperature_c,
                    COUNT(salinity_psu) AS salinity_samples, ROUND(AVG(salinity_psu),3) AS mean_salinity_psu,
                    ROUND(MIN(temperature_c),3) AS min_temperature_c, ROUND(MAX(temperature_c),3) AS max_temperature_c
                    FROM observations''').fetchone()
                return {'title':'FloatChat Ocean Observation Report','generated_at':time.strftime('%Y-%m-%d %H:%M:%S UTC',time.gmtime()),
                    'source':body.source,'coverage':stats,'summary':dict(means),'latest_observation':dict(latest) if latest else None,
                    'limitations':['Latest observation means latest record available in the selected dataset, not a live sensor reading.',
                    'Mean values are observation-weighted summaries, not spatially unbiased climatological averages.',
                    'Argo pressure is reported in dbar; it is not labelled as metres of depth.'],
                    'interpretation':'This report summarizes quality-controlled observations available in the selected FloatChat workspace. Review sample counts and observation dates before drawing scientific conclusions.'}

    @app.post('/api/chat')
    def chat(body: ChatRequest, x_session_id: str = Header()):
        session = store.get(x_session_id)
        question = body.question.strip()
        if not question:
            raise HTTPException(422, 'Enter a question first.')
        started = time.perf_counter()
        sql_repairs = 0
        fallback_used = False
        client = app.state.client_factory(session.api_key or settings.api_key, session.model or settings.model)
        if hasattr(client, 'reset_metrics'):
            client.reset_metrics()
        try:
            with session.lock:
                check_upload(session, body.source, body.upload_id)
                source_label = 'the permanent ARGO collection' if body.source == 'permanent' else session.upload['filename']
                context = permanent_connection(settings.database) if body.source == 'permanent' else nullcontext(session.connection)
                history = session.history[body.source]
                with context as conn:
                    stats = dataset_stats(conn)
                    if not stats['observations']:
                        return {'kind': 'clarification', 'answer': 'The permanent collection is empty. Run the seed or ingest command, or upload your own Argo file.', 'source': body.source}
                    plan = make_plan(client, question, stats, history)
                    if plan.anomaly:
                        return anomaly_result(conn, plan.anomaly, session, body.source, body.upload_id, question)
                    if not plan.sql:
                        elapsed_ms = round((time.perf_counter() - started) * 1000)
                        llm_meta = client.aggregated_metrics() if client.api_key and hasattr(client, 'aggregated_metrics') else {}
                        telemetry.log(
                            'chat',
                            source=body.source,
                            engine='groq' if client.api_key else 'example',
                            status='clarification',
                            elapsed_ms=elapsed_ms,
                            **llm_meta,
                        )
                        return {'kind': 'clarification', 'answer': plan.clarification or 'Please specify a variable, region or time range.', 'source': body.source}
                    for attempt in range(2):
                        try:
                            result = execute_query(conn, plan.sql, settings.result_limit, settings.query_seconds)
                            break
                        except QueryError as exc:
                            if not client.api_key or attempt == 1:
                                raise
                            sql_repairs += 1
                            plan = make_plan(client, question, stats, history, {'sql': plan.sql, 'error': str(exc)})
                            if plan.anomaly:
                                return anomaly_result(conn, plan.anomaly, session, body.source, body.upload_id, question)
                            if not plan.sql:
                                elapsed_ms = round((time.perf_counter() - started) * 1000)
                                llm_meta = client.aggregated_metrics() if hasattr(client, 'aggregated_metrics') else {}
                                telemetry.log(
                                    'chat',
                                    source=body.source,
                                    engine='groq',
                                    status='clarification',
                                    sql_repairs=sql_repairs,
                                    elapsed_ms=elapsed_ms,
                                    **llm_meta,
                                )
                                return {'kind': 'clarification', 'answer': plan.clarification or 'Please rephrase the question.', 'source': body.source}
                answer = fallback_summary(result, source_label)
                warnings = list(session.upload['warnings']) if body.source == 'upload' else []
                if client.api_key and result['rows']:
                    try:
                        answer = client.summarize(question, plan, result, source_label)
                    except ModelError:
                        fallback_used = True
                        warnings.append('The query succeeded, but the AI explanation was unavailable. Showing a factual result summary.')
                history.append({'question': question, 'sql': plan.sql, 'assumptions': plan.assumptions})
                del history[:-6]
                elapsed_ms = round((time.perf_counter() - started) * 1000)
                engine = 'groq' if client.api_key else 'example'
                llm_meta = client.aggregated_metrics() if client.api_key and hasattr(client, 'aggregated_metrics') else {}
                telemetry.log(
                    'chat',
                    source=body.source,
                    engine=engine,
                    status='fallback' if fallback_used else 'ok',
                    fallback_used=fallback_used,
                    sql_repairs=sql_repairs,
                    row_count=len(result['rows']),
                    truncated=result['truncated'],
                    elapsed_ms=elapsed_ms,
                    **llm_meta,
                )
                return {'kind': 'result', 'answer': answer, 'source': body.source, 'source_label': source_label,
                        'upload_id': body.upload_id if body.source == 'upload' else None,
                        'sql': plan.sql, **result, 'assumptions': plan.assumptions, 'warnings': warnings,
                        'chart': {'type': plan.chart, 'x': plan.x, 'y': plan.y},
                        'engine': engine,
                        'elapsed_ms': elapsed_ms}
        except (ModelError, QueryError) as exc:
            elapsed_ms = round((time.perf_counter() - started) * 1000)
            llm_meta = client.aggregated_metrics() if client.api_key and hasattr(client, 'aggregated_metrics') else {}
            telemetry.log(
                'chat',
                source=body.source,
                engine='groq' if client.api_key else 'example',
                status='error',
                sql_repairs=sql_repairs,
                elapsed_ms=elapsed_ms,
                error_type=type(exc).__name__,
                error_detail=str(exc)[:300],
                **llm_meta,
            )
            raise

    app.mount('/', StaticFiles(directory=ROOT / 'web', html=True), name='web')
    return app


app = create_app()
