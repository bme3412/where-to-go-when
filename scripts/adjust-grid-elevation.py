#!/usr/bin/env python3
"""Adjust grid temperatures in src/data/climate.json.

Run from the repository root after import-climate.py and import-stations.py.

1. Elevation: MERRA-2 cells (0.5° × 0.625°) average terrain that can sit hundreds
   of metres above or below a destination. Daily highs and lows are shifted to
   the reference elevation at a standard 6.5 °C/km lapse rate.
2. High bias: after that shift, grid daily highs still run cold against the
   station-backed destinations, more so in the tropics. A fixed offset per
   latitude band is added to daily highs only (offsets for lows did not improve
   cross-validated error).

Statistics are always rebuilt from the cached raw daily series, so reruns are
idempotent. Precipitation is unchanged.

--benchmark compares grid and station mean highs for station-backed places with
leave-one-out offsets, and fails unless each step reduces mean absolute error
and the fitted offsets still match the constants below. No network access.
"""
import argparse
import hashlib
import importlib.util
import json
import pathlib
import statistics
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
LAPSE_RATE_C_PER_KM = 6.5
TROPICS_MAX_ABS_LATITUDE = 25
# Mean (station − elevation-adjusted grid) daily high, fitted by --benchmark.
HIGH_BIAS_OFFSET_C = {'tropics': 1.9, 'other': 0.8}
# Reviewed exceptions where these adjustments move the grid away from observed climate.
EXCLUDED = {
    'Lima': 'Coastal Humboldt-current inversion: Lima is cooler than the higher Andean grid cell, so a lapse-rate shift would overstate highs by several degrees.',
}
TEMPERATURE_FIELDS = ('meanHigh', 'meanLow', 'highP10', 'highP90', 'histogramStart', 'highHistogram')

spec = importlib.util.spec_from_file_location('grid', ROOT / 'scripts/import-climate.py')
grid = importlib.util.module_from_spec(spec)
spec.loader.exec_module(grid)


def cache_index():
    return {hashlib.sha256(path.read_bytes()).hexdigest(): path
            for path in (ROOT / '.climate-cache').glob('*.json') if path.is_file()}


def band(latitude):
    return 'tropics' if abs(latitude) < TROPICS_MAX_ABS_LATITUDE else 'other'


def elevation_delta(grid_elevation, reference_elevation):
    return round(LAPSE_RATE_C_PER_KM * (grid_elevation - reference_elevation) / 1000, 2) + 0.0


def shifts(name, climate):
    """(elevation shift for highs and lows, extra offset for highs only)."""
    if name in EXCLUDED:
        return 0.0, 0.0
    return elevation_delta(climate['gridElevation'], climate['elevation']), HIGH_BIAS_OFFSET_C[band(climate['lat'])]


def shifted_months(place, raw, elevation_shift, high_offset=0.0):
    """Monthly temperature statistics after shifting daily highs and lows."""
    data = json.loads(raw)
    values = data['properties']['parameter']
    values['T2M_MAX'] = {date: value + elevation_shift + high_offset for date, value in values['T2M_MAX'].items()}
    values['T2M_MIN'] = {date: value + elevation_shift for date, value in values['T2M_MIN'].items()}
    return grid.aggregate(place, json.dumps(data).encode(), '')['months']


def adjust(baseline, cache):
    changed = 0
    for name, climate in baseline['locations'].items():
        source = climate['sources']['temperature']
        source.pop('elevationAdjustment', None)
        if source['kind'] != 'grid':
            assert 'gridAdjustment' not in source
            continue
        elevation_shift, high_offset = shifts(name, climate)
        months = shifted_months(climate, cache[source['sha256']].read_bytes(), elevation_shift, high_offset)
        for current, replacement in zip(climate['months'], months):
            assert current['temperatureDays'] == replacement['days']
            current.update({key: replacement[key] for key in TEMPERATURE_FIELDS})
        source['gridAdjustment'] = dict(lapseRateCPerKm=LAPSE_RATE_C_PER_KM, elevationDeltaC=elevation_shift,
                                        highBiasOffsetC=high_offset, latitudeBand=band(climate['lat']),
                                        gridElevation=round(climate['gridElevation'], 1),
                                        referenceElevation=round(climate['elevation'], 1))
        if name in EXCLUDED:
            source['gridAdjustment']['excludedReason'] = EXCLUDED[name]
        changed += 1
    return changed


