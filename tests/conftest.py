import netCDF4
import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database import ingest
from app.main import create_app
from app.netcdf import parse_netcdf


def argo_bytes(temperatures=(10, 20, 30), mode='R', temp_qc='111', adjusted=(11, 21, 31),
               adjusted_qc='111', position_qc='1', time_qc='1', missing_qc=False,
               oxygen=False, parameter_modes=False, format='NETCDF4', longitude=80, pressures=None):
    ds = netCDF4.Dataset('fixture.nc', 'w', memory=65536, format=format)
    ds.createDimension('N_PROF', 1)
    nlevels = len(temperatures)
    ds.createDimension('N_LEVELS', nlevels)
    ds.createDimension('STRING8', 8)

    def chars(name, values, dims):
        var = ds.createVariable(name, 'S1', dims)
        var[:] = np.array(values, dtype='S1')
        return var

    chars('PLATFORM_NUMBER', [list('2900001 ')], ('N_PROF', 'STRING8'))
    chars('DATA_MODE', [mode], ('N_PROF',))
    chars('POSITION_QC', [position_qc], ('N_PROF',))
    chars('JULD_QC', [time_qc], ('N_PROF',))
    for name, val in [('LATITUDE', 1), ('LONGITUDE', longitude), ('JULD', 60), ('CYCLE_NUMBER', 7)]:
        var = ds.createVariable(name, 'f8', ('N_PROF',))
        var[:] = [val]
        if name == 'JULD':
            var.units = 'days since 2024-01-01 00:00:00'
    pressures = list(pressures) if pressures is not None else list(np.arange(nlevels) * 100)
    params = [('PRES', pressures, pressures, 'decibar'),
              ('TEMP', temperatures, adjusted, 'degree_Celsius'),
              ('PSAL', list(34 + np.arange(nlevels)), list(34.1 + np.arange(nlevels)), 'psu')]
    if oxygen:
        params.append(('DOXY', [100, 110, 120], [150, 160, 170], 'micromole/kg'))
    for name, raw, adj, unit in params:
        for suffix, values in [('', raw), ('_ADJUSTED', adj)]:
            var = ds.createVariable(name + suffix, 'f8', ('N_PROF', 'N_LEVELS'), fill_value=99999.)
            var.units = unit
            var[:] = [values]
            if not (missing_qc and name == 'TEMP'):
                qc = adjusted_qc if name == 'TEMP' and suffix else temp_qc if name == 'TEMP' else '1' * nlevels
                chars(name + suffix + '_QC', [list(qc)], ('N_PROF', 'N_LEVELS'))
    if parameter_modes:
        ds.createDimension('N_PARAM', len(params))
        ds.createDimension('STRING16', 16)
        chars('STATION_PARAMETERS', [[list(p[0].ljust(16)) for p in params]], ('N_PROF', 'N_PARAM', 'STRING16'))
        chars('PARAMETER_DATA_MODE', [['D' if p[0] in ('TEMP', 'DOXY') else 'R' for p in params]], ('N_PROF', 'N_PARAM'))
    return bytes(ds.close())


@pytest.fixture
def make_nc():
    return argo_bytes


@pytest.fixture
def app_client(tmp_path):
    settings = Settings(database=tmp_path / 'db' / 'permanent.sqlite3', api_key='', max_sessions=8, log_dir=tmp_path / 'logs')
    app = create_app(settings)
    with TestClient(app) as client:
        ingest(settings.database, parse_netcdf(argo_bytes(temperatures=(1, 2, 3)), 'permanent.nc'))
        yield app, client


def session_headers(client):
    response = client.post('/api/session')
    assert response.status_code == 200
    return {'X-Session-ID': response.json()['session_id']}
