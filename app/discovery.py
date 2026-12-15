"""Search the public profile INDEX; fetch only the file the user selects.

Neither catalogue searches nor downloaded measurements are written to disk.
The only remote hosts are fixed here, never supplied by a browser or model.
"""
import csv
import io
import math
import re
import time
from datetime import date, datetime, timezone
from typing import Literal
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

INDEX = 'https://erddap.ifremer.fr/erddap/tabledap/ArgoFloats-index.csv'
GDAC = 'https://data-argo.ifremer.fr/dac/'
PROFILE_PATH = re.compile(r'([a-z][a-z0-9_]{0,19})/(\d{5,8})/profiles/[RD](\d{5,8})_\d{3,5}D?\.nc')


class DiscoveryError(ValueError):
    pass


class RegionSearch(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    radius_km: int = Field(default=250, ge=50, le=1000)
    start_date: date
    end_date: date

    @model_validator(mode='after')
    def dates(self):
        if self.start_date > self.end_date or self.start_date.year < 1997:
            raise ValueError('Choose dates in order, starting in 1997 or later.')
        return self


class FileSelection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    choice_id: str = Field(min_length=10, max_length=100)
    scope: Literal['float', 'profile'] = 'float'


class ActivateFile(BaseModel):
    model_config = ConfigDict(extra='forbid')
    ready_id: str = Field(min_length=10, max_length=100)


def distance_km(lat1, lon1, lat2, lon2):
    a, b = math.radians(lat1), math.radians(lat2)
    h = math.sin((b-a)/2)**2 + math.cos(a)*math.cos(b)*math.sin(math.radians(lon2-lon1)/2)**2
    return 6371.0088 * 2 * math.asin(math.sqrt(min(1, max(0, h))))


def bounds(region):
    delta = math.degrees(region.radius_km / 6371.0088)
    south, north = max(-90, region.latitude-delta), min(90, region.latitude+delta)
    if south == -90 or north == 90:
        return south, north, [(-180, 360)]
    span = math.degrees(math.asin(min(1, math.sin(math.radians(delta))/math.cos(math.radians(region.latitude)))))
    west, east = region.longitude-span, region.longitude+span
    ranges = [(max(-180, west), min(180, east))]
    if west < -180:
        ranges.append((west+360, 180))
    if east > 180:
        ranges.append((-180, east-360))
    # Some legacy index records use 0..360 longitude.
    ranges += [(max(180, lo+360), min(360, hi+360)) for lo, hi in list(ranges) if lo < 0]
    return south, north, ranges


class ArgoDiscovery:
    def __init__(self, transport=None):
        self.transport = transport

    def _read(self, url, limit, *, index=False):
        started = time.monotonic()
        try:
            with httpx.Client(transport=self.transport, timeout=httpx.Timeout(45, connect=12),
                              follow_redirects=False) as client:
                with client.stream('GET', url, headers={'User-Agent': 'FloatChat/1.0'}) as response:
                    if index and response.status_code == 404:
                        preview = bytearray()
                        for chunk in response.iter_bytes(1024):
                            preview.extend(chunk[:2000-len(preview)])
                            if len(preview) >= 2000:
                                break
                        body = preview.decode(errors='replace')
                        if 'no matching' in body.lower() or 'no data' in body.lower():
                            return b''
                    if response.status_code != 200:
                        raise DiscoveryError(f'Argo returned HTTP {response.status_code}. Please retry or choose another file.')
                    content = bytearray()
                    for chunk in response.iter_bytes(65536):
                        if len(content) + len(chunk) > limit:
                            raise DiscoveryError('Too much catalogue data. Narrow the dates or search radius.' if index else
                                                 'This float file exceeds the size limit. Choose the latest matching profile instead.')
                        if time.monotonic() - started > 100:
                            raise DiscoveryError('Argo is taking too long to respond. Please retry.')
                        content.extend(chunk)
                    return bytes(content)
        except httpx.HTTPError as exc:
            raise DiscoveryError('Cannot reach Argo right now. Please retry when the connection is available.') from exc

    def search(self, region):
        south, north, ranges = bounds(region)
        profiles = {}
        for west, east in ranges:
            query = (f'file,date,latitude,longitude&latitude>={south}&latitude<={north}'
                     f'&longitude>={west}&longitude<={east}'
                     f'&date>={region.start_date}T00:00:00Z&date<={region.end_date}T23:59:59Z')
            raw = self._read(INDEX + '?' + quote(query, safe=',&='), 6_000_000, index=True)
            if not raw:
                continue
            try:
                reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
            except UnicodeError as exc:
                raise DiscoveryError('Argo returned an unreadable catalogue. Please retry later.') from exc
            if reader.fieldnames != ['file', 'date', 'latitude', 'longitude']:
                raise DiscoveryError('Argo returned an unexpected catalogue format. Please retry later.')
            for row in reader:
                match = PROFILE_PATH.fullmatch(row.get('file') or '')
                if not match or match[2] != match[3]:
                    continue
                try:
                    lat, lon = float(row['latitude']), float(row['longitude'])
                    stamp = datetime.fromisoformat(row['date'].replace('Z', '+00:00'))
                    if not (-90 <= lat <= 90 and -180 <= lon <= 360):
                        continue
                    lon = (lon+180) % 360 - 180
                    dist = distance_km(region.latitude, region.longitude, lat, lon)
                    if dist > region.radius_km or not region.start_date <= stamp.date() <= region.end_date:
                        continue
                except (ValueError, TypeError):
                    continue
                profiles[row['file']] = dict(path=row['file'], dac=match[1], float_id=match[2],
                    profile_time=row['date'], latitude=lat, longitude=lon, distance_km=round(dist, 1))
                if len(profiles) > 20000:
                    raise DiscoveryError('Over 20,000 profiles match. Narrow the dates or search radius.')
        grouped = {}
        for profile in profiles.values():
            grouped.setdefault((profile['dac'], profile['float_id']), []).append(profile)
        floats = []
        for items in grouped.values():
            items.sort(key=lambda p: p['profile_time'])
            entry = dict(items[-1])
            entry.update(first_observed=items[0]['profile_time'], last_observed=items[-1]['profile_time'],
                         matching_profiles=len(items), nearest_km=min(p['distance_km'] for p in items))
            # A bounded, explicitly labelled sample of matching observation locations.
            stride = max(1, math.ceil(len(items)/100))
            entry['track'] = [{k: p[k] for k in ('latitude', 'longitude', 'profile_time')} for p in items[::stride]]
            floats.append(entry)
        floats.sort(key=lambda p: (p['nearest_km'], p['float_id']))
        dates = [p['profile_time'] for p in profiles.values()]
        return dict(floats=floats[:50], total_floats=len(floats), matching_profiles=len(profiles),
                    first_observed=min(dates) if dates else None, last_observed=max(dates) if dates else None,
                    checked_at=datetime.now(timezone.utc).isoformat(), source='Ifremer Argo profile index',
                    limited=len(floats)>50)

    def download(self, choice, scope, byte_limit):
        # Revalidate catalogue paths before constructing a fixed-host request.
        match = PROFILE_PATH.fullmatch(choice['path'])
        if not match or match[2] != match[3]:
            raise DiscoveryError('Invalid catalogue file path. Search again.')
        path = f'{match[1]}/{match[2]}/{match[2]}_prof.nc' if scope == 'float' else choice['path']
        url = GDAC + path
        return self._read(url, byte_limit), path.rsplit('/', 1)[1], url


    def latest_global_candidates(self, days=30, limit=20):
        """Return newest global core-profile files from the public Argo index."""
        from datetime import timedelta
        end = datetime.now(timezone.utc).date()
        start = end - timedelta(days=days)
        query = (f'file,date,latitude,longitude&latitude>=-90&latitude<=90'
                 f'&longitude>=-180&longitude<=360'
                 f'&date>={start}T00:00:00Z&date<={end}T23:59:59Z')
        raw = self._read(INDEX + '?' + quote(query, safe=',&='), 25_000_000, index=True)
        if not raw:
            raise DiscoveryError('No global Argo profiles were listed in the recent search window. Try again later.')
        try:
            reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
        except UnicodeError as exc:
            raise DiscoveryError('Argo returned an unreadable global catalogue. Please retry.') from exc
        if reader.fieldnames != ['file', 'date', 'latitude', 'longitude']:
            raise DiscoveryError('Argo returned an unexpected global catalogue format.')
        candidates = {}
        for row in reader:
            match = PROFILE_PATH.fullmatch(row.get('file') or '')
            if not match or match[2] != match[3]:
                continue
            try:
                stamp = datetime.fromisoformat(row['date'].replace('Z', '+00:00'))
                lat, lon = float(row['latitude']), float(row['longitude'])
                if not (-90 <= lat <= 90 and -180 <= lon <= 360):
                    continue
            except (ValueError, TypeError, KeyError):
                continue
            lon = (lon + 180) % 360 - 180
            candidates[row['file']] = {
                'path': row['file'], 'float_id': match[2], 'profile_time': row['date'],
                'latitude': lat, 'longitude': lon
            }
        ordered = sorted(candidates.values(), key=lambda p: p['profile_time'], reverse=True)
        if not ordered:
            raise DiscoveryError('No recent global core profiles were found in the Argo index.')
        return ordered[:limit]
