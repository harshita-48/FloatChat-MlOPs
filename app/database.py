import math
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

import sqlglot
from sqlglot import exp

from .schema import COLUMNS, DDL


class QueryError(ValueError):
    pass


def initialize(conn):
    conn.execute('PRAGMA temp_store=MEMORY')
    conn.execute(DDL)
    conn.execute('CREATE INDEX IF NOT EXISTS idx_time ON observations(profile_time)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_location ON observations(latitude, longitude)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_float ON observations(float_id)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_source ON observations(source_sha256)')
    conn.commit()


def insert_rows(conn, parsed):
    conn.executemany('INSERT INTO observations VALUES (' + ','.join('?' for _ in COLUMNS) + ')', parsed.rows)


def initialize_permanent(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as conn:
        with conn:
            initialize(conn)
            conn.execute('CREATE TABLE IF NOT EXISTS imports (sha256 TEXT PRIMARY KEY, filename TEXT, rows INTEGER, imported_at TEXT DEFAULT CURRENT_TIMESTAMP, origin TEXT)')


def ingest(path, parsed, origin='local file'):
    initialize_permanent(path)
    with closing(sqlite3.connect(path, timeout=30)) as conn:
        with conn:
            conn.execute('BEGIN IMMEDIATE')
            if conn.execute('SELECT 1 FROM imports WHERE sha256=?', (parsed.sha256,)).fetchone():
                return False
            insert_rows(conn, parsed)
            conn.execute('INSERT INTO imports (sha256,filename,rows,origin) VALUES (?,?,?,?)',
                         (parsed.sha256, parsed.filename, len(parsed.rows), origin))
    return True


@contextmanager
def permanent_connection(path):
    uri = Path(path).resolve().as_uri() + '?mode=ro'
    conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
    try:
        conn.execute('PRAGMA temp_store=MEMORY')
        conn.execute('PRAGMA query_only=ON')
        yield conn
    finally:
        conn.close()


def dataset_stats(conn):
    conn.row_factory = sqlite3.Row
    result = dict(conn.execute('''SELECT COUNT(*) AS observations, COUNT(DISTINCT profile_id) AS profiles,
        COUNT(DISTINCT float_id) AS floats, COUNT(DISTINCT source_sha256) AS files,
        MIN(profile_time) AS start_date, MAX(profile_time) AS end_date,
        MIN(latitude) AS min_latitude, MAX(latitude) AS max_latitude,
        MIN(longitude) AS min_longitude, MAX(longitude) AS max_longitude,
        COUNT(temperature_c) AS temperature_values, COUNT(salinity_psu) AS salinity_values,
        COUNT(oxygen_umol_kg) AS oxygen_values FROM observations''').fetchone())
    return result


SAFE_FUNCTIONS = {'abs', 'avg', 'count', 'max', 'min', 'sum', 'total', 'round', 'coalesce', 'ifnull',
                  'nullif', 'strftime', 'date', 'datetime', 'julianday', 'unixepoch', 'substr', 'substring',
                  'lower', 'upper', 'length', 'trim', 'replace', 'typeof',
                  'row_number', 'rank', 'dense_rank', 'lag', 'lead', 'first_value', 'last_value', 'nth_value',
                  'percent_rank', 'cume_dist', 'ntile'}


def validate_sql(sql):
    if not isinstance(sql, str) or not sql.strip() or len(sql) > 12000:
        raise QueryError('The generated query was empty or too long.')
    try:
        statements = sqlglot.parse(sql, read='sqlite')
    except sqlglot.errors.ParseError as exc:
        raise QueryError('The generated SQL could not be parsed.') from exc
    if len(statements) != 1 or not isinstance(statements[0], exp.Select):
        raise QueryError('Only a single read-only SELECT query is allowed.')
    tree = statements[0]
    if any(tree.find_all(exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Drop, exp.Command, exp.Into)):
        raise QueryError('Data-changing SQL is not allowed.')
    if any(w.args.get('recursive') for w in tree.find_all(exp.With)):
        raise QueryError('Recursive queries are not supported.')
    aliases = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    if not any(t.name.lower() == 'observations' and t.name.lower() not in aliases for t in tree.find_all(exp.Table)):
        raise QueryError('A data answer must query the observations table.')
    for table in tree.find_all(exp.Table):
        if table.db or table.catalog or not isinstance(table.this, exp.Identifier) or table.name.lower() not in {'observations', *aliases}:
            raise QueryError('Queries can only read observations in the selected source.')
    return sql.strip().rstrip(';')


def execute_query(conn, sql, limit=500, timeout=5):
    sql = validate_sql(sql)
    deadline = time.monotonic() + timeout
    conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 2_000_000)
    conn.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 12_000)
    conn.setlimit(sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 100)

    def authorizer(action, arg1, arg2, database, trigger):
        if action in (sqlite3.SQLITE_SELECT,):
            return sqlite3.SQLITE_OK
        # SQLite uses database=None for COUNT(*) when no individual column is read.
        if action == sqlite3.SQLITE_READ and (arg1 or '').lower() == 'observations' and database in ('main', None):
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_FUNCTION and (arg2 or '').lower() in SAFE_FUNCTIONS:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    conn.set_authorizer(authorizer)
    conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
    try:
        cursor = conn.execute(sql)
        columns = [c[0] for c in cursor.description]
        if len(columns) != len(set(columns)):
            raise QueryError('Use unique aliases for result columns.')
        values = cursor.fetchmany(limit + 1)
        rows = [dict(zip(columns, row)) for row in values[:limit]]
        if any(isinstance(v, (bytes, bytearray)) or (isinstance(v, str) and len(v) > 10000)
               or (isinstance(v, float) and not math.isfinite(v)) for row in rows for v in row.values()):
            raise QueryError('The query returned an unsupported value.')
        return {'columns': columns, 'rows': rows, 'truncated': len(values) > limit}
    except sqlite3.Error as exc:
        if 'interrupted' in str(exc):
            raise QueryError('This query exceeded the execution time limit. Narrow the date or region.') from exc
        raise QueryError(f'Query could not run: {exc}') from exc
    finally:
        conn.set_authorizer(None)
        conn.set_progress_handler(None, 0)
