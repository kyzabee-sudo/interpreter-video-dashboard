import csv
import io
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from collect_youtube import fetch
from stage_metrics import COLUMNS, coverage, edmonton_time, observations, stage
from export_dashboard_data import export, public_url

BASE=Path(__file__).resolve().parent.parent/'data'/'dashboard.json'
STAMP=datetime.fromisoformat('2026-12-16T08:13:00-06:00')

class TestStage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base=json.loads(BASE.read_text())

    def test_partial_refresh_preserves_history_and_missing_values(self):
        v=next(v for v in self.base['videos'] if v['p']=='youtube' and v['ep'] and v['views'] is not None)
        key=(v['p'],v['id'])
        result=stage(self.base,{key:{'views':v['views']+4}},STAMP)
        self.assertEqual(result['timeline'][:-1],self.base['timeline'])
        self.assertEqual(result['platforms']['youtube']['views'],self.base['platforms']['youtube']['views']+4)
        vals={(x['p'],x['id']):x for x in result['videos']}
        self.assertEqual(vals[key]['change'],4)
        self.assertEqual(vals[key]['likes'],v['likes'])
        self.assertTrue(all(x['carried'] and x['change'] is None for i,x in vals.items() if i!=key))
        self.assertEqual(result['history_rows'],self.base['history_rows']+1)
        self.assertEqual(result['last_snapshot'],'2026-12-16T08:13')
        self.assertEqual(self.base['last_snapshot'],'2026-12-12T09:16')

    def test_edmonton_utc_conversion_and_old_zone_database(self):
        ref=datetime.fromisoformat('2026-12-16T14:13:00+00:00')
        self.assertEqual(edmonton_time(ref).isoformat(),'2026-12-16T08:13:00-06:00')
        from datetime import timedelta, timezone
        with patch('stage_metrics.ZoneInfo',return_value=timezone(timedelta(hours=-7))):
            with self.assertRaisesRegex(ValueError,'Stale Alberta'):
                edmonton_time(ref)

    def test_partial_coverage(self):
        v=next(v for v in self.base['videos'] if v['p']=='youtube')
        obs={(v['p'],v['id']):{'views':37}}
        summary=coverage(stage(self.base,obs,STAMP),obs)
        self.assertEqual(summary['youtube']['metrics']['views']['observed'],1)
        self.assertEqual(summary['youtube']['metrics']['likes']['observed'],0)
        self.assertEqual(summary['instagram']['observed_videos'],0)

    def test_reviewed_new_video(self):
        ident=('youtube','NewTest0000')
        r={'url':'https://www.youtube.com/shorts/NewTest0000','title':'New video','posted':'2026-12-15',
           'content_series':'Interpreting Interpreter','episode_key':'new-video-test','episode_name':'New video'}
        result=stage(self.base,{ident:{'views':0} },STAMP,{ident:r})
        v=next(v for v in result['videos'] if v['id']==ident[1])
        self.assertIsNone(v['change'])
        self.assertEqual(v['views'],0)
        self.assertIsNone(v['likes'])
        self.assertEqual(next(e for e in result['episodes'] if e['key']=='new-video-test')['trend'][0]['total_views'],0)

    def test_unknown_id_and_old_timestamp_fail(self):
        with self.assertRaises(ValueError):
            stage(self.base,{('youtube','unknown'):{'views':0}},STAMP)
        with self.assertRaises(ValueError):
            stage(self.base,{},datetime.fromisoformat('2026-12-11T11:00:00-06:00'))

    def test_csv_duplicate_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'in.csv'
            p.write_text(','.join(COLUMNS)+'\nyoutube,duplicate,1,,\nyoutube,duplicate,3,,\n')
            with self.assertRaises(ValueError):
                observations([p])

    def test_public_url_removes_extra_query(self):
        self.assertEqual(public_url('https://www.youtube.com/watch?v=abcd1234_09&token=strip','youtube'),
                         'https://www.youtube.com/watch?v=abcd1234_09')
        with self.assertRaises(ValueError):
            public_url('https://www.youtube.com@elsewhere.invalid/watch?v=123','youtube')

    def test_youtube_mock(self):
        def call(req,timeout):
            self.assertNotIn('test-key',req.full_url)
            self.assertEqual(req.get_header('X-goog-api-key'),'test-key')
            return io.BytesIO(b'{"items":[{"id":"v1","statistics":{"viewCount":"0","likeCount":"11"}}]}')
        self.assertEqual(fetch(['v1','v2'],'test-key',call),
                         [{'platform':'youtube','video_id':'v1','views':'0','likes':'11','comments':''}])

if __name__=='__main__':
    unittest.main()
