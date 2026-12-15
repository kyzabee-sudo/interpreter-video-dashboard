#!/usr/bin/env python3
"""Offline public dashboard export from a trusted tracker XLSX."""
import argparse
import json
import os
import tempfile
from collections import defaultdict
from datetime import datetime
from itertools import groupby
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from openpyxl import load_workbook

METRICS = ('views', 'likes', 'comments')
SERIES = 'Interpreting Interpreter'
HOSTS = {'tiktok': {'tiktok.com', 'www.tiktok.com'}, 'youtube': {'youtube.com', 'www.youtube.com', 'youtu.be'},
         'x': {'x.com', 'www.x.com', 'twitter.com', 'www.twitter.com'},
         'instagram': {'instagram.com', 'www.instagram.com'}, 'facebook': {'facebook.com', 'www.facebook.com', 'm.facebook.com'}}


def read(sheet, required):
    values = iter(sheet.values)
    header = next(values)
    if not set(required) <= set(header) or len(set(header)) != len(header):
        raise ValueError(f'{sheet.title}: missing or duplicated column')
    return [dict(zip(header, row)) for row in values if any(x is not None for x in row)]


def minute(value):
    return value.isoformat(timespec='minutes') if value is not None else None


def public_url(value, platform):
    u = urlsplit(value)
    if u.scheme != 'https' or u.netloc not in HOSTS[platform] or not u.path.strip('/'):
        raise ValueError(f'Unsupported public URL for {platform}')
    if platform == 'youtube' and u.path == '/watch':
        from urllib.parse import parse_qs
        ids = parse_qs(u.query).get('v', [])
        if len(ids) != 1 or not ids[0].isascii() or not all(c.isalnum() or c in '-_' for c in ids[0]):
            raise ValueError('Invalid YouTube video ID')
        return f'https://{u.netloc}/watch?v={ids[0]}'
    return u._replace(query='', fragment='').geturl()


def tally(rows):
    return {'videos': len(rows), **{k: sum(r[k] or 0 for r in rows) for k in METRICS}}


def grouped(rows, key):
    groups = defaultdict(list)
    for r in rows:
        groups[key(r)].append(r)
    return groups


def video(row):
    title = (row['title'] or '').strip()
    return {'p': row['platform'], 'id': row['video_id'], 'url': public_url(row['url'], row['platform']),
            'title': title if len(title) <= 120 else title[:117]+'...',
            'posted': row['posted_date'].date().isoformat() if row['posted_date'] else None,
            'cs': row['content_series'], 'ep': row['series_key'], **{k: row[k] for k in METRICS},
            'prev_views': row['prev_views'], 'carried': row['carried_forward'],
            'collected': minute(row['last_collected']), 'prev_time': minute(row['prev_as_of']),
            'change': None if row['carried_forward'] else row['views_change']}


def qualified(rows, categories):
    for r in rows:
        if r['platform'] not in HOSTS or r['content_series'] not in categories:
            raise ValueError('Unrecognized platform or series')
        if not isinstance(r['video_id'], str) or not r['video_id']:
            raise ValueError('Video IDs must be nonempty text')
        if any(r[k] is not None and (type(r[k]) is not int or r[k] < 0) for k in METRICS):
            raise ValueError('Counts must be nonnegative integers or blank')


