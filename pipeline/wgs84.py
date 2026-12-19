"""Osobna paczka WGS84 z odebranego archiwum EPSG:2180."""
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

from pyproj import CRS, Transformer

from coordinate_source import sha256

TO_WGS84 = Transformer.from_crs(2180, 4326, always_xy=True)


def target_grid(accepted):
    """Obwiednia obróconego rastra i lokalna rozdzielczość w obu osiach."""
    width, height = accepted['size']
    x, a, b, y, d, e = accepted['geotransform']
    corners = [(x + a*i + b*j, y + d*i + e*j)
               for i in (0, width) for j in (0, height)]
    lon, lat = TO_WGS84.transform(*zip(*corners), errcheck=True)
    west, east = min(lon), max(lon)
    south, north = min(lat), max(lat)
    # Długość kroku w stopniach zależy od szerokości geograficznej.
    cx, cy = x + (a*width + b*height)/2, y + (d*width + e*height)/2
    step = math.hypot(a, d)
    u, v = TO_WGS84.transform([cx, cx + step, cx], [cy, cy, cy + step], errcheck=True)
    cols = math.ceil((east - west) / math.hypot(u[1]-u[0], u[2]-u[0]))
    rows = math.ceil((north - south) / math.hypot(v[1]-v[0], v[2]-v[0]))
    return [west, south, east, north], [cols, rows]


def white_index(source):
    """Indeks bieli w palecie GDAL albo w jednobitowym TIFF-ie bez palety."""
    info = json.loads(subprocess.check_output(['gdalinfo', '-json', str(source)]))
    band = info['bands'][0]
    if band['colorInterpretation'] == 'Gray':
        return 1
    for index, color in enumerate(band.get('colorTable', {}).get('entries', [])[:2]):
        if color[:3] == [255, 255, 255]:
            return index
    raise ValueError(f'Brak bieli w palecie planu mono: {source}')


def reproject(source, target, accepted):
    bounds, size = target_grid(accepted)
    white = white_index(source)
    # Oba indeksy planu mono niosą treść, nawet gdy TIFF oznacza jeden jako NoData.
    subprocess.run(['gdalwarp', '-q', '-overwrite', '-t_srs', 'EPSG:4326',
                    '-te', *map(str, bounds), '-ts', *map(str, size),
                    '-srcnodata', 'None', '-dstnodata', 'None',
                    '-r', 'near', '-wo', f'INIT_DEST={white}', '-co', 'NBITS=1',
                    '-co', 'COMPRESS=CCITTFAX4', str(source), str(target)], check=True)
    info = json.loads(subprocess.check_output(['gdalinfo', '-json', '-checksum', str(target)]))
    west, south, east, north = bounds
    expected = [west, (east-west)/size[0], 0, north, 0, (south-north)/size[1]]
    transform = info['geoTransform']
    if (CRS.from_wkt(info['coordinateSystem']['wkt']).to_epsg() != 4326
            or info['size'] != size or len(transform) != 6
            or any(abs(a-b) > 1e-12 for a, b in zip(transform, expected))
            or len(info['bands']) != 1 or info['bands'][0]['checksum'] < 0):
        raise ValueError(f'Niepoprawny GeoTIFF WGS84: {source}')
    return {'size': size, 'geotransform': transform, 'sha256': sha256(target)}


def export_wgs84(verified_archive, destination):
    """Czytaj wyłącznie TIFF-y z mapowania release, bez metrycznych TFW."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        source, target, output = (Path(tmp) / name for name in ('input.tif', 'output.tif', 'wgs84.zip'))
        files = []
        with zipfile.ZipFile(verified_archive) as original, zipfile.ZipFile(
                output, 'w', compression=zipfile.ZIP_DEFLATED) as package:
            manifest = json.loads(original.read('manifest.json'))
            plans = {p['dir_id']: p['acceptance'] for p in manifest['plans']}
            for item in manifest['release']['files']:
                if item['output'] != 'image_georef.tif':
                    continue
                name = item['archive_path']
                source.write_bytes(original.read(name))
                if sha256(source) != item['sha256']:
                    raise ValueError(f'Zmieniony TIFF źródłowy: {name}')
                result = reproject(source, target, plans.pop(item['plan_id']))
                package.write(target, name)
                files.append({'plan_id': item['plan_id'], 'archive_path': name,
                              'source_sha256': item['sha256'], **result})
            if plans or not files:
                raise ValueError('Niepełny zestaw planów WGS84')
            metadata = {'crs': 'EPSG:4326', 'source_archive_sha256': sha256(verified_archive),
                        'run_id': manifest['run_id'], 'files': files}
            package.writestr('manifest.json', json.dumps(metadata, ensure_ascii=False, indent=2, allow_nan=False))
        with zipfile.ZipFile(output) as package:
            if json.loads(package.read('manifest.json')) != metadata:
                raise ValueError('Niezgodny manifest WGS84')
            for item in files:
                if hashlib.sha256(package.read(item['archive_path'])).hexdigest() != item['sha256']:
                    raise ValueError(f"Niezgodny TIFF WGS84: {item['archive_path']}")
        os.replace(output, destination)
