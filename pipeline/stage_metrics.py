#!/usr/bin/env python3
"""Stage a dashboard refresh from reviewed metric CSVs, without network or publishing."""
import argparse
import copy
import csv
import json
import sys
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from export_dashboard_data import HOSTS, METRICS, SERIES, grouped, minute, public_url, tally

COLUMNS = ['platform','video_id',*METRICS]


def observations(paths):
    result={}
    for path in paths:
        with path.open(newline='',encoding='utf-8-sig') as f:
            reader=csv.DictReader(f)
            if reader.fieldnames!=COLUMNS:
                raise ValueError('Unexpected CSV header; only public metric columns are accepted')
            for r in reader:
                ident=r['platform'],r['video_id']
                if ident in result or ident[0] not in HOSTS or not ident[1]:
                    raise ValueError('Unexpected platform/ID or duplicate observation')
                vals={}
                for k in METRICS:
                    v=r[k]
                    if v=='':
                        continue
                    if not v.isascii() or not v.isdecimal():
                        raise ValueError('Counts must be nonnegative integer digits or blank')
                    vals[k]=int(v)
                if not vals:
                    raise ValueError('Observation must contain a count')
                result[ident]=vals
    if not result:
        raise ValueError('No observations to stage')
    return result


def catalog(path):
    headers=['platform','video_id','url','title','posted','content_series','episode_key','episode_name']
    with path.open(newline='',encoding='utf-8-sig') as f:
        reader=csv.DictReader(f)
        if reader.fieldnames!=headers:
            raise ValueError('Unexpected catalog header')
        rows={}
        for r in reader:
            ident=r['platform'],r['video_id']
            if ident in rows or ident[0] not in HOSTS or not ident[1]:
                raise ValueError('Unexpected platform/ID or duplicate catalog row')
            if not r['title'].strip() or date.fromisoformat(r['posted']).isoformat()!=r['posted']:
                raise ValueError('Invalid catalog title or posting date')
            r['url']=public_url(r['url'],ident[0])
            series=r['content_series']==SERIES
            if any(bool(r[k].strip())!=series for k in ('episode_key','episode_name')):
                raise ValueError('Episode information belongs only on Interpreting Interpreter rows')
            rows[ident]=r
    return rows


def edmonton_time(timestamp):
    tz=ZoneInfo('America/Edmonton')
    reference=datetime.fromisoformat('2026-12-16T14:13:00+00:00').astimezone(tz)
    if reference.isoformat()!='2026-12-16T08:13:00-06:00':
        raise ValueError('Stale Alberta time data; update the runner tz database before staging')
    if timestamp.tzinfo is None:
        raise ValueError('Timestamp must include a UTC offset')
    return timestamp.astimezone(tz)


def coverage(result, obs):
    videos=grouped(result['videos'],lambda v:v['p'])
    runs=defaultdict(dict)
    for (p,ident),row in obs.items():
        runs[p][ident]=row
    return {p:{'catalogued_videos':len(videos[p]),
               'observed_videos':len(runs[p]),
               'metrics':{m:{'observed':sum(m in fields for fields in runs[p].values()),
                             'not_observed':len(videos[p])-sum(m in fields for fields in runs[p].values())}
                          for m in METRICS}}
            for p in HOSTS}


