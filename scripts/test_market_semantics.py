import unittest
from datetime import datetime
from market_semantics import classify, render_index, final_history


def t(s): return datetime.fromisoformat(s+'+09:00')


def session(phase='OPEN', day='2026-12-17', next_day='2026-12-18'):
    return dict(verified=True, phase=phase, expected_date=day,
                open_at=day+'T09:00:00+09:00', close_at=day+'T15:30:00+09:00',
                next_open_at=next_day+'T09:00:00+09:00')


def quote(**kw):
    # Actual incident values; provider quote timestamp is synthetic for this test.
    out=dict(name='코스피', date='2026-12-17', value=5121.76, change=82.07, change_pct=1.63,
             market_status='OPEN', fetch_state='ok', quote_at='2026-12-17T12:20:00+09:00',
             observed_at='2026-12-17T12:20:44+09:00',
             history=[dict(date='2026-12-16',close=5039.69),dict(date='2026-12-17',close=5122.57)])
    out.update(kw); return out


def close_quote():
    return quote(value=5153.66,change=113.97,change_pct=2.26,market_status='CLOSE',
                 quote_at='2026-12-17T15:30:00+09:00', observed_at='2026-12-17T15:40:00+09:00',
                 history=[dict(date='2026-12-16',close=5039.69),dict(date='2026-12-17',close=5153.66)])

class Tests(unittest.TestCase):
    def check(self,q,phase='OPEN',now='2026-12-17T12:20:46',s=None):
        return classify(q,now=t(now),session=s or session(phase))
    def test_incident_kospi(self):
        q=quote(); st=self.check(q); row=render_index(q,st)
        self.assertEqual(st['status'],'OPEN'); self.assertIn('장중',row['blog_title']); self.assertNotIn('마감',row['blog_title']); self.assertNotIn('코스피 종가',row['hook']); self.assertEqual(row['series'],[5039.69])
    def test_incident_kosdaq(self):
        q=quote(name='코스닥',value=738.4,change=5.88,change_pct=.8,history=[dict(date='2026-12-16',close=732.52),dict(date='2026-12-17',close=738.47)])
        r=render_index(q,self.check(q)); self.assertEqual(r['figure'],'738.40'); self.assertEqual(r['series'],[732.52])
    def test_close(self):
        q=close_quote(); st=self.check(q,'POST_CLOSE','2026-12-17T15:41:00'); self.assertEqual(st['status'],'CLOSE'); self.assertEqual(final_history(q,st)[-1]['close'],5153.66)
    def test_preopen(self): self.assertEqual(self.check(close_quote(),'PRE_OPEN','2026-12-18T05:38:18')['status'],'PRE_OPEN')
    def test_holiday(self):
        s=session('HOLIDAY','2026-12-17','2026-12-21'); self.assertEqual(self.check(close_quote(),now='2026-12-20T12:00:00',s=s)['status'],'HOLIDAY')
    def test_old_open(self): self.assertFalse(self.check(quote(),now='2026-12-17T12:35:00')['publishable'])
    def test_open_after_close(self): self.assertFalse(self.check(quote(),'POST_CLOSE','2026-12-17T15:31:00')['publishable'])
    def test_prior_close_during_open(self):
        self.assertFalse(self.check(close_quote(),now='2026-12-18T09:10:00',s=session('OPEN','2026-12-18','2026-12-21'))['publishable'])
    def test_missing_quote_time(self): self.assertFalse(self.check(quote(quote_at=None))['publishable'])
    def test_naive_timestamp(self): self.assertFalse(self.check(quote(quote_at='2026-12-17T12:20:00'))['publishable'])
    def test_failed_reuse(self): self.assertFalse(self.check(quote(fetch_state='fallback'))['publishable'])
    def test_missing_status(self): self.assertFalse(self.check(quote(market_status=''))['publishable'])
    def test_zero_change(self): self.assertIn('보합',render_index(quote(change=0,change_pct=0),self.check(quote(change=0,change_pct=0)))['short_hook'])
    def test_missing_change(self): self.assertFalse(self.check(quote(change=None))['publishable'])
    def test_future(self): self.assertFalse(self.check(quote(quote_at='2026-12-17T12:21:00+09:00'))['publishable'])
    def test_unverified_calendar(self): self.assertFalse(self.check(quote(),s=dict(session(),verified=False))['publishable'])
    def test_close_mismatch(self):
        q=close_quote(); q['history'][-1]['close']=5122.57; self.assertFalse(self.check(q,'POST_CLOSE','2026-12-17T15:41:00')['publishable'])
    def test_locked_text(self):
        q=quote(fetch_state='fallback'); row=render_index(q,self.check(q)); self.assertFalse(row['blog_title']); self.assertFalse(row['short_hook']); self.assertTrue(row['stale'])
    def test_expiry(self): self.assertEqual(self.check(quote())['valid_until'],'2026-12-17T12:35:00+09:00')
    def test_close_expiry(self): self.assertEqual(self.check(close_quote(),'POST_CLOSE','2026-12-17T15:41:00')['valid_until'],'2026-12-18T09:00:00+09:00')
    def test_nan(self): self.assertFalse(self.check(quote(value='nan'))['publishable'])

if __name__=='__main__': unittest.main()