def export(workbook, config, previous, generated_at=None):
    b = load_workbook(workbook, read_only=True, data_only=True)
    common = ('platform','video_id','content_series',*METRICS)
    try:
        latest = read(b['Latest'], (*common,'url','title','series_title','series_key','posted_date',
                                     'prev_views','carried_forward','last_collected','prev_as_of','views_change'))
        history = read(b['Snapshots'], (*common,'snapshot_time'))
        summary = read(b['Series Summary'], ('episode','series_key','first_posted'))
    finally:
        b.close()
    names = config['content_series']
    qualified(latest, names)
    qualified(history, names)
    if not latest or not history:
        raise ValueError('Refusing empty tracker')
    ids = {(r['platform'],r['video_id']):r['series_key'] for r in latest}
    if len(ids) != len(latest):
        raise ValueError('Duplicate platform/video ID in Latest')
    videos = list(map(video, latest))
    # Same-date collections are used for recent change; older X observations
    # can still count towards totals even if the workbook flags them live.
    snapshot_day = max(r['snapshot_time'] for r in history).date().isoformat()
    old_order = {(v['p'], v['id']): i for i, v in enumerate(previous['videos'])}
    for v in videos:
        if (v['collected'] or '')[:10] != snapshot_day:
            v['change'] = None
    # Canonicalize only same-platform, same-date ties to the published order.
    videos.sort(key=lambda v: (list(HOSTS).index(v['p']), -(int((v['posted'] or '0000-00-00').replace('-', ''))),
                               old_order.get((v['p'], v['id']), len(old_order))))
    if any((v['cs'] == SERIES) != bool(v['ep']) for v in videos):
        raise ValueError('Series video missing key or non-series video has key')
    by_platform = grouped(videos, lambda r:r['p'])
    by_category = grouped(videos, lambda r:r['cs'])
    platforms = {p: {**tally(by_platform[p]), **{'series_'+k:v for k,v in tally(
        [x for x in by_platform[p] if x['cs']==SERIES]).items()}} for p in HOSTS}
    categories = {n: {**tally(by_category[n]), 'platforms': {p:tally(y) for p,y in
        grouped(by_category[n], lambda x:x['p']).items()}} for n in names}
    groups = {'series':tally(by_category[SERIES]), 'other':tally([x for x in videos if x['cs']!=SERIES])}
    episodes = []
    by_episode = grouped([x for x in videos if x['ep']], lambda x:x['ep'])
    cutoff = previous['last_snapshot']
    if minute(max(r['snapshot_time'] for r in history)) < cutoff or len(history) < previous['history_rows']:
        raise ValueError('Workbook history is older or shorter than published baseline')
    if previous['schema_version'] != config['schema_version'] or previous['timezone'] != 'America/Edmonton':
        raise ValueError('Unexpected prior dashboard schema or timezone')
    if not set(old_order) <= set(ids):
        raise ValueError('Known videos disappeared; review workbook before publication')
    e_trends = defaultdict(list, {e['key']:list(e['trend']) for e in previous['episodes']})
    rolling = {}
    timeline = list(previous['timeline'])
    for t,s in groupby(sorted(history,key=lambda r:r['snapshot_time']),lambda r:minute(r['snapshot_time'])):
        observed = list(s)
        changed_ep = {ids.get((r['platform'],r['video_id'])) for r in observed}
        for r in observed:
            rolling[(r['platform'],r['video_id'])] = r
        if t <= cutoff:
            continue
        by_p = grouped(rolling.values(),lambda r:r['platform'])
        by_cat = grouped(rolling.values(),lambda r:r['content_series'])
        ps = {p:{**tally(by_p[p]),'series_views':sum((r['views'] or 0) for r in by_p[p] if r['content_series']==SERIES)} for p in HOSTS}
        cats = {n:sum(r['views'] or 0 for r in by_cat[n]) for n in names}
        timeline.append(dict(time=t, platforms=ps, series_views=cats[SERIES],
                             other_views=sum(cats.values())-cats[SERIES],content_series_views=cats))
        eps=grouped([r for i,r in rolling.items() if ids.get(i)], lambda r:ids[(r['platform'],r['video_id'])])
        for key,rows in eps.items():
            ep_p=grouped(rows,lambda r:r['platform'])
            trend={p:{k:sum(r[k] for r in yy if r[k] is not None) if any(r[k] is not None for r in yy) else None
                      for k in METRICS} for p,yy in ep_p.items()}
            if key in changed_ep:
                e_trends[key].append(dict(time=t,platforms=trend,total_views=sum(a['views'] or 0 for a in trend.values())))
    old_episodes = {e['key']: e for e in previous['episodes']}
    for r in summary:
        key=r['series_key']
        rows=by_episode[key]
        by_p=grouped(rows,lambda x:x['p'])
        changes={}
        for p,y in by_p.items():
            subset=[v for v in y if v['change'] is not None]
            if subset:
                changes[p]=dict(views=sum(v['change'] for v in subset),since=min(v['prev_time'] for v in subset))
        def ordered_urls(p, members):
            seen = list(dict.fromkeys(v['url'] for v in members))
            previous_urls = old_episodes.get(key, {}).get('platforms',{}).get(p,{}).get('urls',[])
            return [u for u in previous_urls if u in seen] + [u for u in seen if u not in previous_urls]
        ep=dict(key=key,name=r['episode'], first_posted=r['first_posted'].date().isoformat() if r['first_posted'] else None,
                platforms={p:{**tally(y),'urls':ordered_urls(p,y)} for p,y in by_p.items()},
                **{'total_'+k:sum(v[k] or 0 for v in rows) for k in METRICS},
                change=dict(views=sum(a['views'] for a in changes.values()) if changes else None,platforms=changes),
                trend=e_trends[key])
        episodes.append(ep)
    if {e['key'] for e in episodes} != set(by_episode) or len(episodes) != len(by_episode):
        raise ValueError('Series Summary does not match Latest')
    return dict(generated_at=generated_at or datetime.now(ZoneInfo('America/Edmonton')).isoformat(timespec='seconds'),
                last_snapshot=timeline[-1]['time'], timezone='America/Edmonton', runs=[r['time'] for r in timeline],
                history_rows=len(history),platforms=platforms,groups=groups,timeline=timeline,episodes=episodes,
                **{k:config[k] for k in ('notes','metrics_available','schema_version','content_series')},
                categories=categories,videos=videos)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('workbook',type=Path)
    p.add_argument('config',type=Path,help='Static public methodology and category definitions')
    p.add_argument('previous',type=Path,help='Last published public dashboard JSON; preserves history')
    p.add_argument('output',type=Path)
    p.add_argument('--generated-at',help='Optional fixed generation time for regression checks')
    a=p.parse_args()
    if a.output.resolve() in {a.workbook.resolve(),a.config.resolve(),a.previous.resolve()}:
        p.error('output must be separate from inputs')
    result=export(a.workbook,json.loads(a.config.read_text()),json.loads(a.previous.read_text()),a.generated_at)
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=a.output.parent,delete=False) as f:
        try:
            json.dump(result,f,ensure_ascii=False,separators=(',',':'),allow_nan=False)
            f.write('\n')
            f.close()
            os.replace(f.name,a.output)
        finally:
            Path(f.name).unlink(missing_ok=True)


if __name__ == '__main__':
    main()