def stage(previous, obs, timestamp, new_catalog=None):
    if previous['schema_version']!=2 or previous['timezone']!='America/Edmonton':
        raise ValueError('Unsupported dashboard schema')
    local=edmonton_time(timestamp)
    t=minute(local.replace(tzinfo=None))
    if t<=previous['last_snapshot']:
        raise ValueError('Snapshot must be newer than the prior snapshot')
    d=copy.deepcopy(previous)
    videos=d['videos']
    ids={(v['p'],v['id']) for v in videos}
    new_catalog=new_catalog or {}
    if len(ids)!=len(videos) or set(new_catalog)!=set(obs)-ids:
        raise ValueError('Duplicate prior ID or unknown video: need reviewed metadata before addition')
    ep_defs={e['key']:e for e in d['episodes']}
    for (p,ident),r in new_catalog.items():
        if r['content_series'] not in d['content_series'] or r['posted']>local.date().isoformat():
            raise ValueError('Unrecognized category or future posting date')
        key=r['episode_key'] or None
        if key and key in ep_defs and ep_defs[key]['name']!=r['episode_name']:
            raise ValueError('Episode name conflicts with existing key')
        if key not in ep_defs and key:
            ep_defs[key]={'key':key,'name':r['episode_name'],'first_posted':r['posted'],'platforms':{},'trend':[]}
            d['episodes'].append(ep_defs[key])
        title=r['title'].strip()
        videos.append({'p':p,'id':ident,'url':r['url'],'title':title if len(title)<=120 else title[:117]+'...',
            'posted':r['posted'],'cs':r['content_series'],'ep':key,**dict.fromkeys(METRICS),
            'collected':None,'prev_time':None,'prev_views':None})
    seen=Counter((v['p'],v['url']) for v in videos)
    if any(seen[p,r['url']]>1 for (p,_),r in new_catalog.items()):
        raise ValueError('New catalog URL duplicates an existing post')
    for v in videos:
        row=obs.get((v['p'],v['id']))
        v['change']=None
        v['carried']=not row or 'views' not in row
        if row:
            if 'views' in row:
                v['prev_views']=v['views']
                v['prev_time']=v['collected']
                v['change']=row['views']-v['views'] if v['views'] is not None else None
                v['collected']=t
            v.update(row)
    cats=grouped(videos,lambda v:v['cs'])
    ps=grouped(videos,lambda v:v['p'])
    series=cats[SERIES]
    d['platforms']={p:{**tally(ps[p]),**{'series_'+k:n for k,n in tally(
        [v for v in ps[p] if v['cs']==SERIES]).items()}} for p in HOSTS}
    d['categories']={c:{**tally(cats[c]),'platforms':{p:tally(g) for p,g in
        grouped(cats[c],lambda v:v['p']).items()}} for c in d['content_series']}
    d['groups']={'series':tally(series),'other':tally([v for v in videos if v['cs']!=SERIES])}
    d['timeline'].append({'time':t,'platforms':{p:{k:v for k,v in values.items() if k in ('videos',*METRICS,'series_views')}
        for p,values in d['platforms'].items()},'series_views':d['groups']['series']['views'],
        'other_views':d['groups']['other']['views'],
        'content_series_views':{c:values['views'] for c,values in d['categories'].items()}})
    e_v=grouped(series,lambda v:v['ep'])
    for e in d['episodes']:
        rows=e_v[e['key']]
        changes={}
        points={}
        for p,group in grouped(rows,lambda v:v['p']).items():
            platform=e['platforms'].setdefault(p, {'urls':[]})
            platform.update(tally(group))
            platform['urls']=list(dict.fromkeys(platform['urls']+[v['url'] for v in group]))
            points[p]={k:sum(v[k] for v in group if v[k] is not None) if any(v[k] is not None for v in group) else None for k in METRICS}
            updated=[v for v in group if v['change'] is not None]
            if updated:
                changes[p]={'views':sum(v['change'] for v in updated),'since':min(v['prev_time'] for v in updated)}
        posted=[v['posted'] for v in rows if v['posted']]
        if posted:
            e['first_posted']=min(posted)
        for k in METRICS:
            e['total_'+k]=sum(v[k] or 0 for v in rows)
        e['change']={'views':sum(p['views'] for p in changes.values()) if changes else None,'platforms':changes}
        if any((v['p'],v['id']) in obs for v in rows):
            e['trend'].append({'time':t,'platforms':points,'total_views':e['total_views']})
    d['episodes'].sort(key=lambda e:-e['total_views'])
    d['generated_at']=local.isoformat(timespec='seconds')
    d['last_snapshot']=t
    d['runs'].append(t)
    d['history_rows']+=len(obs)
    return d


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('previous',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('csv',type=Path,nargs='+')
    p.add_argument('--catalog',type=Path,help='Reviewed public metadata for exactly the new IDs in the metric CSVs')
    p.add_argument('--as-of',required=True,help='Explicit ISO 8601 observation time including UTC offset')
    a=p.parse_args()
    if a.output.exists():
        p.error('Choose a new staging JSON path')
    try:
        obs=observations(a.csv)
        result=stage(json.loads(a.previous.read_text()),obs,datetime.fromisoformat(a.as_of),catalog(a.catalog) if a.catalog else None)
    except (ValueError,KeyError,TypeError) as err:
        p.error(str(err))
    with a.output.open('x',encoding='utf-8') as f:
        json.dump(result,f,ensure_ascii=False,separators=(',',':'),allow_nan=False)
        f.write('\n')
    print(json.dumps({'staged_only':True,'coverage':coverage(result,obs)},indent=2),file=sys.stderr)


if __name__=='__main__':
    main()
