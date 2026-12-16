"""Run local MLflow experiments (anomaly screening sweeps + golden NL2SQL evaluation)."""
import json

from app.anomalies import AnomalyOptions
from app.config import ROOT, Settings
from app.database import permanent_connection
from app.main import create_app
from app.mlflow_tracking import run_anomaly_sweep, run_nl2sql_evaluation


def main():
    settings = Settings()
    tracking_uri = settings.mlflow_tracking_uri
    print(f'Logging local MLflow runs to: {tracking_uri}')

    sweep_options = [
        AnomalyOptions(variable='temperature_c', method='peers', threshold=3.5),
        AnomalyOptions(variable='temperature_c', method='peers', threshold=2.5),
        AnomalyOptions(variable='temperature_c', method='spikes', threshold=3.5),
        AnomalyOptions(variable='temperature_c', method='spikes', threshold=5.0),
        AnomalyOptions(variable='salinity_psu', method='spikes', threshold=3.5),
    ]

    with permanent_connection(settings.database) as conn:
        anomaly_runs = run_anomaly_sweep(
            conn,
            sweep_options,
            tracking_uri=tracking_uri,
            max_records=settings.max_anomaly_records,
        )
    print('Anomaly sweep runs:')
    print(json.dumps(anomaly_runs, indent=2))

    golden = json.loads((ROOT / 'eval' / 'golden_questions.json').read_text(encoding='utf-8'))
    app = create_app(settings)
    eval_summary = run_nl2sql_evaluation(app, golden, tracking_uri=tracking_uri)
    print('NL2SQL / golden evaluation summary:')
    print(json.dumps({k: v for k, v in eval_summary.items() if k != 'outcomes'}, indent=2))


if __name__ == '__main__':
    main()
