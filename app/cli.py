"""Explicit administrator ingestion. The web upload route never calls this."""
import argparse
import json
from pathlib import Path

import httpx

from .config import ROOT, Settings
from .database import dataset_stats, ingest, initialize_permanent, permanent_connection
from .netcdf import parse_netcdf


def _download_manifest(manifest, cache, refresh=False, transport=None):
    items = []
    failures = []
    cache.mkdir(parents=True, exist_ok=True)
    for entry in manifest['files']:
        url = entry['url']
        path = cache / url.rsplit('/', 1)[1]
        if refresh or not path.exists():
            print(f'Downloading {path.name} ...', flush=True)
            tmp = path.with_name(path.name + '.tmp')
            try:
                with httpx.Client(timeout=120, follow_redirects=False, transport=transport) as client:
                    response = client.get(url)
                    response.raise_for_status()
                    tmp.write_bytes(response.content)
                tmp.replace(path)
            except Exception as exc:
                tmp.unlink(missing_ok=True)
                failures.append(path.name)
                print(f'{path.name}: DOWNLOAD FAILED: {exc}', flush=True)
                continue
        items.append((path, url))
    return items, failures


def run_seed(settings, manifest_path=None, cache=None, refresh=False, transport=None):
    manifest_file = Path(manifest_path or (ROOT / 'data' / 'seed-manifest.json'))
    manifest = json.loads(manifest_file.read_text(encoding='utf-8'))
    items, failures = _download_manifest(manifest, Path(cache or (ROOT / 'data' / 'downloads')),
                                         refresh=refresh, transport=transport)
    target_db = settings.database.with_name(settings.database.name + '.tmp') if refresh else settings.database
    if refresh:
        target_db.unlink(missing_ok=True)
    initialize_permanent(target_db)
    for path, origin in items:
        try:
            parsed = parse_netcdf(path.read_bytes(), path.name, max_rows=5_000_000)
            changed = ingest(target_db, parsed, origin)
            print(f'{path.name}: {len(parsed.rows):,} rows; {"imported" if changed else "already imported"}', flush=True)
            for warning in parsed.warnings:
                print('  ' + warning)
        except Exception as exc:
            failures.append(path.name)
            print(f'{path.name}: FAILED: {exc}', flush=True)
    if refresh:
        if failures:
            target_db.unlink(missing_ok=True)
            raise SystemExit(1)
        try:
            target_db.replace(settings.database)
        except PermissionError as exc:
            target_db.unlink(missing_ok=True)
            raise SystemExit(
                f'Cannot replace {settings.database} because it is open in another process '
                '(for example, a running FloatChat server). Stop it and retry.'
            ) from exc
    with permanent_connection(settings.database) as conn:
        print(json.dumps(dataset_stats(conn), indent=2))
    if failures:
        raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser(description='FloatChat permanent collection management')
    sub = parser.add_subparsers(dest='command', required=True)
    ingest_parser = sub.add_parser('ingest', help='Permanently ingest files or a folder of Argo profile files')
    ingest_parser.add_argument('paths', nargs='+')
    seed_parser = sub.add_parser('seed', help='Download the curated public GDAC starter collection and permanently ingest it')
    seed_parser.add_argument('--refresh', action='store_true',
                             help='Re-download starter files and rebuild the permanent database cleanly')
    sub.add_parser('stats', help='Show permanent collection coverage')
    args = parser.parse_args()
    settings = Settings()
    if args.command == 'stats':
        initialize_permanent(settings.database)
        with permanent_connection(settings.database) as conn:
            print(json.dumps(dataset_stats(conn), indent=2))
        return
    if args.command == 'seed':
        run_seed(settings, refresh=args.refresh)
        return
    initialize_permanent(settings.database)
    items = []
    for arg in args.paths:
        path = Path(arg)
        candidates = sorted(path.rglob('*.nc')) if path.is_dir() else [path]
        items.extend((p, 'administrator import') for p in candidates)
    failures = []
    for path, origin in items:
        try:
            parsed = parse_netcdf(path.read_bytes(), path.name, max_rows=5_000_000)
            changed = ingest(settings.database, parsed, origin)
            print(f'{path.name}: {len(parsed.rows):,} rows; {"imported" if changed else "already imported"}', flush=True)
            for warning in parsed.warnings:
                print('  ' + warning)
        except Exception as exc:
            failures.append(path.name)
            print(f'{path.name}: FAILED: {exc}', flush=True)
    with permanent_connection(settings.database) as conn:
        print(json.dumps(dataset_stats(conn), indent=2))
    if failures:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
