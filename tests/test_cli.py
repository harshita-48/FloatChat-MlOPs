import json
import sqlite3
from contextlib import closing

import httpx

from app.cli import run_seed
from app.config import Settings
from app.database import dataset_stats


def test_seed_and_refresh_rebuild_cleanly(tmp_path, make_nc):
    manifest = tmp_path / 'seed-manifest.json'
    manifest.write_text(json.dumps({
        'files': [{'url': 'https://data-argo.ifremer.fr/dac/aoml/2900001/2900001_prof.nc'}]
    }), encoding='utf-8')
    cache = tmp_path / 'downloads'
    db_path = tmp_path / 'argo.sqlite3'
    settings = Settings(database=db_path)

    version = {'temps': (10, 20, 30), 'adj': (11, 21, 31), 'qc': '111'}
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(
            200,
            content=make_nc(
                temperatures=version['temps'],
                adjusted=version['adj'],
                temp_qc=version['qc'],
                adjusted_qc=version['qc'],
            ),
        )

    transport = httpx.MockTransport(handler)
    run_seed(settings, manifest_path=manifest, cache=cache, refresh=False, transport=transport)
    assert len(calls) == 1

    # Normal seed reuses cached download and skips duplicate import.
    run_seed(settings, manifest_path=manifest, cache=cache, refresh=False, transport=transport)
    assert len(calls) == 1

    # Refresh re-downloads and rebuilds cleanly without duplicating historical rows.
    version.update({'temps': (10, 20, 30, 40), 'adj': (11, 21, 31, 41), 'qc': '1111'})
    run_seed(settings, manifest_path=manifest, cache=cache, refresh=True, transport=transport)
    assert len(calls) == 2

    with closing(sqlite3.connect(db_path)) as conn:
        stats = dataset_stats(conn)
        assert stats['observations'] == 4
        assert conn.execute('SELECT COUNT(*) FROM imports').fetchone()[0] == 1
