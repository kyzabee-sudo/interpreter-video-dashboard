#!/usr/bin/env python3
"""Read public YouTube statistics for known dashboard videos; write only a staged CSV."""
import argparse
import csv
import json
import os
import re
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

API = 'https://www.googleapis.com/youtube/v3/videos'
METRICS = ('views','likes','comments')


def fetch(ids, api_key, opener=urlopen):
    url = API+'?'+urlencode({'part':'statistics','id':','.join(ids)})
    req = Request(url, headers={'X-Goog-Api-Key':api_key,'Accept':'application/json'})
    try:
        with opener(req, timeout=30) as response:
            data=json.load(response)
    except HTTPError as e:
        raise ValueError(f'YouTube API returned HTTP {e.code}') from None
    except (URLError, TimeoutError, OSError, json.JSONDecodeError):
        raise ValueError('YouTube API request or response failed') from None
    rows=[]
    seen=set()
    for item in data['items']:
        ident=item['id']
        if ident not in ids or ident in seen:
            raise ValueError('Unexpected or duplicated YouTube result')
        seen.add(ident)
        stats=item.get('statistics',{})
        if not any(k+'Count' in stats for k in ('view','like','comment')):
            continue
        rows.append({'platform':'youtube','video_id':ident, **{k:stats.get(k[:-1]+'Count','') for k in METRICS}})
    return rows


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('dashboard',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('--new-ids',type=Path,help='Optional text file with reviewed newly published YouTube IDs, one per line')
    a=p.parse_args()
    if a.output.exists():
        p.error('Choose a new staging CSV path')
    key=os.environ.get('YOUTUBE_DATA_API_KEY')
    if not key:
        p.error('YOUTUBE_DATA_API_KEY must be supplied by the approved secret store')
    ids=[r['id'] for r in json.loads(a.dashboard.read_text())['videos'] if r['p']=='youtube']
    if a.new_ids:
        ids+=a.new_ids.read_text().split()
    if not ids or len(set(ids))!=len(ids) or any(not re.fullmatch(r'[A-Za-z0-9_-]{11}',i) for i in ids):
        p.error('Dashboard has no YouTube IDs or has invalid or repeated IDs')
    try:
        rows=[]
        for i in range(0,len(ids),50):
            rows.extend(fetch(ids[i:i+50],key))
    except (ValueError, KeyError, TypeError) as e:
        p.error(str(e))
    if not rows:
        p.error('No YouTube observations returned')
    with a.output.open('x',newline='',encoding='utf-8') as f:
        writer=csv.DictWriter(f,['platform','video_id',*METRICS])
        writer.writeheader()
        writer.writerows(rows)
    print(f'{len(rows)} observations from {len(ids)} known videos; missing IDs are not zeroed.',file=sys.stderr)


if __name__=='__main__':
    main()
