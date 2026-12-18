"""Proposed offline reference module, not installed in Life Radar.
Calendar must come from a verified exchange calendar (including exceptional hours).
All timestamp inputs must carry a timezone; no guessed observation timestamps.
"""
from datetime import datetime, timedelta
from math import isfinite


def parse_ts(x):
    try:
        t = datetime.fromisoformat(str(x).replace('Z', '+00:00'))
        return t if t.tzinfo is not None else None
    except (ValueError, TypeError):
        return None


def number(x):
    try:
        if isinstance(x, bool):
            return None
        n = float(str(x).replace(',', ''))
        return n if isfinite(n) else None
    except (ValueError, TypeError):
        return None


def classify(idx, *, now, session, max_age=timedelta(minutes=15)):
    """session: verified phase OPEN/POST_CLOSE/PRE_OPEN/HOLIDAY,
    expected_date (current session during OPEN/POST_CLOSE; previous session otherwise),
    open_at, close_at (for expected session), next_open_at (after expected session).
    idx: normalized provider fields, source_status, quote_at, observed_at, fetch_state.
    Legacy market_status is read as raw provider state, never as proof of freshness.
    """
    def fail(reason):
        return dict(status='STALE', stale=True, publishable=False,
                    stale_note=reason, valid_until=None)
    if now.tzinfo is None or not session.get('verified'):
        return fail('거래소 일정 미확인')
    phase = session.get('phase')
    if phase not in ('OPEN', 'POST_CLOSE', 'PRE_OPEN', 'HOLIDAY'):
        return fail('거래소 상태 미확인')
    opened, closed, next_open = (parse_ts(session.get(k)) for k in
                                  ('open_at', 'close_at', 'next_open_at'))
    if not (opened and closed and next_open and opened < closed < next_open):
        return fail('거래소 일정 불완전')
    if (phase == 'OPEN' and not opened <= now < closed) or (
        phase != 'OPEN' and not closed <= now < next_open):
        return fail('일정과 현재 시각 불일치')
    if idx.get('fetch_state') != 'ok':
        return fail('원본 시세 수집 실패 또는 미확인')
    quote, fetched = parse_ts(idx.get('quote_at')), parse_ts(idx.get('observed_at'))
    value = number(idx.get('value'))
    change, pct = number(idx.get('change')), number(idx.get('change_pct'))
    if not quote or not fetched or value is None or value <= 0 or change is None or pct is None:
        return fail('원본 시각 또는 수치 누락')
    if (change > 0 and pct < 0) or (change < 0 and pct > 0):
        return fail('등락폭과 등락률 방향 불일치')
    if quote > fetched or fetched > now:
        return fail('미래 시각 또는 시각 순서 오류')
    if idx.get('date') != session.get('expected_date') or quote.astimezone(opened.tzinfo).date().isoformat() != idx.get('date'):
        return fail('기대 거래일과 시세 거래일 불일치')
    raw = str(idx.get('source_status', idx.get('market_status', ''))).upper().strip()
    if phase == 'OPEN':
        if raw != 'OPEN' or not opened <= quote < closed or now - quote >= max_age:
            return fail('장중 시세 갱신 지연 또는 상태 불일치')
        status, expiry = 'OPEN', min(quote + max_age, closed)
    else:
        if raw != 'CLOSE' or quote < closed:
            return fail('확정 종가 미수신')
        matching = [h for h in idx.get('history', []) if h.get('date') == idx['date']]
        if len(matching) != 1 or number(matching[0].get('close')) != round(value, 2):
            return fail('종가와 일별 이력 불일치')
        status, expiry = {'POST_CLOSE':'CLOSE','PRE_OPEN':'PRE_OPEN','HOLIDAY':'HOLIDAY'}[phase], next_open
    return dict(status=status, stale=False, publishable=True,
                stale_note='', valid_until=expiry.isoformat())


def final_history(idx, state):
    """Historical rows strictly before quote date; same-day only after confirmation.
    The caller must validate earlier rows against actual exchange sessions.
    """
    day = idx.get('date')
    if not day:
        return []
    confirmed = state.get('status') in ('CLOSE', 'PRE_OPEN', 'HOLIDAY') and state.get('publishable')
    return [h for h in idx.get('history', []) if h.get('date') and
            (h['date'] < day or (confirmed and h['date'] == day)) and number(h.get('close')) is not None]


def render_index(idx, state):
    """All output fields share one normalized state. No publishable stale content."""
    name, day = idx.get('name', '지수'), idx.get('date')
    val, pct, change = (number(idx.get(k)) for k in ('value','change_pct','change'))
    status = state['status']
    figure = f'{val:,.2f}' if val is not None else '—'
    common = dict(state, figure=figure, basis_date=day, quote_at=idx.get('quote_at'),
                  observed_at=idx.get('observed_at'), series=[h['close'] for h in final_history(idx,state)][-14:])
    if not state['publishable']:
        return dict(common, hook=f'{name} 갱신 지연', interpret=state['stale_note'],
                    short_hook='', blog_title='', blog_summary='')
    if status == 'OPEN':
        when = parse_ts(idx['quote_at']).isoformat(timespec='minutes')
        label, context = '장중 지수', f'{when} 장중 기준'
    else:
        label = '종가' if status == 'CLOSE' else '직전 거래일 종가'
        context = f'{day} {label} 기준'
        if status == 'HOLIDAY': context = f'휴장일, {context}'
        if status == 'PRE_OPEN': context = f'개장 전, {context}'
    movement = f'전 거래일 종가 대비 {change:+,.2f}포인트({pct:+.2f}%)' if change or pct else '전 거래일 종가 대비 보합'
    sentence = f'{context} {name} {figure}, {movement}입니다.'
    return dict(common, hook=f'{name} {label}', interpret=sentence,
                short_hook=sentence, blog_title=f'{name} {figure} ({context})', blog_summary=sentence)
