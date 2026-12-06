"""Export Uzbekistan's official 2024 regional crop harvest volumes from SIAT."""

import argparse
from decimal import Decimal
import json
from pathlib import Path
from urllib.request import urlopen


YEAR = 2024
YEAR_KEY = str(YEAR)
CATALOG = 'https://siat.stat.uz/data'
DOWNLOADS = 'https://api.siat.stat.uz/media/uploads/sdmx'

# SIAT uses the national MHOBT classifier. The map uses ISO 3166-2.
REGIONS = {
    '1735': 'UZ-QR', '1703': 'UZ-AN', '1706': 'UZ-BU', '1708': 'UZ-JI',
    '1710': 'UZ-QA', '1712': 'UZ-NW', '1714': 'UZ-NG', '1718': 'UZ-SA',
    '1722': 'UZ-SU', '1724': 'UZ-SI', '1727': 'UZ-TO', '1730': 'UZ-FA',
    '1733': 'UZ-XO', '1726': 'UZ-TK',
}

# Each item ties a dashboard crop ID to the SIAT table, series code, and Uzbek title.
INDICATORS = {
    'apple': (344, '0045', 'olma', 'Apple harvest'),
    'grape': (412, '0067', 'uzum', 'Grape harvest'),
    'wheat': (1458, '0010', 'bug‘doy', 'Wheat harvest'),
    'sorghum': (285, '0014', 'oq jo‘xori', 'Sorghum harvest'),
    'cotton': (2389, '0073', 'paxta xom-ashyosi', 'Raw cotton harvest'),
    'maize': (284, '0013', 'makkajo‘xori don uchun', 'Grain maize harvest'),
    'potato': (323, '0031', 'kartoshka', 'Potato harvest'),
    'barley': (279, '0011', 'arpa', 'Barley harvest'),
    'chickpea': (311, '0021', 'no‘xat', 'Chickpea harvest'),
    'sunflower': (1473, '0026', 'kungaboqar', 'Sunflower harvest for grain'),
    'rice': (294, '0018', 'sholi', 'Paddy rice harvest'),
    'onion': (332, '0038', 'piyoz', 'Onion harvest'),
    'tomato': (326, '0033', 'pomidor', 'Tomato harvest'),
    'carrot': (330, '0037', 'sabzi', 'Carrot harvest'),
    'cabbage': (337, '0040', 'karam', 'Cabbage harvest'),
    'groundnut': (1483, '0030', 'yeryong‘oq', 'Peanut harvest'),
    'sesame': (1478, '0028', 'kunjut', 'Sesame harvest'),
    'tobacco': (1471, '0025', 'tamaki', 'Tobacco harvest'),
    'oat': (291, '0016', 'suli', 'Oat harvest'),
    'rye': (283, '0012', 'javdar', 'Rye harvest'),
    'buckwheat': (299, '0017', 'marjumak', 'Buckwheat harvest'),
    'sugar-beet': (320, '0024', 'qand lavlagi', 'Sugar beet harvest'),
}

NOTES = {
    'apple': 'The SIAT indicator includes apple cultivars together.',
    'chickpea': 'The Uzbek indicator name is no‘xat. The Statistics Committee confirms the 2024 national total as chickpeas.',
    'cotton': 'Raw cotton is harvested seed cotton. The GAEZ attainable-output layer uses cotton lint.',
    'grape': 'The SIAT indicator includes grape cultivars and uses together.',
    'maize': 'The indicator covers grain maize.',
    'potato': 'The SIAT indicator reports harvested potato mass.',
    'rice': 'The Uzbek indicator sholi covers paddy rice harvest across cultivation and irrigation systems.',
    'sorghum': 'The SIAT sorghum indicator is listed among grain crops.',
    'sugar-beet': 'The SIAT indicator covers harvested sugar beet. The GAEZ attainable-output layer uses sugar output.',
    'wheat': 'The SIAT indicator includes all wheat types.',
}

UNAVAILABLE = {
    'alfalfa': 'The SIAT fodder crop area series is a combined land area indicator.',
    'bean': 'The SIAT series groups dry beans without a Phaseolus vulgaris subtotal.',
    'pea': 'The available SIAT no‘xat series describes chickpea.',
    'soybean': 'No matching 2024 ADM1 soybean harvest table was verified in SIAT.',
    'watermelon': 'The annual SIAT food melon series combines melons and watermelons.',
}


def value_kt(value):
    if value in (None, '', '-', '—', '…', '...'):
        return None
    if type(value) is not int and not isinstance(value, Decimal):
        raise ValueError(f'Unexpected SIAT value {value!r}')
    if not Decimal(value).is_finite() or value < 0:
        raise ValueError(f'Invalid production volume {value!r}')
    return float(value)


def get_crop(crop_id, entry):
    table, series, uzbek_name, title = entry
    source_data_url = f'{DOWNLOADS}/sdmx_data_{table}.json'
    with urlopen(source_data_url, timeout=20) as response:
        series_data, = json.load(response, parse_float=Decimal)

    metadata = {item['name_en']: item for item in series_data['metadata']}
    source_title = ' '.join(metadata['Indicator name']['value_uz'].split())
    indicator = metadata['Indicator identification number (code)']['value_en']
    if (
        indicator != f'1.03.03.{series}'
        or metadata['Periodicity']['value_en'].lower() != 'annual'
        or metadata['Unit of measurement']['value_en'].lower() != 'thousand tons'
        or 'barcha toifa' not in source_title.lower()
        or uzbek_name not in source_title.lower()
    ):
        raise ValueError(f'SIAT indicator definition changed for {crop_id}: {indicator}, {source_title}')

    rows = series_data['data']
    by_code = {row['Code']: row for row in rows}
    if len(rows) != len(by_code) or by_code.keys() != {*REGIONS, '1700'}:
        raise ValueError(f'Unexpected geographic coverage in {indicator}')
    if not any(YEAR_KEY in row for row in rows):
        raise ValueError(f'No {YEAR} field in {indicator}')

    result = {
        'title': title,
        'sourceUrl': f'{CATALOG}/{table}/?lang=uz',
        'sourceDataUrl': source_data_url,
        'sourceTitleUz': source_title,
        'indicatorCode': indicator,
        'values': {iso: value_kt(by_code[mhobt].get(YEAR_KEY)) for mhobt, iso in REGIONS.items()},
    }
    if crop_id in NOTES:
        result['note'] = NOTES[crop_id]
    return result


def build():
    crops = {crop: get_crop(crop, entry) for crop, entry in INDICATORS.items()}
    dry_beans = get_crop('dry-beans', (312, '0022', 'loviya', 'Dry bean harvest'))
    dry_beans['note'] = 'SIAT reports dry beans (loviya) as a grain-legume series without a species breakdown.'
    return {
        'year': YEAR,
        'unit': 'kt',
        'source': 'National Statistics Committee of the Republic of Uzbekistan · SIAT',
        'sourceLicense': 'CC BY 4.0',
        'scope': 'Annual gross harvest in all farm categories, by first-level administrative division.',
        'crops': crops,
        'unavailable': UNAVAILABLE,
        'relatedIndicators': {'dry-beans': dry_beans},
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('web/data/crop-production.json'))
    args = parser.parse_args()
    payload = build()
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + '\n')
    cells = [value for record in payload['crops'].values() for value in record['values'].values()]
    print(f'{len(payload["crops"])} SIAT crops, {len(cells)} ADM1 records, {cells.count(None)} missing, {cells.count(0)} source zeros')