def benchmark(baseline, cache):
    """Annual mean of monthly (grid − station) mean highs at each correction step."""
    rows = []
    for name, climate in baseline['locations'].items():
        if climate['sources']['temperature']['kind'] != 'station' or climate['sha256'] not in cache:
            continue
        raw = cache[climate['sha256']].read_bytes()
        station = [month['meanHigh'] for month in climate['months']]
        bias = lambda months: statistics.mean(month['meanHigh'] - value for month, value in zip(months, station))
        raw_bias = bias(shifted_months(climate, raw, 0))
        lapse_bias = raw_bias + elevation_delta(climate['gridElevation'], climate['elevation'])
        rows.append(dict(name=name, band=band(climate['lat']), raw=raw_bias, lapse=lapse_bias))
    fitted = {}
    for key in HIGH_BIAS_OFFSET_C:
        members = [row['lapse'] for row in rows if row['band'] == key]
        fitted[key] = -statistics.mean(members)
        for index, row in enumerate(rows):
            if row['band'] == key:
                rest = [other['lapse'] for other in rows if other['band'] == key and other is not row]
                row['offset'] = row['lapse'] - statistics.mean(rest)  # leave-one-out
    print(f'{len(rows)} station-backed places with cached grid series')
    print(f'{"":26}{"mean abs":>10}{"median":>9}{">3 °C":>8}')
    steps = [('unadjusted', 'raw'), ('elevation', 'lapse'), ('elevation + high offset', 'offset')]
    errors = {}
    for label, key in steps:
        errors[key] = [abs(row[key]) for row in rows]
        values = errors[key]
        print(f'{label:26}{statistics.mean(values):>9.2f}°{statistics.median(values):>8.2f}°{sum(e > 3 for e in values):>8}')
    print('(high offset scored leave-one-out)')
    print('Fitted high offsets: ' + ', '.join(f'{key} {value:+.2f} °C (n={sum(r["band"] == key for r in rows)})' for key, value in fitted.items()))
    print('\nLargest remaining errors (grid − station, °C):')
    for row in sorted(rows, key=lambda row: abs(row['offset']), reverse=True)[:8]:
        print(f'  {row["name"][:28]:28} raw {row["raw"]:+5.1f}  elevation {row["lapse"]:+5.1f}  final {row["offset"]:+5.1f}')
    mean = lambda key: statistics.mean(errors[key])
    if not mean('offset') < mean('lapse') < mean('raw'):
        sys.exit('An adjustment step does not reduce error against station records')
    if any(abs(fitted[key] - HIGH_BIAS_OFFSET_C[key]) > 0.15 for key in fitted):
        sys.exit('HIGH_BIAS_OFFSET_C no longer matches the fitted offsets; update the constants')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--benchmark', action='store_true', help='Report error against station records; write nothing')
    args = parser.parse_args()
    target = ROOT / 'src/data/climate.json'
    baseline = json.loads(target.read_text())
    cache = cache_index()
    if args.benchmark:
        benchmark(baseline, cache)
        return
    changed = adjust(baseline, cache)
    baseline.pop('gridElevationAdjustment', None)
    baseline['gridTemperatureAdjustment'] = dict(lapseRateCPerKm=LAPSE_RATE_C_PER_KM, highBiasOffsetC=HIGH_BIAS_OFFSET_C,
                                                 tropicsMaxAbsLatitude=TROPICS_MAX_ABS_LATITUDE)
    temp = target.with_suffix('.json.tmp')
    temp.write_text(json.dumps(baseline, ensure_ascii=False, separators=(',', ':')) + '\n')
    temp.replace(target)
    print(f'Adjusted grid temperatures for {changed} locations')


if __name__ == '__main__':
    main()
