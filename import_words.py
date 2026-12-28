#!/usr/bin/env python3
"""Import FabVocab-MyWords.csv through the authenticated REST API.

Usage: FABVOCAB_TOKEN=... python import_words.py ../../FabVocab-MyWords.csv
Missing pos/definition/color values are deliberately imported as drafts.
"""
import csv
import json
import os
import sys
import urllib.error
import urllib.request

BASE_URL = os.environ.get('FABVOCAB_API_URL', 'https://d5d0gc015c4cuv4g8bgv.ccx97b51.apigw.yandexcloud.net')
TOKEN = os.environ.get('FABVOCAB_TOKEN')
VALID_COLORS = {'white', 'gray', 'black', 'red', 'yellow', 'green', 'blue', 'pink'}
VALID_POS = {'noun', 'verb', 'adjective', 'adverb', 'idiom', 'expression'}


def send(payload):
    request = urllib.request.Request(
        BASE_URL.rstrip('/') + '/words',
        data=json.dumps(payload).encode(),
        headers={'Content-Type': 'application/json', 'Authorization': f'Bearer {TOKEN}'},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode())


def main():
    if not TOKEN:
        raise SystemExit('Set FABVOCAB_TOKEN to a valid web session token')
    path = sys.argv[1] if len(sys.argv) > 1 else '../../FabVocab-MyWords.csv'
    created = failed = 0
    with open(path, encoding='utf-8-sig', newline='') as source:
        for line, row in enumerate(csv.DictReader(source), start=2):
            color = (row.get('color') or '').strip().lower()
            pos = (row.get('part of speech') or '').strip().lower()
            payload = {
                'word': (row.get('word') or '').strip(),
                'pos': pos,
                'color': color,
                'definition': (row.get('definition') or '').strip(),
                'translation': (row.get('translation') or '').strip(),
                'example': (row.get('example') or '').strip(),
            }
            payload['isDraft'] = not (payload['word'] and payload['definition'] and color in VALID_COLORS and pos in VALID_POS)
            try:
                send(payload)
                created += 1
            except urllib.error.HTTPError as exc:
                failed += 1
                print(f'Line {line}: {exc.read().decode()}', file=sys.stderr)
    print(f'Imported: {created}; failed: {failed}')


if __name__ == '__main__':
    main()
