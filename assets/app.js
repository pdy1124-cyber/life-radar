/* 생활경제 레이더 — 화면 로직
   정적 JSON(data/*.json)을 읽어 7개 탭을 그립니다. 외부 라이브러리 없음. */
(function () {
  'use strict';

  var DATA_FILES = ['meta', 'macro', 'market', 'stocks', 'rates', 'realestate', 'applyhome', 'holidays', 'trade', 'bids', 'numbers', 'fieldday', 'news'];
  var LS_KEY = 'lifeRadar.dataGoKrKey.v1';
  var data = {};
  var runtime = { errors: [], failed: [], loaded: 0, renderedAt: null, loadedAt: 0 };
  /* 브라우저가 직접 호출하는 공개 API 결과(환율·코인) — 실패하면 수집 JSON으로 폴백 */
  var live = { fx: null, fxAt: null, fxSource: '', fxFallback: false, crypto: null, cryptoAt: null, cryptoLive: false };

  window.addEventListener('error', function (e) {
    runtime.errors.push(String(e.message || e.error || 'unknown error'));
  });
  window.addEventListener('unhandledrejection', function (e) {
    runtime.errors.push('promise: ' + String((e.reason && e.reason.message) || e.reason));
  });

  /* ---------- helpers ---------- */

  function $(sel, root) { return (root || document).querySelector(sel); }
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function num(n, digits) {
    if (n == null || isNaN(n)) return '—';
    return Number(n).toLocaleString('ko-KR', {
      minimumFractionDigits: digits || 0,
      maximumFractionDigits: digits || 0
    });
  }
  function signed(n, digits) {
    if (n == null || isNaN(n)) return '—';
    var v = Number(n);
    return (v > 0 ? '+' : '') + num(v, digits);
  }
  function manwon(v) {
    if (v == null) return '—';
    var eok = Math.floor(v / 10000);
    var rest = Math.round(v % 10000);
    if (eok > 0 && rest > 0) return eok + '억 ' + num(rest) + '만원';
    if (eok > 0) return eok + '억원';
    return num(rest) + '만원';
  }
  function wonBig(v) {
    if (v == null) return '—';
    if (v >= 100000000) return num(Math.round(v / 100000000), 1) + '억원';
    if (v >= 1000000) return num(Math.round(v / 1000000)) + '백만원';
    return num(v) + '원';
  }
  function today() {
    var d = new Date();
    return new Date(d.getFullYear(), d.getMonth(), d.getDate());
  }
  function parseDate(s) {
    if (!s) return null;
    var p = String(s).replace(/[.\/]/g, '-').split('-');
    if (p.length < 3) return null;
    var d = new Date(Number(p[0]), Number(p[1]) - 1, Number(p[2]));
    return isNaN(d.getTime()) ? null : d;
  }
  function dayDiff(dateStr) {
    var d = parseDate(dateStr);
    if (!d) return null;
    return Math.round((d - today()) / 86400000);
  }
  function ddayLabel(dateStr) {
    var n = dayDiff(dateStr);
    if (n == null) return '—';
    if (n === 0) return 'D-DAY';
    return n > 0 ? 'D-' + n : 'D+' + Math.abs(n);
  }
  function weekdayKR(dateStr) {
    var d = parseDate(dateStr);
    return d ? ['일', '월', '화', '수', '목', '금', '토'][d.getDay()] : '—';
  }
  function dateShort(s) {
    var d = parseDate(s);
    if (!d) return s || '—';
    return (d.getMonth() + 1) + '.' + String(d.getDate()).padStart(2, '0');
  }
  function dateFull(s) {
    var d = parseDate(s);
    if (!d) return s || '—';
    return d.getFullYear() + '.' + String(d.getMonth() + 1).padStart(2, '0') + '.' + String(d.getDate()).padStart(2, '0');
  }
  function minutesOf(hhmm) {
    var p = String(hhmm || '').split(':');
    return p.length === 2 ? Number(p[0]) * 60 + Number(p[1]) : null;
  }
  function toast(msg) {
    var t = $('#toast');
    if (!t) return;
    t.textContent = msg;
    t.classList.add('is-shown');
    clearTimeout(toast._timer);
    toast._timer = setTimeout(function () { t.classList.remove('is-shown'); }, 1600);
  }
  function emptyRow(cols, text) {
    return '<tr><td colspan="' + cols + '"><div class="empty">' + esc(text) + '</div></td></tr>';
  }

  /* 미니 추세선 — 라이브러리 없이 인라인 SVG로 그립니다. */
  function sparkline(values, opts) {
    opts = opts || {};
    var pts = (values || []).map(Number).filter(function (v) { return isFinite(v); });
    if (pts.length < 3) return '';
    var h = opts.height || 32;
    var min = Math.min.apply(null, pts);
    var max = Math.max.apply(null, pts);
    var span = (max - min) || 1;
    var step = 100 / (pts.length - 1);
    var coords = pts.map(function (v, i) {
      var x = (i * step).toFixed(2);
      var y = (h - 3 - ((v - min) / span) * (h - 6)).toFixed(2);
      return x + ',' + y;
    });
    var up = pts[pts.length - 1] >= pts[0];
    var color = opts.color || 'var(--accent)';
    var area = '0,' + (h - 1) + ' ' + coords.join(' ') + ' 100,' + (h - 1);
    var last = coords[coords.length - 1].split(',');
    return '<svg class="spark' + (opts.cls ? ' ' + opts.cls : '') + '" viewBox="0 0 100 ' + h + '" preserveAspectRatio="none" ' +
      'role="img" aria-label="' + esc(opts.label || '추이') + '">' +
      '<polygon points="' + area + '" fill="var(--accent-soft)"></polygon>' +
      '<polyline points="' + coords.join(' ') + '" fill="none" stroke="' + color + '" stroke-width="1.6" ' +
        'stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"></polyline>' +
      '<circle cx="' + last[0] + '" cy="' + last[1] + '" r="1.9" fill="' + color + '" vector-effect="non-scaling-stroke"></circle>' +
      '</svg>';
  }

  function seriesOf(list, key) {
    return (list || []).map(function (p) { return p && p[key]; });
  }

  /* ---------- 데이터 로드 ---------- */

  function loadData() {
    var stamp = Date.now();
    runtime.loaded = 0;
    runtime.failed = [];
    data = {};
    return Promise.all(DATA_FILES.map(function (name) {
      return fetch('data/' + name + '.json?v=' + stamp, { cache: 'no-store' })
        .then(function (res) {
          if (!res.ok) throw new Error('HTTP ' + res.status);
          return res.json().then(function (json) { return { name: name, json: json }; });
        })
        .catch(function (err) {
          runtime.failed.push(name + ': ' + err.message);
          return { name: name, json: null };
        });
    })).then(function (list) {
      list.forEach(function (row) {
        data[row.name] = row.json;
        if (row.json) runtime.loaded += 1;
      });
      runtime.loadedAt = Date.now();
    });
  }

  /* ---------- 브라우저 직접 호출 — 실시간 환율·코인 ---------- */

  var COIN_NAMES = { BTC: '비트코인', ETH: '이더리움', XRP: '리플', SOL: '솔라나', DOGE: '도지코인' };

  function clockText(d) {
    function p(n) { return (n < 10 ? '0' : '') + n; }
    return p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
  }
  function screenClock() {
    var el = $('#refresh-text');
    if (el) el.textContent = '화면 갱신 ' + clockText(new Date());
  }
  function krw(v, digits) {
    if (v == null || isNaN(v)) return '—';
    return Number(v).toLocaleString('ko-KR', { minimumFractionDigits: digits, maximumFractionDigits: digits }) + '원';
  }

  function renderFx() {
    var host = $('#fx-grid');
    if (!host) return;
    var hint = $('#fx-updated');
    var macro = data.macro || {};
    var macroUsd = (macro.items || []).filter(function (x) { return x.id === 'usdkrw'; })[0];
    var fx = live.fx;
    if (!fx) {
      /* 실시간 API 두 곳이 모두 실패 → 수집 파일의 한국은행 매매기준율(원/달러)만 표시 */
      var fallback = macroUsd ? Number(String(macroUsd.value).replace(/[^0-9.]/g, '')) : null;
      host.innerHTML = '<div class="card kpi"><span class="kpi-top"><span class="kpi-label">원/달러</span><span class="chip">한국은행</span></span>' +
        '<span class="kpi-value">' + (fallback != null ? krw(fallback, 2) : '—') + '</span>' +
        '<span class="kpi-detail">' + esc((macroUsd && macroUsd.detail) || '매매기준율') + ' · 실시간 API 응답 없음</span></div>';
      if (hint) hint.textContent = '실시간 API 응답 없음 — 수집 데이터(한국은행) 표시';
      return;
    }
    var rows = [
      { k: '원/달러', v: fx.usd, d: 2, s: 'USD', note: '미국 달러 1달러' },
      { k: '100엔', v: fx.jpy100, d: 2, s: 'JPY', note: '일본 엔 100엔' },
      { k: '원/위안', v: fx.cny, d: 2, s: 'CNY', note: '중국 위안 1위안' },
      { k: '원/유로', v: fx.eur, d: 2, s: 'EUR', note: '유로 1유로' }
    ];
    host.innerHTML = rows.map(function (r) {
      return '<div class="card kpi"><span class="kpi-top"><span class="kpi-label">' + r.k + '</span><span class="chip">' + r.s + '</span></span>' +
        '<span class="kpi-value">' + krw(r.v, r.d) + '</span>' +
        '<span class="kpi-detail">' + r.note + '</span></div>';
    }).join('');
    if (hint) {
      hint.textContent = '실시간 · ' + clockText(live.fxAt) + ' 조회 · ' + live.fxSource +
        (live.fxFallback ? ' (보조 소스)' : '') + ' · 장애 시 수집 데이터로 대체';
    }
  }

  function applyFx(d, source, fallback) {
    var rt = d && d.rates;
    if (!rt || !rt.KRW) return false;
    live.fx = {
      usd: rt.KRW,
      jpy100: rt.JPY ? rt.KRW / rt.JPY * 100 : null,
      cny: rt.CNY ? rt.KRW / rt.CNY : null,
      eur: rt.EUR ? rt.KRW / rt.EUR : null
    };
    live.fxAt = new Date();
    live.fxSource = source;
    live.fxFallback = !!fallback;
    return true;
  }

  function loadFxLive() {
    return fetch('https://open.er-api.com/v6/latest/USD?t=' + Date.now(), { cache: 'no-store' })
      .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (d) {
        if (!applyFx(d, 'open.er-api.com')) throw new Error('rates 없음');
      })
      .catch(function () {
        return fetch('https://api.frankfurter.dev/v1/latest?base=USD&symbols=KRW,JPY,CNY,EUR&t=' + Date.now(), { cache: 'no-store' })
          .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
          .then(function (d) { if (!applyFx(d, 'ECB 고시', true)) throw new Error('rates 없음'); })
          .catch(function () { live.fx = null; });
      })
      .then(function () { safe('fx', renderFx); });
  }

  function loadCryptoLive() {
    var markets = ['KRW-BTC', 'KRW-ETH', 'KRW-XRP', 'KRW-SOL'].join(',');
    return fetch('https://api.upbit.com/v1/ticker?markets=' + markets + '&t=' + Date.now(), { cache: 'no-store' })
      .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (list) {
        if (!Array.isArray(list) || !list.length) throw new Error('빈 응답');
        live.crypto = list.map(function (t) {
          var sym = String(t.market || '').split('-')[1] || '';
          return {
            symbol: sym,
            name: COIN_NAMES[sym] || sym,
            price: t.trade_price,
            change_pct: t.signed_change_rate * 100,
            change: t.signed_change_price
          };
        });
        live.cryptoAt = new Date();
        live.cryptoLive = true;
        safe('news', renderNews);
      })
      .catch(function () { live.crypto = null; live.cryptoLive = false; safe('news', renderNews); });
  }

  function refreshAll() {
    var b = $('#refresh-btn');
    if (b) b.classList.add('is-busy');
    var done = function () {
      if (b) b.classList.remove('is-busy');
      screenClock();
      toast('최신 데이터로 새로고침했습니다 (' + clockText(new Date()) + ')');
    };
    var jobs = [loadData().then(function () { renderAll(); renderStatus(); })].concat([loadFxLive(), loadCryptoLive()]);
    Promise.all(jobs).then(done, done);
    screenClock();
  }

  function bindRefresh() {
    var b = $('#refresh-btn');
    if (b) b.addEventListener('click', refreshAll);
    screenClock();
    document.addEventListener('visibilitychange', function () {
      if (document.visibilityState !== 'visible') return;
      if (!runtime.loadedAt || Date.now() - runtime.loadedAt > 5 * 60 * 1000) refreshAll();
      else renderAll(); /* 탭으로 돌아오면 유효시간을 다시 검사해 복사 잠금을 갱신 */
    });
  }

  /* ---------- 헤더 ---------- */

  function stampShort(iso) {
    var d = iso ? new Date(iso) : null;
    if (!d || isNaN(d.getTime())) return '';
    return pad2(d.getMonth() + 1) + '.' + pad2(d.getDate()) + ' ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }

  function renderHeader() {
    var meta = data.meta || {};
    var live = meta.mode === 'live';
    var run = meta.last_run || {};
    var failed = run.failed || 0;
    var badge = $('#mode-badge');
    if (badge) {
      badge.classList.toggle('is-live', live);
      badge.classList.toggle('is-warn', !!failed);
      badge.title = failed
        ? '이번 수집에서 실패한 데이터셋: ' + (run.results || []).filter(function (r) { return r.state === 'error'; })
            .map(function (r) { return r.dataset; }).join(', ')
        : '수집 시각 ' + stampShort(meta.generated_at);
    }
    var text = $('#mode-text');
    if (text) {
      var parts = [live ? '실데이터' : '샘플 데이터 · API 키 연동 전'];
      if (live && meta.generated_at) parts.push(stampShort(meta.generated_at) + ' 갱신');
      if (failed) parts.push('일부 지연 ' + failed + '건');
      text.textContent = parts.join(' · ');
    }
    var asof = $('#asof-text');
    if (asof) {
      var latest = '';
      (meta.datasets || []).forEach(function (d) { if (d.as_of && d.as_of > latest) latest = d.as_of; });
      asof.textContent = latest ? '기준 ' + dateFull(latest) : '기준 —';
      asof.title = '데이터셋마다 기준일이 다를 수 있습니다. 카드 하단 기준일을 함께 보세요.';
    }
  }

  /* ---------- 1. 요약 ---------- */

  function topDeposit() {
    var rows = ((data.rates && data.rates.products) || []).filter(function (p) {
      return p.type === '정기예금' && p.term === '12개월';
    });
    rows.sort(function (a, b) { return b.rate_max - a.rate_max; });
    return rows[0] || null;
  }
  function nextApply() {
    var list = ((data.applyhome && data.applyhome.items) || []).slice();
    list.sort(function (a, b) { return parseDate(a.apply_start) - parseDate(b.apply_start); });
    var upcoming = list.filter(function (i) { var d = dayDiff(i.apply_start); return d == null || d >= 0; });
    return upcoming[0] || list[0] || null;
  }
  function latestSemi() {
    var months = (data.trade && data.trade.months) || [];
    return months.length ? months[months.length - 1] : null;
  }

  function kpiCard(opts) {
    return '<button class="card kpi" data-goto="' + esc(opts.goto) + '">' +
      '<span class="kpi-top"><span class="kpi-label">' + esc(opts.label) + '</span>' +
      '<span class="chip ' + (opts.chipAccent ? 'is-accent' : 'is-quiet') + '">' + esc(opts.chip) + '</span></span>' +
      '<span class="kpi-value">' + esc(opts.value) + (opts.unit ? '<span class="kpi-unit">' + esc(opts.unit) + '</span>' : '') + '</span>' +
      (opts.spark ? '<span class="kpi-spark">' + opts.spark + '</span>' : '') +
      '<span class="kpi-delta">' + esc(opts.delta || '') + '</span>' +
      '<span class="kpi-foot"><span>' + esc(opts.source || '') + '</span><span>' + esc(opts.asof || '') + '</span></span>' +
      '</button>';
  }

  function renderOverview() {
    var wrap = $('#kpi-grid');
    if (!wrap) return;
    var out = [];
    var macro = data.macro || {};
    var market = data.market || {};

    (market.indices || []).forEach(function (idx) {
      var pct = Number(idx.change_pct);
      var info = marketStateInfo(idx);
      out.push(kpiCard({
        goto: 'market',
        label: idx.name + ' ' + info.label,
        chip: info.chip,
        chipAccent: info.valid,
        value: num(idx.value, 2),
        unit: '',
        spark: sparkline(seriesOf(finalHistory(idx), 'close'), { label: (idx.name || '지수') + ' 추이' }),
        delta: (pct > 0 ? '▲ ' : pct < 0 ? '▼ ' : '– ') + Math.abs(pct).toFixed(2) + '% · ' + signed(idx.change, 2) + (info.valid ? '' : ' (참고용)'),
        source: idx.source || '네이버 금융',
        asof: info.asof
      }));
    });

    var oil = (market.oils || [])[0];
    if (oil) {
      out.push(kpiCard({
        goto: 'market',
        label: oil.name + ' 배럴당',
        chip: '유가',
        value: num(oil.value, 2),
        unit: '달러',
        spark: sparkline(seriesOf(oil.history, 'close'), { label: oil.name + ' 추이' }),
        delta: signed(oil.change_pct, 2) + '% · ' + dateFull(oil.date),
        source: 'FRED',
        asof: dateFull(oil.date)
      }));
    }

    (macro.items || []).forEach(function (m) {
      var delta = m.change_note || (m.change ? signed(m.change, 2) : '');
      out.push(kpiCard({
        goto: 'rates',
        label: m.label,
        chip: datasetState('macro') === 'sample' ? '샘플' : (m.id === 'base_rate' ? 'ECOS' : m.id === 'usdkrw' ? '일간' : '월간'),
        value: m.value,
        unit: m.unit,
        spark: sparkline(seriesOf(m.history, 'value'), { label: m.label + ' 추이' }),
        delta: delta,
        source: '한국은행 ECOS',
        asof: m.period ? ((m.cadence === 'monthly' && m.period.length === 7)
          ? '기준 ' + m.period.slice(0, 4) + '년 ' + m.period.slice(5, 7) + '월'
          : '기준 ' + dateFull(m.date || m.period)) : (macro.as_of ? '기준 ' + dateFull(macro.as_of) : '')
      }));
    });

    var dep = topDeposit();
    if (dep) {
      out.push(kpiCard({
        goto: 'rates',
        label: '12개월 정기예금 최고',
        chip: datasetState('rates') === 'sample' ? '샘플' : '금리',
        value: dep.rate_max.toFixed(2),
        unit: '%',
        delta: dep.bank + ' · ' + dep.product,
        source: '금융상품한눈에',
        asof: data.rates.as_of ? '기준 ' + data.rates.as_of : ''
      }));
    }

    var ap = nextApply();
    if (ap) {
      out.push(kpiCard({
        goto: 'estate',
        label: '다음 청약 접수',
        chip: '청약',
        value: ddayLabel(ap.apply_start),
        unit: '',
        delta: ap.name + ' · ' + num(ap.units) + '세대',
        source: '청약홈',
        asof: dateShort(ap.apply_start) + ' 시작'
      }));
    }

    var semi = latestSemi();
    if (semi) {
      out.push(kpiCard({
        goto: 'trade',
        label: '반도체 수출',
        chip: '수출',
        chipAccent: true,
        value: num(semi.semiconductor / 100, 1),
        unit: '억 달러',
        delta: signed(semi.yoy_semiconductor, 1) + '% 전년동월',
        source: '관세청',
        asof: semi.month
      }));
    }
    wrap.innerHTML = out.join('');

    var qr = $('#quick-rate');
    if (qr) qr.textContent = dep ? dep.rate_max.toFixed(2) + '%' : '—';
    var qa = $('#quick-apply');
    if (qa) qa.textContent = ap ? ddayLabel(ap.apply_start) : '—';
    var qn = $('#quick-numbers');
    if (qn) qn.textContent = ((data.numbers && data.numbers.items) || []).length + '개';
  }

  /* ---------- 2. 금리·거시 ---------- */

  function rateRows() {
    var list = ((data.rates && data.rates.products) || []).slice();
    var type = $('#rate-type') ? $('#rate-type').value : 'all';
    var term = $('#rate-term') ? $('#rate-term').value : 'all';
    var bank = $('#rate-bank') ? $('#rate-bank').value : 'all';
    var sort = $('#rate-sort') ? $('#rate-sort').value : 'rate_desc';
    var all = list.length;

    list = list.filter(function (p) {
      return (type === 'all' || p.type === type) && (term === 'all' || p.term === term) && (bank === 'all' || p.bank === bank);
    });
    list.sort(function (a, b) {
      if (sort === 'rate_desc') return b.rate_max - a.rate_max;
      if (sort === 'rate_asc') return a.rate_max - b.rate_max;
      return String(a.bank).localeCompare(String(b.bank), 'ko');
    });

    var body = $('#rates-body');
    if (!body) return;
    body.innerHTML = list.length ? list.map(function (p) {
      var same = p.rate_min === p.rate_max;
      return '<tr>' +
        '<td><span class="chip">' + esc(p.type) + '</span></td>' +
        '<td class="strong">' + esc(p.bank) + '</td>' +
        '<td>' + esc(p.product) + '</td>' +
        '<td>' + esc(p.term) + '</td>' +
        '<td class="num">' + p.rate_min.toFixed(2) + '%</td>' +
        '<td class="num strong">' + (same ? '—' : p.rate_max.toFixed(2) + '%') + '</td>' +
        '<td class="source">' + esc(p.channel) + '</td>' +
        '</tr>';
    }).join('') : emptyRow(7, '조건에 맞는 상품이 없습니다. 필터를 바꿔 보세요.');

    var count = $('#rates-count');
    if (count) count.textContent = '전체 ' + all + '개 중 ' + list.length + '개';
    var note = $('#rates-note');
    if (note && data.rates) {
      note.innerHTML = '<span><strong>' + esc(data.rates.source) + '</strong> · 기준 ' + esc(data.rates.as_of || '—') +
        '. ' + esc(data.rates.notice || '공시 기준값입니다.') + '</span>';
    }
  }

  function fillRateFilters() {
    var banks = {};
    ((data.rates && data.rates.products) || []).forEach(function (p) { banks[p.bank] = 1; });
    var sel = $('#rate-bank');
    if (sel) {
      sel.innerHTML = '<option value="all">전체</option>' + Object.keys(banks).sort(function (a, b) {
        return a.localeCompare(b, 'ko');
      }).map(function (b) { return '<option value="' + esc(b) + '">' + esc(b) + '</option>'; }).join('');
    }
    ['#rate-type', '#rate-term', '#rate-bank', '#rate-sort'].forEach(function (sel) {
      var node = $(sel);
      if (node) node.addEventListener('change', rateRows);
    });
  }

  function renderMacro() {
    var wrap = $('#macro-grid');
    if (!wrap) return;
    var items = (data.macro && data.macro.items) || [];
    wrap.innerHTML = items.map(function (m) {
      var dir = m.change_dir === 'up' ? '▲' : m.change_dir === 'down' ? '▼' : '–';
      var spark = sparkline(seriesOf(m.history, 'value'), { height: 34, label: m.label + ' 추이' });
      return '<div class="card">' +
        '<div class="kpi-top"><span class="kpi-label">' + esc(m.label) + '</span><span class="chip is-quiet">' + esc(m.stat_code || 'ECOS') + '</span></div>' +
        '<div class="kpi-value" style="margin-top:10px">' + esc(m.value) + '<span class="kpi-unit">' + esc(m.unit) + '</span></div>' +
        (spark ? '<div class="macro-spark">' + spark + '</div>' : '') +
        '<div class="kpi-delta" style="margin-top:8px">' + dir + ' ' + esc(signed(m.change, 2)) + ' · ' + esc(m.change_note || '') + '</div>' +
        '<div class="kpi-foot"><span>' + esc(m.detail || '') + '</span><span>' + esc(m.period ? ((m.cadence === 'monthly' && m.period.length === 7) ? m.period.slice(0, 4) + '년 ' + m.period.slice(5, 7) + '월' : (m.date || m.period)) : ((data.macro && data.macro.as_of) || '')) + '</span></div>' +
        '</div>';
    }).join('') || '<div class="card empty">거시지표 데이터가 없습니다.</div>';
  }

  /* ---------- 2-1. 시장·유가 ---------- */

  function renderMarket() {
    var market = data.market || {};
    var indices = market.indices || [];
    var oils = market.oils || [];
    var fuel = market.fuel || [];

    var strip = $('#market-strip');
    if (strip) {
      var cells = indices.map(function (idx) {
        var pct = Number(idx.change_pct);
        var info = marketStateInfo(idx);
        return [idx.name + (info.valid ? ' · ' + info.chip : ' · 갱신 지연'), num(idx.value, 2),
          (pct > 0 ? '▲ ' : pct < 0 ? '▼ ' : '– ') + Math.abs(pct).toFixed(2) + '%' + (info.valid ? '' : ' (참고용)')];
      });
      oils.forEach(function (o) {
        if (cells.length < 4) cells.push([o.name, num(o.value, 2) + '달러', signed(o.change_pct, 2) + '%']);
      });
      if (fuel[0]) {
        var fuelCell = ['전국 ' + fuel[0].name, num(fuel[0].value, 1) + '원', signed(fuel[0].change, 1) + '원'];
        if (cells.length < 4) cells.push(fuelCell); else cells[3] = fuelCell;
      }
      while (cells.length < 4) cells.push(['—', '—', '']);
      strip.innerHTML = cells.slice(0, 4).map(function (row) {
        return '<div class="stat"><div class="label">' + esc(row[0]) + '</div><div class="value">' + esc(row[1]) +
          '</div><div class="stat-sub">' + esc(row[2]) + '</div></div>';
      }).join('');
    }

    var host = $('#market-indices');
    if (host) {
      host.innerHTML = indices.length ? indices.map(function (idx) {
        var pct = Number(idx.change_pct);
        var info = marketStateInfo(idx);
        var histRows = finalHistory(idx);
        var hist = histRows.map(function (h) { return Number(h.close); }).filter(isFinite);
        var lo = hist.length ? Math.min.apply(null, hist) : null;
        var hi = hist.length ? Math.max.apply(null, hist) : null;
        return '<article class="card market-card">' +
          '<div class="kpi-top"><span class="kpi-label">' + esc(idx.name) + '</span>' +
            '<span class="chip ' + (info.valid ? 'is-quiet' : 'is-stale') + '">' + esc(info.chip) + '</span>' +
            '<span class="chip ' + (pct >= 0 ? 'is-accent' : 'is-quiet') + '">' +
              (pct > 0 ? '▲ ' : pct < 0 ? '▼ ' : '– ') + Math.abs(pct).toFixed(2) + '%</span></div>' +
          '<div class="market-value">' + num(idx.value, 2) + '</div>' +
          '<div class="market-delta">' + signed(idx.change, 2) + ' · ' + esc(info.asof) + '</div>' +
          '<div class="market-chart">' + sparkline(seriesOf(histRows, 'close'),
            { height: 64, label: idx.name + ' 최근 ' + hist.length + '거래일 추이' }) + '</div>' +
          '<div class="market-foot"><span>최근 ' + hist.length + '거래일</span><span>최저 ' + num(lo, 2) + '</span><span>최고 ' + num(hi, 2) + '</span></div>' +
          '</article>';
      }).join('') : '<div class="card empty">지수 데이터가 없습니다.</div>';
    }

    var oilBody = $('#market-oil-body');
    if (oilBody) {
      oilBody.innerHTML = oils.length ? oils.map(function (o) {
        return '<tr>' +
          '<td class="strong">' + esc(o.name) + '</td>' +
          '<td class="num strong">' + num(o.value, 2) + '</td>' +
          '<td class="num">' + signed(o.change_pct, 2) + '%<span class="sub">' + signed(o.change, 2) + '달러</span></td>' +
          '<td class="num">' + esc(dateFull(o.date)) + '</td>' +
          '<td class="spark-cell">' + sparkline(seriesOf(o.history, 'close'),
            { height: 24, label: o.name + ' 추이' }) + '</td>' +
          '</tr>';
      }).join('') : emptyRow(5, '유가 데이터가 없습니다.');
    }

    var fuelHost = $('#market-fuel');
    if (fuelHost) {
      fuelHost.innerHTML = fuel.length ? fuel.map(function (f) {
        return '<div class="kv"><span class="k">' + esc(f.name) + ' 평균</span>' +
          '<span class="v">' + num(f.value, 1) + '원/L <span class="sub" style="display:inline;margin-left:8px">' +
            signed(f.change, 1) + '원 · ' + esc(dateFull(f.date)) + '</span></span></div>';
      }).join('') : '<div class="empty">국내 주유소 평균가는 오피넷 소스 키가 등록되면 다음 갱신부터 자동으로 채워집니다. 그동안은 국제유가 흐름으로 대신 봐 주세요.</div>';
    }

    var issued = $('#market-issued');
    if (issued) {
      var bits = [];
      if (market.as_of) bits.push('기준 ' + dateFull(market.as_of));
      if (market.fetched_at) bits.push('조회 ' + stampShort(market.fetched_at));
      if ((market.missing || []).length) bits.push('미수신 ' + market.missing.join(', '));
      issued.textContent = bits.join(' · ') || '—';
    }
    var fuelHint = $('#market-fuel-hint');
    if (fuelHint) {
      fuelHint.textContent = fuel.length ? '오피넷 전일 확정 평균가' : '오피넷 소스 키 미등록';
    }
  }

  /* ---------- 3. 부동산·청약 ---------- */

  function estateRows() {
    var list = ((data.realestate && data.realestate.items) || []).slice();
    var district = $('#re-district') ? $('#re-district').value : 'all';
    var q = $('#re-q') ? $('#re-q').value.trim() : '';
    var sort = $('#re-sort') ? $('#re-sort').value : 'date_desc';
    var all = list.length;

    list = list.filter(function (r) {
      if (district !== 'all' && r.district !== district) return false;
      if (!q) return true;
      var hay = (r.complex || '') + ' ' + (r.dong || '') + ' ' + (r.district || '');
      return hay.indexOf(q) >= 0;
    });
    list.sort(function (a, b) {
      if (sort === 'price_desc') return b.price - a.price;
      if (sort === 'price_asc') return a.price - b.price;
      if (sort === 'area_desc') return b.area - a.area;
      return parseDate(b.date) - parseDate(a.date);
    });

    var body = $('#re-body');
    if (body) {
      body.innerHTML = list.length ? list.map(function (r) {
        return '<tr>' +
          '<td>' + esc(r.district) + '</td>' +
          '<td><span class="strong">' + esc(r.complex) + '</span><span class="sub">' + esc(r.dong) + '</span></td>' +
          '<td class="num">' + Number(r.area).toFixed(2) + '㎡</td>' +
          '<td class="num">' + esc(r.floor) + '층</td>' +
          '<td class="num strong">' + manwon(r.price) + '</td>' +
          '<td class="num">' + dateFull(r.date) + '</td>' +
          '<td class="num">' + esc(r.build_year) + '</td>' +
          '</tr>';
      }).join('') : emptyRow(7, '조건에 맞는 실거래가 없습니다.');
    }

    var count = $('#re-count');
    if (count) count.textContent = '전체 ' + all + '건 중 ' + list.length + '건';

    var summary = $('#re-summary');
    if (summary) {
      var avg = list.length ? list.reduce(function (s, r) { return s + r.price; }, 0) / list.length : null;
      var max = list.length ? list.reduce(function (a, r) { return r.price > a.price ? r : a; }, list[0]) : null;
      var latest = list.length ? list.map(function (r) { return r.date; }).sort().pop() : null;
      summary.className = 'stat-strip is-four';
      summary.innerHTML = [
        ['표시 건수', num(list.length) + '건', ''],
        ['평균 거래가', avg ? manwon(avg) : '—', ''],
        ['최고 거래가', max ? manwon(max.price) : '—', ''],
        ['최근 계약일', latest ? dateFull(latest) : '—', '']
      ].map(function (row) {
        return '<div class="stat"><div class="label">' + row[0] + '</div><div class="value">' + row[1] + '</div></div>';
      }).join('');
    }
  }

  function fillEstateFilters() {
    var districts = ((data.realestate && data.realestate.districts) || []).map(function (d) { return d.name; });
    if (!districts.length) {
      var seen = {};
      ((data.realestate && data.realestate.items) || []).forEach(function (r) { seen[r.district] = 1; });
      districts = Object.keys(seen);
    }
    var sel = $('#re-district');
    if (sel) {
      sel.innerHTML = '<option value="all">전체</option>' + districts.map(function (d) {
        return '<option value="' + esc(d) + '">' + esc(d) + '</option>';
      }).join('');
      sel.addEventListener('change', estateRows);
    }
    var q = $('#re-q');
    if (q) q.addEventListener('input', estateRows);
    var sort = $('#re-sort');
    if (sort) sort.addEventListener('change', estateRows);
  }

  var calState = null;

  function renderCalendar() {
    var host = $('#calendar');
    if (!host) return;
    var holidays = (data.holidays && data.holidays.items) || [];
    var applies = (data.applyhome && data.applyhome.items) || [];

    if (!calState) {
      var base = nextApply();
      var d = base ? parseDate(base.apply_start) : new Date();
      calState = { y: d.getFullYear(), m: d.getMonth() };
    }
    var y = calState.y, m = calState.m;
    var first = new Date(y, m, 1);
    var startDow = first.getDay();
    var daysInMonth = new Date(y, m + 1, 0).getDate();
    var prevDays = new Date(y, m, 0).getDate();
    var cells = [];
    var todayD = today();

    function holidayOf(iso) {
      for (var i = 0; i < holidays.length; i++) if (holidays[i].date === iso) return holidays[i];
      return null;
    }
    function applyOn(iso) {
      return applies.some(function (a) {
        return iso >= a.apply_start && iso <= a.apply_end;
      });
    }
    function iso(yy, mm, dd) {
      return yy + '-' + String(mm + 1).padStart(2, '0') + '-' + String(dd).padStart(2, '0');
    }

    for (var i = 0; i < startDow; i++) {
      var pd = prevDays - startDow + i + 1;
      cells.push('<div class="cal-day is-out">' + pd + '</div>');
    }
    for (var dnum = 1; dnum <= daysInMonth; dnum++) {
      var isoDate = iso(y, m, dnum);
      var cls = 'cal-day';
      var hol = holidayOf(isoDate);
      if (hol) cls += ' is-holiday';
      if (applyOn(isoDate)) cls += ' has-event';
      if (todayD.getFullYear() === y && todayD.getMonth() === m && todayD.getDate() === dnum) cls += ' is-today';
      cells.push('<div class="' + cls + '" title="' + esc(hol ? hol.name : '') + '">' + dnum + '</div>');
    }
    var tail = (7 - ((startDow + daysInMonth) % 7)) % 7;
    for (var t = 1; t <= tail; t++) cells.push('<div class="cal-day is-out">' + t + '</div>');

    host.innerHTML =
      '<div class="cal-head">' +
        '<span class="cal-title">' + y + '년 ' + (m + 1) + '월</span>' +
        '<span style="display:flex;gap:4px">' +
          '<button class="btn is-small" type="button" data-cal="-1" aria-label="이전 달">이전</button>' +
          '<button class="btn is-small" type="button" data-cal="1" aria-label="다음 달">다음</button>' +
        '</span>' +
      '</div>' +
      '<div class="cal-grid">' +
        ['일', '월', '화', '수', '목', '금', '토'].map(function (d) { return '<div class="cal-dow">' + d + '</div>'; }).join('') +
        cells.join('') +
      '</div>' +
      '<p class="hint" style="margin:12px 0 0">점 표시 = 청약 접수 기간 · 파란 날짜 = 공휴일</p>';

    host.querySelectorAll('[data-cal]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var step = Number(btn.getAttribute('data-cal'));
        var nm = calState.m + step;
        calState = { y: calState.y + Math.floor(nm / 12), m: ((nm % 12) + 12) % 12 };
        renderCalendar();
      });
    });

    var label = $('#apply-month');
    if (label) label.textContent = y + '년 ' + (m + 1) + '월 기준';

    var list = $('#apply-list');
    if (list) {
      var sorted = applies.slice().sort(function (a, b) { return parseDate(a.apply_start) - parseDate(b.apply_start); });
      list.innerHTML = sorted.length ? sorted.map(function (a) {
        var dd = dayDiff(a.apply_start);
        var state = dd == null ? '—' : dd > 0 ? 'D-' + dd : dd === 0 ? 'D-DAY' : (dayDiff(a.apply_end) >= 0 ? '접수중' : '마감');
        return '<div class="kv" style="align-items:flex-start">' +
          '<span><span style="color:var(--navy);font-weight:600">' + esc(a.name) + '</span>' +
          '<span class="sub" style="display:block;margin-top:4px">' + esc(a.region) + ' · ' + esc(a.type) + ' · ' + num(a.units) + '세대 · ' + esc(a.price || '') + '</span>' +
          '<span class="sub" style="display:block">접수 ' + dateShort(a.apply_start) + '~' + dateShort(a.apply_end) + ' · 당첨 ' + dateShort(a.winner) + '</span></span>' +
          '<span class="v">' + esc(state) + '</span>' +
          '</div>';
      }).join('') : '<div class="empty">청약 일정이 없습니다.</div>';
    }
  }

  function renderHolidays() {
    var body = $('#holiday-body');
    if (!body) return;
    var list = ((data.holidays && data.holidays.items) || []).slice();
    list.sort(function (a, b) { return parseDate(a.date) - parseDate(b.date); });
    var upcoming = list.filter(function (h) { return dayDiff(h.date) >= 0; });
    var rows = upcoming.slice(0, 9);
    if (rows.length < 3) {
      var past = list.filter(function (h) { return dayDiff(h.date) < 0; }).slice(-3);
      rows = past.concat(upcoming).sort(function (a, b) { return parseDate(a.date) - parseDate(b.date); });
    }
    body.innerHTML = rows.length ? rows.map(function (h) {
      var n = dayDiff(h.date);
      return '<tr>' +
        '<td>' + dateFull(h.date) + '</td>' +
        '<td>' + weekdayKR(h.date) + '</td>' +
        '<td class="strong">' + esc(h.name) + '</td>' +
        '<td class="num">' + (n >= 0 ? ddayLabel(h.date) : '지남') + '</td>' +
        '</tr>';
    }).join('') : emptyRow(4, '공휴일 데이터가 없습니다.');
  }

  /* ---------- 4. 수출·입찰 ---------- */

  function renderTrade() {
    var months = (data.trade && data.trade.months) || [];
    var bars = $('#trade-bars');
    if (bars) {
      if (!months.length) {
        bars.innerHTML = '<div class="empty" style="width:100%">수출 데이터가 없습니다.</div>';
      } else {
        var max = Math.max.apply(null, months.map(function (m) { return Math.max(m.total, m.semiconductor); }));
        bars.innerHTML = months.map(function (m) {
          var hs = Math.round((m.semiconductor / max) * 100);
          var ht = Math.round((m.total / max) * 100);
          return '<div class="bar-col">' +
            '<div class="bar-group">' +
              '<div class="bar semi" style="height:' + hs + '%" title="반도체 ' + num(m.semiconductor) + '"></div>' +
              '<div class="bar total" style="height:' + ht + '%" title="전체 ' + num(m.total) + '"></div>' +
            '</div>' +
            '<div class="bar-caption">' + esc(m.month.slice(5)) + '월<span class="val">반도체 ' + num(Math.round(m.semiconductor / 10) / 10, 1) + '억$</span></div>' +
            '</div>';
        }).join('');
      }
    }

    var body = $('#trade-body');
    if (body) {
      var items = (data.trade && data.trade.items) || [];
      body.innerHTML = items.length ? items.map(function (it) {
        return '<tr>' +
          '<td class="strong">' + esc(it.name) + '</td>' +
          '<td>' + esc(it.hs) + '</td>' +
          '<td class="num">' + num(it.value) + '</td>' +
          '<td class="num">' + signed(it.yoy, 1) + '%</td>' +
          '<td class="num">' + Number(it.share).toFixed(1) + '%</td>' +
          '</tr>';
      }).join('') : emptyRow(5, '품목 데이터가 없습니다.');
    }

    var unit = $('#trade-unit');
    if (unit && data.trade) unit.textContent = '단위: ' + (data.trade.unit || '백만 달러') + ' · 기준 ' + (data.trade.as_of || '—');
  }

  function bidsRows() {
    var all = (data.bids && data.bids.items) || [];
    var q = $('#bids-q') ? $('#bids-q').value.trim() : '';
    var cat = $('#bids-cat') ? $('#bids-cat').value : 'all';
    var list = all.filter(function (b) {
      if (cat !== 'all' && b.category !== cat) return false;
      if (!q) return true;
      return ((b.title || '') + ' ' + (b.org || '')).indexOf(q) >= 0;
    });
    list.sort(function (a, b) {
      return (parseDate(String(a.close).slice(0, 10)) || 0) - (parseDate(String(b.close).slice(0, 10)) || 0);
    });
    var body = $('#bids-body');
    if (body) {
      body.innerHTML = list.length ? list.map(function (b) {
        var dd = dayDiff(String(b.close).slice(0, 10));
        var state = dd == null ? '—' : dd > 0 ? 'D-' + dd : dd === 0 ? 'D-DAY' : '마감';
        return '<tr>' +
          '<td><span class="strong">' + esc(b.title) + '</span></td>' +
          '<td>' + esc(b.org) + '</td>' +
          '<td><span class="chip">' + esc(b.category) + '</span></td>' +
          '<td class="num">' + wonBig(b.price) + '</td>' +
          '<td class="num">' + esc(b.close) + '</td>' +
          '<td class="num">' + esc(state) + '</td>' +
          '</tr>';
      }).join('') : emptyRow(6, '조건에 맞는 공고가 없습니다.');
    }
    var count = $('#bids-count');
    if (count) count.textContent = '전체 ' + all.length + '건 중 ' + list.length + '건';
  }

  function bindBids() {
    var q = $('#bids-q');
    if (q) q.addEventListener('input', bidsRows);
    var c = $('#bids-cat');
    if (c) c.addEventListener('change', bidsRows);
  }

  /* ---------- 5. 오늘의 숫자 ---------- */

  var FRESH_DAYS = { macro: 65, rates: 45, realestate: 90, applyhome: 65, trade: 75, bids: 30, fieldday: 3 };
  var FETCH_MAX_DAYS = 7;

  function datasetState(id) {
    var ds = (data.meta && data.meta.datasets) || [];
    for (var i = 0; i < ds.length; i++) if (ds[i].id === id) return ds[i].state;
    return 'sample';
  }

  /* 시장 지수·종목 시세는 닷 검토 패키지(number_gate.js)의 numberGate 로 판정한다.
     화면 표시·복사·내보내기 시점마다 다시 검사한다(fail closed). */
  function equityGate(it, now) {
    if (!it || typeof numberGate !== 'function' || typeof it.status !== 'string') return false;
    return numberGate(it, now == null ? Date.now() : now);
  }

  function isEquityItem(it) {
    return !!it && it.dataset === 'market' && typeof it.status === 'string' &&
      (('publishable' in it) || ('valid_until' in it) || ('quote_at' in it));
  }

  function marketStateInfo(idx, now) {
    var live = equityGate(idx, now);
    if (!live) {
      var why = (idx && (idx.stale_note || '')) || '';
      return { valid: false, chip: '갱신 지연', label: '시세 확인 불가', asof: why ? '갱신 지연 — ' + why : '갱신 지연 — 유효시간 만료·상태 확인 불가' };
    }
    var st = idx.status;
    if (st === 'OPEN') return { valid: true, chip: '장중', label: '장중 지수', asof: stampMin(idx.quote_at) + ' 장중 기준' };
    if (st === 'CLOSE') return { valid: true, chip: '종가', label: '종가', asof: dateFull(idx.date) + ' 종가' };
    if (st === 'PRE_OPEN') return { valid: true, chip: '개장 전', label: '직전 거래일 종가', asof: '개장 전 · ' + dateFull(idx.date) + ' 직전 거래일 종가' };
    if (st === 'HOLIDAY') return { valid: true, chip: '휴장일', label: '직전 거래일 종가', asof: '휴장일 · ' + dateFull(idx.date) + ' 종가' };
    return { valid: false, chip: '확인 불가', label: '시세 확인 불가', asof: '상태 확인 불가' };
  }

  function quoteStateLabel(q) {
    if (!equityGate(q)) return '갱신 지연 — 참고용';
    if (q.status === 'OPEN') return '장중';
    if (q.status === 'CLOSE') return '종가';
    if (q.status === 'PRE_OPEN') return '개장 전 · 직전 거래일 종가';
    if (q.status === 'HOLIDAY') return '휴장일 · 직전 거래일 종가';
    return '시세';
  }

  function finalHistory(idx) {
    // 확정 종가가 확인된 경우에만 당일 행을 이력에 포함한다(장중 값을 일별 종가로 쓰지 않음).
    var confirmed = equityGate(idx) && (idx.status === 'CLOSE' || idx.status === 'PRE_OPEN' || idx.status === 'HOLIDAY');
    return (idx.history || []).filter(function (h) {
      if (!h || !h.date) return false;
      return h.date < idx.date || (confirmed && h.date === idx.date);
    });
  }

  function numberStatus(it, now) {
    var t = now == null ? Date.now() : now;
    var reasons = [];
    if (isEquityItem(it)) {
      if (it.stale) reasons.push(it.stale_note || '직전 수집 실패');
      else if (!equityGate(it, t)) reasons.push(it.stale_note || '시세 유효시간 만료 또는 상태 확인 불가');
      return { stale: reasons.length > 0, reasons: reasons, age: dayDiff(it.basis_date), equity: true };
    }
    if (it.stale) reasons.push(it.stale_note || '직전 수집 실패');
    if (it.fetch_state && it.fetch_state !== 'ok') reasons.push('이전 값 재사용');
    if (datasetState(it.dataset) === 'error') reasons.push('API 수집 오류');
    if (datasetState(it.dataset) === 'sample') reasons.push('샘플 데이터 — 인증키 미등록');
    var limit = FRESH_DAYS[it.dataset] != null ? FRESH_DAYS[it.dataset] : 7;
    var age = dayDiff(it.basis_date);
    if (!it.basis_date) {
      reasons.push('기준일 누락');
    } else if (age != null && -age > limit) {
      reasons.push('기준일 ' + (-age) + '일 경과');
    }
    var seen = it.observed_at || it.fetched_at || null;
    var seenAt = seen ? new Date(seen) : null;
    if (seenAt && !isNaN(seenAt.getTime())) {
      var hours = (t - seenAt.getTime()) / 3600000;
      if (hours > FETCH_MAX_DAYS * 24) reasons.push('마지막 수집 ' + Math.floor(hours / 24) + '일 전');
    }
    return { stale: reasons.length > 0, reasons: reasons, age: age };
  }

  function stampMin(iso) {
    var d = iso ? new Date(iso) : null;
    if (!d || isNaN(d.getTime())) return '—';
    return d.getFullYear() + '.' + pad2(d.getMonth() + 1) + '.' + pad2(d.getDate()) + ' ' +
      pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }

  function renderNumbers() {
    var grid = $('#numbers-grid');
    if (!grid) return;
    var d = data.numbers || {};
    var items = d.items || [];
    var staleCount = 0;
    var basisList = [];
    var ordered = items.slice().sort(function (a, b) {
      return (numberStatus(a).stale ? 1 : 0) - (numberStatus(b).stale ? 1 : 0);
    });

    grid.innerHTML = ordered.length ? ordered.map(function (it) {
      var status = numberStatus(it);
      if (status.stale) staleCount += 1;
      if (it.basis_date) basisList.push(it.basis_date);
      var locked = status.stale;
      var badge = locked
        ? '<span class="chip is-stale" title="' + esc(status.reasons.join(' · ')) + '">갱신 지연 — 대본 사용 제외</span>'
        : '<span class="chip is-quiet">대본 사용 가능' + (status.equity ? ' · ' + esc(quoteStateLabel(it)) : '') + '</span>';
      var shortText = copyTextOf(it, 'short');
      /* 잠긴 항목은 대체 제목·요약을 지어내지 않는다 */
      var blogTitle = it.blog_title || '';
      var blogSummary = it.blog_summary || '';
      var spark = it.series && it.series.length > 2
        ? sparkline(it.series, { height: 44, label: it.hook + ' 추이' }) : '';
      var btn = function (kind, label) {
        return '<button class="btn is-small" type="button" data-copy="' + esc(it.id) + '" data-kind="' + kind + '"' +
          (locked ? ' disabled title="갱신 지연 항목은 대본에서 제외됩니다"' : '') + '>' + label + '</button>';
      };
      return '<article class="number-card' + (locked ? ' is-stale' : '') + '">' +
        '<div class="kpi-top"><span class="chip is-accent">' + esc(it.tag) + '</span>' + badge + '</div>' +
        '<div class="figure-row"><div class="figure">' + esc(it.figure) + '</div>' +
          (spark ? '<div class="figure-spark">' + spark + '</div>' : '') + '</div>' +
        '<div class="hook">' + esc(it.hook) + '</div>' +
        '<p class="interpret" style="margin:0">' + esc(it.interpret) + '</p>' +
        '<div class="copy-block">' +
          '<div class="copy-head"><span class="copy-label">쇼츠 훅</span>' + btn('short', '복사') + '</div>' +
          '<p class="copy-text">' + esc(shortText) + '</p>' +
        '</div>' +
        '<div class="copy-block">' +
          '<div class="copy-head"><span class="copy-label">블로그 소재</span>' + btn('blog', '복사') + '</div>' +
          '<p class="copy-text"><b>제목</b> ' + esc(blogTitle) + '</p>' +
          '<p class="copy-text"><b>요약</b> ' + esc(blogSummary) + '</p>' +
        '</div>' +
        '<div class="number-meta">' +
          '<span>출처 <b>' + esc(it.source || '—') + '</b></span>' +
          '<span>기준일 <b>' + esc(dateFull(it.basis_date)) + '</b></span>' +
          '<span>조회 <b>' + esc(stampMin(it.observed_at || it.fetched_at || d.generated_at || d.fetched_at)) + '</b></span>' +
        '</div>' +
        (locked ? '<p class="stale-note">제외 사유: ' + esc(status.reasons.join(', ')) + ' — 수집기가 정상화되면 자동으로 풀립니다.</p>' : '') +
        '<div class="foot">' +
          '<span class="source">' + (locked ? '복사 잠금' : '수치·해석·출처·기준일을 한 번에') + '</span>' +
          btn('all', '전체 복사') +
        '</div>' +
        '</article>';
    }).join('') : '<div class="card empty">오늘의 숫자가 없습니다.</div>';

    var usable = items.length - staleCount;
    var summary = $('#numbers-summary');
    if (summary) {
      var latestBasis = basisList.sort().pop();
      summary.innerHTML = [
        ['대본 사용 가능', num(usable) + '개'],
        ['갱신 지연 제외', num(staleCount) + '개'],
        ['최신 기준일', latestBasis ? dateFull(latestBasis) : '—'],
        ['마지막 수집', stampMin(d.fetched_at)]
      ].map(function (row) {
        return '<div class="stat"><div class="label">' + row[0] + '</div><div class="value">' + esc(row[1]) + '</div></div>';
      }).join('');
    }

    var meta = $('#numbers-meta');
    if (meta) meta.textContent = items.length + '개 · 사용 가능 ' + usable + '개 · 생성 ' + (d.generated_at ? stampMin(d.generated_at) : (d.as_of || '—'));
  }

  function copyTextOf(it, kind) {
    if (kind === 'short') return it.short_hook || '';
    if (kind === 'blog') {
      var lines = [];
      if (it.blog_title) lines.push(it.blog_title);
      if (it.blog_summary) lines.push(it.blog_summary);
      return lines.join('\n\n');
    }
    var parts = [];
    if (it.figure || it.hook) parts.push((it.figure || '') + ' — ' + (it.hook || ''));
    if (it.interpret) parts.push(it.interpret);
    if (!parts.length) return '';
    return parts.join('. ') + ' (출처: ' + (it.source || '—') + ', 기준일: ' + dateFull(it.basis_date) +
      ', 조회: ' + stampMin(it.observed_at || it.fetched_at ||
        (data.numbers && (data.numbers.generated_at || data.numbers.fetched_at))) + ')';
  }

  function copyNumber(id, kind) {
    var items = (data.numbers && data.numbers.items) || [];
    var it = null;
    for (var i = 0; i < items.length; i++) if (items[i].id === id) it = items[i];
    if (!it) return;
    /* 복사 버튼을 누르는 그 시점에 유효시간·시장 상태를 다시 검사한다 */
    var status = numberStatus(it, Date.now());
    if (status.stale) {
      toast('갱신 지연 항목입니다 — 대본 사용 제외');
      renderNumbers();
      return;
    }
    var text = copyTextOf(it, kind || 'all');
    if (!text) {
      toast('복사할 문구가 없습니다 — 갱신 지연 또는 문구 미생성');
      renderNumbers();
      return;
    }
    var msg = kind === 'short' ? '쇼츠 훅을 복사했습니다'
      : kind === 'blog' ? '블로그 제목·요약을 복사했습니다'
      : '복사했습니다 · 대본에 붙여 넣으세요';
    function done() { toast(msg); }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done).catch(function () { fallbackCopy(text, done); });
    } else {
      fallbackCopy(text, done);
    }
  }

  function fallbackCopy(text, done) {
    var ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.top = '-1000px';
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand('copy'); done(); } catch (e) { toast('복사가 막혔습니다 — 문장을 직접 선택하세요'); }
    document.body.removeChild(ta);
  }

  /* ---------- 6. 필드데이 ---------- */

  var fdState = { courseId: null, hours: [], source: 'sample' };

  function fdCourse() {
    var courses = (data.fieldday && data.fieldday.courses) || [];
    for (var i = 0; i < courses.length; i++) if (courses[i].id === fdState.courseId) return courses[i];
    return courses[0] || null;
  }

  function fillCourses() {
    var sel = $('#fd-course');
    if (!sel) return;
    var courses = (data.fieldday && data.fieldday.courses) || [];
    sel.innerHTML = courses.map(function (c) {
      return '<option value="' + esc(c.id) + '">' + esc(c.name) + ' · ' + esc(c.region) + '</option>';
    }).join('');
    fdState.courseId = (data.fieldday && data.fieldday.default_course) || (courses[0] && courses[0].id);
    if (fdState.courseId) sel.value = fdState.courseId;
    sel.addEventListener('change', function () {
      fdState.courseId = sel.value;
      fdState.hours = [];
      fdState.source = 'sample';
      renderFieldday();
    });

    var dateInput = $('#fd-date');
    if (dateInput) {
      var d = new Date();
      dateInput.value = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
    }
    var tee = $('#fd-teeoff');
    if (tee) tee.addEventListener('change', renderFieldday);
    if (dateInput) dateInput.addEventListener('change', function () {
      fdState.hours = [];
      fdState.source = 'sample';
      renderFieldday();
    });
  }

  function sampleWeather(courseId) {
    var w = data.fieldday && data.fieldday.weather;
    if (!w || w.course_id !== courseId) return null;
    return w;
  }

  function renderFieldday() {
    var course = fdCourse();
    if (!course) return;
    var w = sampleWeather(course.id);
    var selDate = $('#fd-date') && $('#fd-date').value;
    if (w && selDate && w.date !== selDate) w = null; // 샘플은 그 날짜에만
    var teeoff = ($('#fd-teeoff') && $('#fd-teeoff').value) || '12:00';
    var mins = minutesOf(teeoff) || 720;

    var hours = fdState.hours.length ? fdState.hours.slice() : (w ? w.hours.slice() : []);
    var nearest = null;
    var bestDiff = 1e9;
    hours.forEach(function (h) {
      var d = Math.abs((minutesOf(h.time) || 0) - mins);
      if (d < bestDiff) { bestDiff = d; nearest = h; }
    });

    var alertBox = fdState.alert || (w && w.alert) || null;
    var air = (fdState.air) || (w && w.air) || null;
    var sun = (fdState.sun) || (w && w.sun) || null;
    var nearby = fdState.nearby || (w && w.nearby) || [];

    var strip = $('#fd-strip');
    if (strip) {
      strip.innerHTML = [
        ['기온', nearest ? nearest.temp + '℃' : '—'],
        ['풍속', nearest ? nearest.wind.toFixed(1) + ' m/s' : '—'],
        ['강수확률', nearest ? nearest.precip + '%' : '—'],
        ['미세먼지', air ? air.grade : '—'],
        ['일출', sun ? sun.sunrise : '—'],
        ['일몰', sun ? sun.sunset : '—']
      ].map(function (row) {
        return '<div class="stat"><div class="label">' + row[0] + '</div><div class="value">' + esc(row[1]) + '</div></div>';
      }).join('');
    }

    var note = $('#fd-note-text');
    if (note) {
      if (fdState.fieldNote) note.textContent = fdState.fieldNote;
      else if (w) note.textContent = w.field_note;
      else note.textContent = '이 골프장의 샘플 예보는 없습니다. 아래 “내 인증키로 실시간 조회”를 누르면 기상청 단기예보로 채워집니다.';
    }
    var noteLabel = $('#fd-note .label');
    if (noteLabel) noteLabel.textContent = course.name + ' · ' + course.region + ' · 티오프 ' + teeoff;

    var body = $('#fd-hours');
    if (body) {
      body.innerHTML = hours.length ? hours.map(function (h) {
        var cls = Math.abs((minutesOf(h.time) || 0) - mins) === bestDiff ? ' class="strong"' : '';
        return '<tr>' + '<td' + cls + '>' + esc(h.time) + '</td>' +
          '<td class="num">' + esc(h.temp) + '</td>' +
          '<td class="num">' + Number(h.wind).toFixed(1) + '</td>' +
          '<td class="num">' + esc(h.precip) + '</td>' +
          '<td>' + esc(h.sky) + '</td>' + '</tr>';
      }).join('') : emptyRow(5, '예보 데이터가 없습니다.');
    }

    var issued = $('#fd-issued');
    if (issued) issued.textContent = fdState.issued || (w ? w.issued || '' : '샘플');

    var chip = $('#fd-mode-chip');
    if (chip) {
      chip.textContent = fdState.source === 'live' ? '기상청 실시간' : '샘플 예보';
      chip.className = 'chip ' + (fdState.source === 'live' ? 'is-accent' : 'is-quiet');
    }

    var airHost = $('#fd-air');
    if (airHost) {
      airHost.innerHTML = [
        ['미세먼지 PM10', air ? num(air.pm10) + ' ㎍/㎥' : '—'],
        ['초미세먼지 PM2.5', air ? num(air.pm25) + ' ㎍/㎥' : '—'],
        ['등급', air ? air.grade : '—'],
        ['기상특보', (alertBox && alertBox.type !== '없음') ? alertBox.type : '없음'],
        ['특보 내용', (alertBox && alertBox.type !== '없음') ? (alertBox.text || '—') : '해당 없음']
      ].map(function (row) {
        return '<div class="kv"><span class="k">' + row[0] + '</span><span class="v">' + esc(row[1]) + '</span></div>';
      }).join('');
    }
    var station = $('#fd-air-station');
    if (station) station.textContent = (air && air.station) || course.region;

    var sunHost = $('#fd-sun');
    if (sunHost) {
      var sunsetGap = sun ? minutesOf(sun.sunset) - mins : null;
      sunHost.innerHTML = [
        ['일출', sun ? sun.sunrise : '—'],
        ['일몰', sun ? sun.sunset : '—'],
        ['일몰까지', sunsetGap != null ? (sunsetGap > 0 ? Math.floor(sunsetGap / 60) + '시간 ' + (sunsetGap % 60) + '분' : '이미 지남') : '—']
      ].map(function (row) {
        return '<div class="kv"><span class="k">' + row[0] + '</span><span class="v">' + esc(row[1]) + '</span></div>';
      }).join('');
      if (alertBox && alertBox.type !== '없음') {
        sunHost.innerHTML += '<div class="kv"><span class="k">특보</span><span class="v">' + esc(alertBox.text) + '</span></div>';
      }
    }

    var near = $('#fd-nearby');
    if (near) {
      near.innerHTML = nearby.length ? nearby.map(function (n) {
        return '<div class="kv"><span class="k">' + esc(n.name) + ' <span class="chip is-quiet">' + esc(n.kind) + '</span></span><span class="v">' + esc(n.distance) + '</span></div>';
      }).join('') : '<div class="empty">주변 정보가 없습니다. 인증키로 조회하면 TourAPI 결과가 표시됩니다.</div>';
    }
  }

  /* --- 기상청 격자 변환 · 실시간 조회 --- */

  function toGrid(lat, lon) {
    var RE = 6371.00877, GRID = 5.0, SLAT1 = 30.0, SLAT2 = 60.0, OLON = 126.0, OLAT = 38.0, XO = 43, YO = 136;
    var DEGRAD = Math.PI / 180.0;
    var re = RE / GRID;
    var slat1 = SLAT1 * DEGRAD, slat2 = SLAT2 * DEGRAD, olon = OLON * DEGRAD, olat = OLAT * DEGRAD;
    var sn = Math.tan(Math.PI * 0.25 + slat2 * 0.5) / Math.tan(Math.PI * 0.25 + slat1 * 0.5);
    sn = Math.log(Math.cos(slat1) / Math.cos(slat2)) / Math.log(sn);
    var sf = Math.tan(Math.PI * 0.25 + slat1 * 0.5);
    sf = Math.pow(sf, sn) * Math.cos(slat1) / sn;
    var ro = Math.tan(Math.PI * 0.25 + olat * 0.5);
    ro = re * sf / Math.pow(ro, sn);
    var ra = Math.tan(Math.PI * 0.25 + lat * DEGRAD * 0.5);
    ra = re * sf / Math.pow(ra, sn);
    var theta = lon * DEGRAD - olon;
    if (theta > Math.PI) theta -= 2.0 * Math.PI;
    if (theta < -Math.PI) theta += 2.0 * Math.PI;
    theta *= sn;
    return {
      nx: Math.floor(ra * Math.sin(theta) + XO + 0.5),
      ny: Math.floor(ro - ra * Math.cos(theta) + YO + 0.5)
    };
  }

  function pad2(n) { return String(n).padStart(2, '0'); }
  function ymd(d) { return d.getFullYear() + pad2(d.getMonth() + 1) + pad2(d.getDate()); }

  function ultraBase(now) {
    var d = new Date(now);
    if (d.getMinutes() < 40) d.setHours(d.getHours() - 1);
    return { date: ymd(d), time: pad2(d.getHours()) + '00' };
  }
  function villageBase(now) {
    var times = [2, 5, 8, 11, 14, 17, 20, 23];
    var d = new Date(now);
    var h = d.getHours(), mi = d.getMinutes();
    var pick = 23, prevDay = false;
    for (var i = times.length - 1; i >= 0; i--) {
      if (h > times[i] || (h === times[i] && mi >= 10)) { pick = times[i]; break; }
      if (i === 0) { pick = 23; prevDay = true; }
    }
    if (prevDay) d.setDate(d.getDate() - 1);
    return { date: ymd(d), time: pad2(pick) + '00' };
  }

  function buildUrl(base, params) {
    var q = Object.keys(params).map(function (k) {
      return k + '=' + encodeURIComponent(params[k]);
    }).join('&');
    return base + '?' + q;
  }

  function apiGet(url) {
    return fetch(url, { cache: 'no-store' }).then(function (res) {
      if (!res.ok) throw new Error('HTTP ' + res.status);
      return res.text().then(function (text) {
        try {
          var parsed = JSON.parse(text);
          if (parsed && parsed.OpenAPI_ServiceResponse) {
            var h = parsed.OpenAPI_ServiceResponse.cmmMsgHeader || {};
            throw new Error((h.errMsg || 'API 오류') + ' ' + (h.returnAuthMsg || '') + ' (code ' + (h.returnReasonCode || '?') + ')');
          }
          return parsed;
        }
        catch (e) {
          var m = /<(?:returnAuthMsg|errMsg|cmmMsgHeader>\s*<errMsg)>([^<]+)</.exec(text);
          var msg = m ? m[1] : text.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 140);
          throw new Error('JSON 응답 아님 — ' + (msg || 'XML/텍스트 응답'));
        }
      });
    });
  }

  function itemsOf(json) {
    var body = json && json.response && json.response.body;
    if (!body) return [];
    var items = body.items;
    if (!items) return [];
    if (Array.isArray(items.item)) return items.item;
    if (items.item) return [items.item];
    if (Array.isArray(items)) return items;
    return [];
  }
  function headerOf(json) {
    return (json && json.response && json.response.header) || {};
  }

  function log(line) {
    var box = $('#fd-log');
    if (!box) return;
    if (box.textContent.indexOf('대기 중') === 0) box.textContent = '';
    var stamp = new Date().toTimeString().slice(0, 8);
    box.textContent += (box.textContent ? '\n' : '') + '[' + stamp + '] ' + line;
    box.scrollTop = box.scrollHeight;
  }

  function savedKey() {
    try { return localStorage.getItem(LS_KEY) || ''; } catch (e) { return ''; }
  }

  function refreshKeyState() {
    var k = savedKey();
    var el = $('#fd-key-state');
    if (!el) return;
    el.textContent = k
      ? '저장된 키 사용 중 · 끝 4자리 ' + k.slice(-4) + ' (이 브라우저에만 저장)'
      : '저장된 키 없음 — 키를 붙여 넣고 [키 저장]을 누르면 다음 방문에도 씁니다.';
  }

  function liveQuery() {
    var course = fdCourse();
    if (!course) return;
    var input = $('#fd-key');
    var key = (input && input.value.trim()) || savedKey();
    if (!key) { log('인증키가 없습니다. data.go.kr 일반 인증키(Encoding)를 붙여 넣으세요.'); return; }
    if (input && input.value.trim()) { try { localStorage.setItem(LS_KEY, input.value.trim()); } catch (e) {} refreshKeyState(); }

    var btn = $('#fd-test');
    if (btn) btn.disabled = true;
    var grid = toGrid(course.lat, course.lon);
    var now = new Date();
    var ub = ultraBase(now);
    var vb = villageBase(now);
    var date = ($('#fd-date') && $('#fd-date').value) || ymd(now);

    log('--- 실시간 조회 시작 · ' + course.name + ' (nx=' + grid.nx + ', ny=' + grid.ny + ') ---');

    var baseNcst = 'https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getUltraSrtNcst';
    var urlNcst = buildUrl(baseNcst, {
      serviceKey: key, numOfRows: 20, pageNo: 1, dataType: 'JSON',
      base_date: ub.date, base_time: ub.time, nx: grid.nx, ny: grid.ny
    });

    apiGet(urlNcst).then(function (json) {
      var h = headerOf(json);
      log('초단기실황 ' + h.resultCode + ' ' + (h.resultMsg || '').trim() + ' · base ' + ub.date + ' ' + ub.time);
      if (h.resultCode && h.resultCode !== '00') throw new Error((h.resultMsg || '').trim() || 'resultCode ' + h.resultCode);
      var items = itemsOf(json);
      var map = {};
      items.forEach(function (it) { map[it.category] = it.obsrValue; });
      var nowHour = {
        time: (Number(ub.time.slice(0, 2)) < 10 ? '0' + Number(ub.time.slice(0, 2)) : ub.time.slice(0, 2)) + ':00',
        temp: map.T1H != null ? Number(map.T1H) : null,
        wind: map.WSD != null ? Number(map.WSD) : null,
        precip: map.RN1 != null ? Number(map.RN1) : 0,
        sky: map.PTY && map.PTY !== '0' ? '강수' : '실황'
      };
      if (nowHour.temp != null) {
        var hours = fdState.hours.slice();
        var exists = hours.some(function (x) { return x.time === nowHour.time; });
        if (!exists) hours.push(nowHour);
        hours.sort(function (a, b) { return (minutesOf(a.time) || 0) - (minutesOf(b.time) || 0); });
        fdState.hours = hours;
        fdState.source = 'live';
        fdState.issued = '기상청 초단기실황 · ' + ub.date.slice(4, 6) + '.' + ub.date.slice(6) + ' ' + ub.time.slice(0, 2) + ':' + ub.time.slice(2);
        renderFieldday();
        log('현재 기온 ' + (map.T1H != null ? map.T1H : '?') + '℃ · 풍속 ' + (map.WSD != null ? map.WSD : '?') + 'm/s · 강수 ' + (map.RN1 != null ? map.RN1 : '?') + 'mm');
      }
      return apiGet(buildUrl('https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getVilageFcst', {
        serviceKey: key, numOfRows: 400, pageNo: 1, dataType: 'JSON',
        base_date: vb.date, base_time: vb.time, nx: grid.nx, ny: grid.ny
      }));
    }).then(function (json) {
      var h = headerOf(json);
      log('단기예보 ' + h.resultCode + ' ' + (h.resultMsg || '').trim() + ' · base ' + vb.date + ' ' + vb.time);
      if (h.resultCode && h.resultCode !== '00') throw new Error((h.resultMsg || '').trim() || 'resultCode ' + h.resultCode);
      var map = {};
      itemsOf(json).forEach(function (it) {
        var k = it.fcst_date + ' ' + it.fcst_time;
        map[k] = map[k] || {};
        map[k][it.category] = it.fcst_value;
      });
      var targetDate = date.replace(/-/g, '');
      var hours = [];
      Object.keys(map).sort().forEach(function (k) {
        if (k.slice(0, 8) !== targetDate) return;
        var r = map[k];
        var hh = k.slice(9, 11);
        var mm = k.slice(11, 13);
        if (mm !== '00') return;
        if (r.TMP == null) return;
        var sky = '맑음';
        if (r.SKY === '3') sky = '구름많음';
        else if (r.SKY === '4') sky = '흐림';
        if (r.PTY && r.PTY !== '0') sky = Number(r.PTY) === 3 ? '눈' : '비';
        hours.push({
          time: hh + ':00',
          temp: Number(r.TMP),
          wind: r.WSD != null ? Number(r.WSD) : 0,
          precip: r.POP != null ? Number(r.POP) : 0,
          sky: sky
        });
      });
      if (hours.length) {
        fdState.hours = hours;
        fdState.issued = '기상청 단기예보 · ' + vb.date.slice(4, 6) + '.' + vb.date.slice(6) + ' ' + vb.time.slice(0, 2) + ':' + vb.time.slice(2) + ' 발표';
        log('시간대별 예보 ' + hours.length + '건 반영');
      } else {
        log('선택한 날짜(' + date + ')의 단기예보 항목이 없습니다. 단기예보는 오늘~3일 뒤까지만 제공됩니다.');
      }
      fdState.source = 'live';
      renderFieldday();
      return pollAir(key, course);
    }).then(function (air) {
      if (air) {
        fdState.air = air;
        renderFieldday();
        log('에어코리아 · ' + air.station + ' PM10 ' + air.pm10 + ' PM2.5 ' + air.pm25 + ' (' + air.grade + ')');
      }
      return pollAlerts(key, course);
    }).then(function (alert) {
      if (alert) {
        fdState.alert = alert;
        renderFieldday();
        log('기상특보 · ' + alert.type + ' ' + (alert.text || ''));
      }
      return apiGet(buildUrl('https://apis.data.go.kr/B090041/openapi/service/RiseSetInfoService/getAreaRiseSetInfo', {
        serviceKey: key, locdate: ymd(now), location: (course.region.split(' ')[0] || '서울')
      }));
    }).then(function (json) {
      var header = json && json.response && json.response.header;
      var items = itemsOf(json);
      if (header && header.resultCode !== '00') {
        log('일출·일몰 ' + header.resultCode + ' ' + (header.resultMsg || '').trim() + ' — 이 API는 지역명 형식이 맞아야 응답합니다.');
        return;
      }
      var it = items[0];
      if (it) {
        var sunrise = String(it.sunrise || '').padStart(4, '0');
        var sunset = String(it.sunset || '').padStart(4, '0');
        fdState.sun = { sunrise: sunrise.slice(0, 2) + ':' + sunrise.slice(2), sunset: sunset.slice(0, 2) + ':' + sunset.slice(2) };
        renderFieldday();
        log('일출 ' + fdState.sun.sunrise + ' · 일몰 ' + fdState.sun.sunset);
      }
      return pollTour(key, course);
    }).then(function (nearby) {
      if (nearby && nearby.length) {
        fdState.nearby = nearby;
        if (data.fieldday && data.fieldday.weather) data.fieldday.weather.nearby = nearby;
        renderFieldday();
        log('TourAPI 주변 ' + nearby.length + '곳 반영');
      }
      log('--- 조회 완료 ---');
    }).catch(function (err) {
      log('오류: ' + (err && err.message ? err.message : String(err)));
      log('확인: 인증키가 Encoding 키인지, 해당 서비스 활용신청이 승인됐는지(data.go.kr 마이페이지) 확인하세요.');
    }).then(function () {
      if (btn) btn.disabled = false;
    });
  }

  function pollAlerts(key, course) {
    var stn = { '서울': '108', '부산': '159', '대구': '143', '인천': '108', '광주': '156',
      '대전': '133', '울산': '159', '세종': '133', '경기': '108', '강원': '105',
      '충북': '131', '충남': '133', '전북': '146', '전남': '156', '경북': '143',
      '경남': '159', '제주': '159' }[(course.region || '').split(' ')[0]] || '108';
    var url = buildUrl('https://apis.data.go.kr/1360000/WthrWrnInfoService/getWthrWrnList', {
      serviceKey: key, numOfRows: 10, pageNo: 1, dataType: 'JSON', stnId: stn
    });
    return apiGet(url).then(function (json) {
      var items = itemsOf(json);
      if (!items.length) return { type: '없음', text: '발효 중인 기상특보가 없습니다.' };
      var latest = items[0];
      return {
        type: (latest.title || latest.t1 || '특보').toString().trim(),
        text: (latest.content || latest.t2 || '').toString().replace(/\s+/g, ' ').slice(0, 120)
      };
    }).catch(function (err) { log('기상특보 건너뜀: ' + err.message); return null; });
  }

  function pollAir(key, course) {
    var sido = course.region.split(' ')[0] || '서울';
    var url = buildUrl('https://apis.data.go.kr/B552584/ArpltnInforInqireSvc/getCtprvnRltmMesureDnsty', {
      serviceKey: key, returnType: 'json', numOfRows: 100, pageNo: 1, sidoName: sido, ver: '1.3'
    });
    return apiGet(url).then(function (json) {
      var items = itemsOf(json);
      if (!items.length) return null;
      var pick = items.filter(function (x) { return x.pm10Value && x.pm10Value !== '-'; })[0] || items[0];
      return {
        pm10: pick.pm10Value, pm25: pick.pm25Value,
        grade: pick.pm10Grade === '1' ? '좋음' : pick.pm10Grade === '2' ? '보통' : pick.pm10Grade === '3' ? '나쁨' : pick.pm10Grade === '4' ? '매우나쁨' : '—',
        station: pick.stationName || sido
      };
    }).catch(function (err) { log('에어코리아 건너뜀: ' + err.message); return null; });
  }

  function pollTour(key, course) {
    var url = buildUrl('https://apis.data.go.kr/B551011/KorService2/locationBasedList2', {
      serviceKey: key, numOfRows: 5, pageNo: 1, MobileOS: 'ETC', MobileApp: 'LifeRadar',
      _type: 'json', mapX: course.lon, mapY: course.lat, radius: 5000,
      arrange: 'E', contentTypeId: 39
    });
    return apiGet(url).then(function (json) {
      var items = itemsOf(json);
      return items.slice(0, 3).map(function (it) {
        var dist = it.dist ? (Number(it.dist) / 1000).toFixed(1) + 'km' : '—';
        return { name: it.title, kind: '식당', distance: dist };
      });
    }).catch(function (err) { log('TourAPI 건너뜀: ' + err.message); return null; });
  }

  function bindFieldday() {
    var save = $('#fd-save');
    if (save) save.addEventListener('click', function () {
      var v = ($('#fd-key') && $('#fd-key').value.trim()) || '';
      if (!v) { toast('키를 먼저 붙여 넣으세요'); return; }
      try { localStorage.setItem(LS_KEY, v); toast('키를 이 브라우저에 저장했습니다'); } catch (e) { toast('저장 실패 — 브라우저 저장소가 막혀 있습니다'); }
      refreshKeyState();
      log('키 저장됨 · 끝 4자리 ' + v.slice(-4));
    });
    var clear = $('#fd-clear');
    if (clear) clear.addEventListener('click', function () {
      try { localStorage.removeItem(LS_KEY); } catch (e) {}
      var inp = $('#fd-key');
      if (inp) inp.value = '';
      refreshKeyState();
      toast('저장된 키를 지웠습니다');
    });
    var test = $('#fd-test');
    if (test) test.addEventListener('click', liveQuery);
    refreshKeyState();
  }

  /* ---------- 7. 상태 ---------- */

  function renderNews() {
    var m = data.market || {};
    var fd = data.fieldday || {};
    var n = data.news || {};

    var strip = $('#news-global-strip');
    if (strip) {
      var cards = [];
      (m.global_indices || []).forEach(function (g) {
        var cls = g.change_pct > 0 ? 'is-up' : g.change_pct < 0 ? 'is-down' : '';
        cards.push('<div class="stat"><div class="stat-k">' + esc(g.name) + '</div><div class="stat-v ' + cls + '">' + num(g.value, 2) + '</div><div class="stat-s">' + signed(g.change_pct, 2) + '%</div></div>');
      });
      (m.fuel || []).slice(0, 1).forEach(function (f) {
        cards.push('<div class="stat"><div class="stat-k">전국 ' + esc(f.name) + '</div><div class="stat-v">' + num(f.value, 1) + '원</div><div class="stat-s">국내 평균 · 수집 ' + (stampShort(m.fetched_at) || '—') + '</div></div>');
      });
      if (fd.weather && fd.weather.current) {
        var w = fd.weather.current;
        cards.push('<div class="stat"><div class="stat-k">날씨 · ' + esc(fd.weather.area || '수도권') + '</div><div class="stat-v">' + esc(w.temp || w.t1h || '—') + '℃</div><div class="stat-s">' + esc(w.sky || w.condition || '실황') + '</div></div>');
      }
      var meta = data.meta || {};
      cards.push('<div class="stat"><div class="stat-k">수집 기준</div><div class="stat-v">' + (stampShort(meta.generated_at) || '—') + '</div><div class="stat-s">' + (meta.mode === 'live' ? '실데이터 · 06:20·12:20 KST' : '샘플 데이터') + '</div></div>');
      strip.innerHTML = cards.join('');
    }

    var cg = $('#news-crypto-grid');
    if (cg) {
      var cryptos = live.crypto || m.crypto || [];
      var cu = $('#news-crypto-updated');
      if (cu) {
        cu.textContent = live.crypto
          ? '실시간 · ' + clockText(live.cryptoAt) + ' 조회 · 업비트'
          : '업비트 원화(KRW) 기준 · 수집 ' + stampShort(m.fetched_at);
      }
      cg.innerHTML = cryptos.map(function (c) {
        var cls = c.change_pct > 0 ? 'is-up' : c.change_pct < 0 ? 'is-down' : '';
        return '<div class="card kpi"><span class="kpi-top"><span class="kpi-label">' + esc(c.name) + '</span><span class="chip">' + esc(c.symbol) + '</span></span>' +
          '<span class="kpi-value ' + cls + '">' + num(c.price, 0) + '원</span>' +
          '<span class="kpi-detail">' + signed(c.change_pct, 2) + '% (24h)</span></div>';
      }).join('') || '<div class="note"><span>암호화폐 데이터를 불러오는 중입니다.</span></div>';
    }

    var nl = $('#news-list');
    var nu = $('#news-updated');
    if (nu && n.fetched_at) nu.textContent = '기준 ' + stampShort(n.fetched_at);
    if (nl) {
      var items = n.items || [];
      nl.innerHTML = items.map(function (it) {
        return '<div class="kv"><span class="k" style="flex:0 0 auto;min-width:72px">' + esc(it.source || '뉴스') + '</span>' +
          '<span class="v" style="text-align:left;flex:1"><a href="' + esc(it.link) + '" target="_blank" rel="noopener" style="color:inherit;text-decoration:underline;text-underline-offset:3px">' + esc(it.title) + '</a></span></div>';
      }).join('') || '<div class="kv"><span class="k">뉴스</span><span class="v">수집된 기사가 없습니다.</span></div>';
    }
  }

  /* ---------- 주식·가상매매 ---------- */

  function pctChip(pct) {
    var n = Number(pct) || 0;
    return '<span class="chip ' + (n >= 0 ? 'is-accent' : 'is-quiet') + '">' +
      (n > 0 ? '▲ ' : n < 0 ? '▼ ' : '– ') + Math.abs(n).toFixed(2) + '%</span>';
  }

  function renderStocks() {
    var s = data.stocks || {};
    var indices = s.indices || [];
    var v = s.virtual || {};
    var totals = v.totals || {};
    var realized = v.realized || {};
    var account = s.account || {};
    var slots = Number(v.slots || 7);
    var used = Number(v.used || 0);

    var title = $('#stocks-virtual-title');
    if (title) title.textContent = (v.label || '가상매매(모의) 계좌') + ' — ' + used + '/' + slots + '칸';
    var issued = $('#stocks-issued');
    if (issued) {
      var bits = [];
      var firstQuote = (s.watchlist || [])[0] || (s.quotes || [])[0] || null;
      if (firstQuote && typeof firstQuote.status === 'string') bits.push(quoteStateLabel(firstQuote));
      if (s.as_of) bits.push('시세 기준 ' + dateFull(s.as_of));
      if (s.generated_at || s.fetched_at) bits.push('조회 ' + stampShort(s.generated_at || s.fetched_at));
      if ((s.missing || []).length) bits.push('미수신 ' + s.missing.join(', '));
      issued.textContent = bits.join(' · ') || '—';
    }

    var strip = $('#stocks-strip');
    if (strip) {
      var cells = indices.map(function (idx) {
        var pct = Number(idx.change_pct);
        var info = marketStateInfo(idx);
        return [idx.name + (info.valid ? ' · ' + info.chip : ' · 갱신 지연'), num(idx.value, 2),
          (pct > 0 ? '▲ ' : pct < 0 ? '▼ ' : '– ') + Math.abs(pct).toFixed(2) + '%' + (info.valid ? '' : ' (참고용)')];
      });
      while (cells.length < 2) cells.push(['지수', '—', '']);
      cells.push(['가상매매 평가', totals.cost ? wonBig(totals.value) : '기록 없음',
        totals.cost ? signed(totals.pnl) + '원 · ' + signed(totals.pnl_pct, 2) + '%' : '종목 미등록']);
      cells.push(['실현손익', realized.count ? signed(realized.total) + '원' : '기록 없음',
        realized.count ? realized.count + '건 · 승률 ' + num(realized.win_rate, 1) + '%' : '매도 기록 없음']);
      strip.innerHTML = cells.slice(0, 4).map(function (row) {
        return '<div class="stat"><div class="label">' + esc(row[0]) + '</div><div class="value">' + esc(row[1]) +
          '</div><div class="stat-sub">' + esc(row[2]) + '</div></div>';
      }).join('');
    }

    var posBody = $('#stocks-positions-body');
    if (posBody) {
      var rows = v.positions || [];
      posBody.innerHTML = rows.length ? rows.map(function (p) {
        return '<tr>' +
          '<td class="strong">' + esc(p.name) + '<span class="sub">' + esc(p.code) + ' · ' + esc(p.market || '') + '</span></td>' +
          '<td class="num">' + num(p.qty) + '</td>' +
          '<td class="num">' + num(p.avg_price) + '</td>' +
          '<td class="num strong">' + num(p.price) + '</td>' +
          '<td class="num">' + num(p.value) + '</td>' +
          '<td class="num ' + (p.pnl > 0 ? 'is-up' : p.pnl < 0 ? 'is-down' : '') + '">' + signed(p.pnl) + '</td>' +
          '<td class="num">' + pctChip(p.pnl_pct) + '</td>' +
          '</tr>';
      }).join('') : emptyRow(7, '가상매매 보유 종목이 아직 등록되지 않았습니다 (0/' + slots + '칸). config/portfolio.json 의 virtual.positions 에 종목코드·수량·평단가를 적으면 다음 수집에서 채워집니다.');
    }

    var posNote = $('#stocks-positions-note');
    if (posNote) {
      var unknown = v.unknown || [];
      var tail = unknown.length ? ' 현재가를 못 받은 종목: ' + unknown.map(function (u) { return (u.name || u.code); }).join(', ') + '.' : '';
      if (rows.length) {
        posNote.innerHTML = '<span><strong>합계.</strong> 매입 ' + num(totals.cost) + '원 · 평가 ' + num(totals.value) +
          '원 · 평가손익 ' + signed(totals.pnl) + '원 (' + signed(totals.pnl_pct, 2) + '%). 모의 기록을 현재가로 평가한 값이며 실제 체결이 아닙니다.' + esc(tail) + '</span>';
      } else {
        posNote.innerHTML = '<span><strong>가상매매 기록은 모의 입력입니다.</strong> <code>config/portfolio.json</code>의 <code>virtual.positions</code>에 종목코드·수량·평단가·매수일을 적으면 다음 수집부터 평가금액·수익률이 자동 계산됩니다(최대 ' + slots + '칸).' + esc(tail) + '</span>';
      }
    }

    var realizedHint = $('#stocks-realized-hint');
    if (realizedHint) {
      realizedHint.textContent = realized.count
        ? '합계 ' + signed(realized.total) + '원 · ' + realized.count + '건 (이익 ' + realized.wins + ' / 손실 ' + realized.losses + ')'
        : '매도 기록 합계';
    }
    var realBody = $('#stocks-realized-body');
    if (realBody) {
      var trades = realized.trades || [];
      realBody.innerHTML = trades.length ? trades.map(function (t) {
        var fee = Number(t.fee || 0) + Number(t.tax || 0);
        return '<tr>' +
          '<td>' + esc(t.sold_at ? dateFull(t.sold_at) : '—') + '</td>' +
          '<td class="strong">' + esc(t.name) + '<span class="sub">' + esc(t.code) + '</span></td>' +
          '<td class="num">' + num(t.qty) + '</td>' +
          '<td class="num">' + num(t.buy_price) + '</td>' +
          '<td class="num">' + num(t.sell_price) + '</td>' +
          '<td class="num">' + (fee ? num(fee) : '—') + '</td>' +
          '<td class="num ' + (t.pnl > 0 ? 'is-up' : t.pnl < 0 ? 'is-down' : '') + '">' + signed(t.pnl) + '</td>' +
          '<td class="num">' + pctChip(t.pnl_pct) + '</td>' +
          '</tr>';
      }).join('') : emptyRow(8, '실현손익(매도) 기록이 없습니다. config/portfolio.json 의 virtual.trades 에 매도 건을 적으면 합계·승률이 자동 계산됩니다.');
    }

    var accHint = $('#stocks-account-hint');
    if (accHint) accHint.textContent = account.state === 'linked' || account.state === 'ok' ? '연결됨' : account.state === 'missing' ? '미연동' : '확인 필요';
    var accHost = $('#stocks-account');
    if (accHost) {
      var stateText = account.state === 'linked' || account.state === 'ok' ? '연결됨'
        : account.state === 'missing' ? '미연동 (키 미등록)'
        : account.state === 'partial' ? '부분 연결' : '오류';
      var sum = account.summary || {};
      var rows2 = [
        ['증권사', (account.broker || '키움') + ' · ' + (account.source || '키움 REST API')],
        ['연결 상태', stateText],
        ['계좌', account.masked_account || '****-**-**'],
        ['보유 종목', account.holdings_count != null ? num(account.holdings_count) + '종목' : '—'],
        ['수익률', sum.pnl_pct != null ? signed(sum.pnl_pct, 2) + '%' : (account.pnl_pct != null ? signed(account.pnl_pct, 2) + '%' : '—')],
        ['금액 표시', account.publish_amounts ? '표시' : '비표시 (공개 페이지)'],
        ['주문 기능', account.order_capable ? '연결됨' : '없음 (읽기 전용 · 주문 API 미호출)'],
        ['확인 시각', account.checked_at ? stampShort(account.checked_at) : '—'],
        ['안내', account.note || '—']
      ];
      accHost.innerHTML = rows2.map(function (row) {
        return '<div class="kv"><span class="k">' + esc(row[0]) + '</span><span class="v" style="font-weight:500;text-align:right;white-space:normal;max-width:70%">' + esc(row[1]) + '</span></div>';
      }).join('');
    }

    var quick = $('#quick-stocks');
    if (quick) {
      var kospi = indices.filter(function (i) { return i.id === 'KOSPI'; })[0] || indices[0];
      quick.textContent = kospi ? num(kospi.value, 2) : '—';
      var qd = $('#quick-stocks-detail');
      if (qd) {
        var kp = kospi ? Number(kospi.change_pct) : 0;
        qd.textContent = kospi ? ('코스피 ' + (kp > 0 ? '▲ ' : kp < 0 ? '▼ ' : '– ') + Math.abs(kp).toFixed(2) + '%' +
          (totals.cost ? ' · 평가 ' + signed(totals.pnl_pct, 2) + '%' : ' · 가상매매 미등록')) : '코스피·관심종목·평가손익';
      }
    }

    var watchHint = $('#stocks-watch-hint');
    if (watchHint) {
      var w0 = (s.watchlist || [])[0] || null;
      var relation = w0 ? (equityGate(w0) && (w0.status === 'CLOSE' || w0.status === 'PRE_OPEN' || w0.status === 'HOLIDAY') ? '종가' : quoteStateLabel(w0)) : '시세';
      watchHint.textContent = (w0 ? relation : '시세') + ' · 최근 20거래일';
    }
    var watchBody = $('#stocks-watch-body');
    if (watchBody) {
      var watch = s.watchlist || [];
      watchBody.innerHTML = watch.length ? watch.map(function (q) {
        var pct = Number(q.change_pct);
        var qOk = equityGate(q);
        var qHist = finalHistory(q);
        return '<tr>' +
          '<td class="strong">' + esc(q.name) + '<span class="sub">' + esc(q.code) + '</span></td>' +
          '<td class="source">' + esc(q.market || '') + '</td>' +
          '<td class="num strong">' + num(q.price) + (qOk ? '' : '<span class="sub">지연</span>') + '</td>' +
          '<td class="num">' + signed(q.change) + '</td>' +
          '<td class="num">' + pctChip(pct) + '</td>' +
          '<td class="num">' + (q.volume ? num(q.volume) : '—') + '</td>' +
          '<td class="spark-cell">' + sparkline(seriesOf(qHist, 'close'), { height: 24, label: q.name + ' 추이' }) + '</td>' +
          '</tr>';
      }).join('') : emptyRow(7, '관심종목 시세를 받지 못했습니다.');
    }
  }

  function renderGaps() {
    var host = $('#gaps-body');
    if (!host) return;
    var meta = data.meta || {};
    var gaps = [];

    (meta.keys || []).forEach(function (k) {
      if (k.state === 'ok' || k.state === 'present') return;
      gaps.push([k.id, k.optional ? '선택 키 미등록' : '필수 키 미등록',
        k.optional ? '없어도 동작 (대체·생략)' : '해당 데이터 샘플 유지', k.covers]);
    });

    (meta.datasets || []).forEach(function (d) {
      if (d.run_state === 'error') {
        gaps.push([d.label + ' (' + d.file + ')', '이번 수집 실패', d.error || '오류 — 이전 값 유지', '수집 서버 로그 확인 필요']);
      } else if (d.run_state === 'skipped') {
        gaps.push([d.label + ' (' + d.file + ')', '이번 수집 건너뜀', '이전 값 유지', '키·원천 응답 확인 필요']);
      } else if (!d.last_ok_at) {
        gaps.push([d.label + ' (' + d.file + ')', '성공 기록 없음', '마지막 성공 시각 미기록', '다음 수집에서 확인']);
      }
    });

    var stock = data.stocks || {};
    var virt = stock.virtual || {};
    if (stock.mode !== 'live') {
      gaps.push(['주식·가상매매 (data/stocks.json)', '데이터 미수집', '파일 없음/샘플', '네이버 금융 시세로 자동 채움']);
    }
    if ((virt.used || 0) === 0) {
      gaps.push(['가상매매 보유 종목', '기록 미입력', '0/' + (virt.slots || 7) + '칸', 'config/portfolio.json 의 virtual.positions']);
    }
    if (!((virt.realized || {}).count)) {
      gaps.push(['실현손익 매도 기록', '기록 미입력', '0건', 'config/portfolio.json 의 virtual.trades']);
    }
    var acc = stock.account || {};
    if (acc.state === 'missing' || !acc.state) {
      gaps.push(['키움 실계좌', '키 미등록 — 미연동', acc.masked_account || '—', 'KIWOOM_APP_KEY·KIWOOM_SECRET_KEY 등록']);
    } else if (acc.state !== 'linked' && acc.state !== 'ok') {
      gaps.push(['키움 실계좌', acc.state === 'delayed' ? '조회 지연 — 마지막 성공 점검 기록' : '연결 오류',
        acc.masked_account || '—', acc.note || acc.error || '키움 브리지 재조회 필요']);
    }

    if (runtime.failed.length) gaps.push(['데이터 파일 로드', '브라우저 로드 실패', runtime.failed.join(', '), '캐시·경로 확인']);

    host.innerHTML = gaps.length ? gaps.map(function (g) {
      return '<tr><td class="strong">' + esc(g[0]) + '</td><td><span class="state">' + esc(g[1]) + '</span></td>' +
        '<td class="source" style="white-space:normal">' + esc(g[2]) + '</td><td class="source" style="white-space:normal">' + esc(g[3]) + '</td></tr>';
    }).join('') : emptyRow(4, '자동 점검에서 비어 있는 항목을 찾지 못했습니다.');
  }

  function renderStatus() {
    var meta = data.meta || {};

    /* ---- 주식 연동: 지수 시세 상태 · 종목 시세 · 키움 실계좌 브리지 ---- */
    var market = data.market || {};
    var stocks = data.stocks || {};
    var account2 = stocks.account || {};
    var sidx = market.indices || [];
    var sb = $('#status-stock-body');
    if (sb) {
      var rows = [];
      sidx.forEach(function (idx) {
        var info = marketStateInfo(idx);
        rows.push([idx.name, info.valid ? info.chip + ' · 사용 가능' : '갱신 지연 · 사용 제외',
          idx.date ? dateFull(idx.date) : '—', stampMin(idx.quote_at), stampMin(idx.observed_at),
          info.valid ? ('유효 ~' + stampMin(idx.valid_until)) : (idx.stale_note || '상태 확인 불가')]);
      });
      var sess = market.krx_session || {};
      if (sess && sess.phase) {
        rows.push(['국내 증시 세션', sess.verified ? sess.phase : '미확인',
          sess.expected_date ? dateFull(sess.expected_date) : '—',
          '개장 ' + (sess.open_at ? stampMin(sess.open_at).slice(-5) : '—'),
          '마감 ' + (sess.close_at ? stampMin(sess.close_at).slice(-5) : '—'),
          sess.verified ? ('다음 개장 ' + stampMin(sess.next_open_at) + ' · ' + (sess.source || '')) : (sess.note || 'KRX 휴장일 달력 확인 불가')]);
      }
      var wl = stocks.watchlist || [];
      var wbad = wl.filter(function (q) { return equityGate(q); }).length;
      if (stocks.mode === 'live' && wl.length) {
        var wfirst = wl[0];
        rows.push(['종목 시세 (관심종목 ' + wl.length + '종목)',
          wbad === wl.length ? (quoteStateLabel(wfirst) + ' · 사용 가능') : ('유효 ' + wbad + '/' + wl.length + ' — 나머지 지연'),
          wfirst.date ? dateFull(wfirst.date) : '—', stampMin(wfirst.quote_at), stampMin(wfirst.observed_at),
          (stocks.missing && stocks.missing.length) ? ('미수신 ' + stocks.missing.join(', '))
            : ('가상매매 ' + ((stocks.virtual || {}).used || 0) + '/' + ((stocks.virtual || {}).slots || 7) + '칸 · 실현손익 ' + (((stocks.virtual || {}).realized || {}).count || 0) + '건')]);
      } else {
        rows.push(['종목 시세', '미수집', '—', '—', '—', 'data/stocks.json 없음/샘플']);
      }
      if (account2.state) {
        var accLabel = (account2.state === 'linked' || account2.state === 'ok') ? '연결됨'
          : account2.state === 'delayed' ? '조회 지연 — 마지막 성공 점검 기록'
          : account2.state === 'missing' ? '미연동 (키 미등록)' : '오류';
        rows.push(['키움 실계좌 브리지', accLabel, '—', '—', stampMin(account2.checked_at),
          (account2.masked_account || '****-**-**') + ' · 보유 ' + (account2.holdings_count != null ? num(account2.holdings_count) + '종목' : '—') +
          ' · 주문 ' + (account2.order_capable ? '기능 있음' : '차단(읽기 전용)') +
          (account2.note ? ' · ' + account2.note : '') + (account2.error ? ' · ' + account2.error : '')]);
      }
      sb.innerHTML = rows.length ? rows.map(function (r) {
        return '<tr><td class="strong">' + esc(r[0]) + '</td><td><span class="state">' + esc(r[1]) + '</span></td>' +
          '<td>' + esc(r[2]) + '</td><td>' + esc(r[3]) + '</td><td>' + esc(r[4]) + '</td>' +
          '<td class="source" style="white-space:normal">' + esc(r[5]) + '</td></tr>';
      }).join('') : emptyRow(6, '주식 연동 정보가 없습니다.');
    }
    var sstrip = $('#status-stock-strip');
    if (sstrip) {
      var k0 = sidx[0] || null;
      var kinfo = k0 ? marketStateInfo(k0) : { valid: false, chip: '—', asof: '—' };
      var acctText = (account2.state === 'linked' || account2.state === 'ok') ? '연결됨'
        : account2.state === 'delayed' ? '조회 지연' : account2.state === 'missing' ? '미연동' : '확인 필요';
      sstrip.innerHTML = [
        [k0 ? k0.name + ' 상태' : '지수 상태', k0 ? kinfo.chip : '—', k0 ? kinfo.asof : '—'],
        ['지수 시세 시각', k0 ? stampMin(k0.quote_at) : '—', (k0 && k0.date) ? dateFull(k0.date) + ' 거래일' : '—'],
        ['주식 시세 수집', stocks.mode === 'live' ? num(wl.length) + '종목' : '미수집', stocks.as_of ? '기준 ' + dateFull(stocks.as_of) : '—'],
        ['키움 브리지', acctText, account2.checked_at ? '점검 ' + stampShort(account2.checked_at) : '—']
      ].map(function (r) {
        return '<div class="stat"><div class="label">' + esc(r[0]) + '</div><div class="value">' + esc(r[1]) + '</div><div class="stat-sub">' + esc(r[2]) + '</div></div>';
      }).join('');
    }

    var keysBody = $('#keys-body');
    if (keysBody) {
      var keys = meta.keys || [];
      keysBody.innerHTML = keys.length ? keys.map(function (k) {
        var live = k.state === 'ok' || k.state === 'present';
        var label = live ? '등록됨'
          : k.state === 'delayed' ? '지연 · 마지막 성공 점검'
          : k.state === 'error' ? '오류'
          : (k.optional ? '선택 · 미등록' : '미등록 · 샘플');
        var covers = k.covers + (k.note ? ' · ' + k.note : '');
        return '<tr>' +
          '<td class="strong">' + esc(k.id) + '</td>' +
          '<td>' + esc(k.name) + '</td>' +
          '<td><span class="state ' + (live ? 'is-live' : '') + '">' + label + '</span></td>' +
          '<td class="source" style="white-space:normal">' + esc(covers) + '</td>' +
          '</tr>';
      }).join('') : emptyRow(4, '키 정보를 불러오지 못했습니다.');
    }

    var dsBody = $('#datasets-body');
    if (dsBody) {
      var ds = meta.datasets || [];
      dsBody.innerHTML = ds.length ? ds.map(function (d) {
        var live = d.state === 'live';
        var runText = d.run_state === 'ok' ? '이번 수집 성공' : d.run_state === 'error' ? '이번 수집 실패'
          : d.run_state === 'skipped' ? '이번 수집 건너뜀' : '';
        return '<tr>' +
          '<td>' + esc(d.file) + '</td>' +
          '<td>' + esc(d.label) + '</td>' +
          '<td class="source">' + esc(d.source) + '</td>' +
          '<td><span class="state ' + (live ? 'is-live' : '') + '">' + (live ? '실데이터' : d.state === 'error' ? '수집 오류 · 이전 값' : '샘플') + '</span>' +
            (runText ? '<span class="sub">' + runText + '</span>' : '') + '</td>' +
          '<td class="num">' + esc(d.as_of ? dateFull(d.as_of) : '—') +
            (d.last_ok_at ? '<span class="sub">최근 성공 ' + esc(stampShort(d.last_ok_at)) + '</span>' : '') + '</td>' +
          '<td class="num">' + num(d.items) + '</td>' +
          '</tr>';
      }).join('') : emptyRow(6, '데이터 목록을 불러오지 못했습니다.');
    }

    var diag = $('#diag');
    if (diag) {
      var stamp = runtime.renderedAt || new Date();
      var run = meta.last_run || {};
      diag.innerHTML = [
        ['데이터 파일', runtime.loaded + ' / ' + DATA_FILES.length + '개 로드'],
        ['로드 실패', runtime.failed.length ? runtime.failed.join(', ') : '없음'],
        ['런타임 오류', runtime.errors.length + '건' + (runtime.errors.length ? ' — ' + runtime.errors[0] : '')],
        ['이번 수집', run.at
          ? (run.state === 'manual' ? '수동 반영 · ' : '') + stampShort(run.at) + ' · 성공 ' + (run.ok || 0) +
            ' · 건너뜀 ' + (run.skipped || 0) + ' · 실패 ' + (run.failed || 0)
          : '기록 없음(구버전 수집기)'],
        ['다음 자동 갱신', ((meta.schedule && meta.schedule.times) || ['06:20', '12:20']).join(' · ') + ' KST'],
        ['오늘의 숫자', (function () {
          var items = (data.numbers && data.numbers.items) || [];
          var excluded = items.filter(function (it) { return numberStatus(it).stale; }).length;
          return '사용 가능 ' + (items.length - excluded) + '개 · 제외 ' + excluded + '개';
        })()],
        ['모드', meta.mode === 'live' ? '실데이터' : '샘플(키 연동 전)'],
        ['수집기', (meta.collector_version || '1.0.0') + ' · scripts/collect.py'],
        ['렌더 시각', stamp.getFullYear() + '.' + pad2(stamp.getMonth() + 1) + '.' + pad2(stamp.getDate()) + ' ' + pad2(stamp.getHours()) + ':' + pad2(stamp.getMinutes()) + ':' + pad2(stamp.getSeconds())]
      ].map(function (row) {
        return '<div class="kv"><span class="k">' + row[0] + '</span><span class="v" style="font-weight:500;text-align:right;white-space:normal;max-width:70%">' + esc(row[1]) + '</span></div>';
      }).join('');
    }
  }

  /* ---------- 탭 ---------- */

  var views = ['overview', 'market', 'stocks', 'rates', 'estate', 'trade', 'numbers', 'fieldday', 'news', 'status'];

  function showView(name) {
    if (views.indexOf(name) < 0) name = 'overview';
    views.forEach(function (v) {
      var sec = $('#view-' + v);
      if (sec) sec.classList.toggle('is-active', v === name);
    });
    document.querySelectorAll('.tab').forEach(function (t) {
      t.setAttribute('aria-selected', t.getAttribute('data-view') === name ? 'true' : 'false');
    });
    var active = document.querySelector('.tab[aria-selected="true"]');
    if (active && active.scrollIntoView) {
      try { active.scrollIntoView({ block: 'nearest', inline: 'nearest' }); } catch (e) {}
    }
    if (history.replaceState) history.replaceState(null, '', name === 'overview' ? location.pathname + location.search : '#' + name);
    window.scrollTo(0, 0);
  }

  function bindTabs() {
    document.querySelectorAll('.tab').forEach(function (t) {
      t.addEventListener('click', function () { showView(t.getAttribute('data-view')); });
    });
    document.addEventListener('click', function (e) {
      var el = e.target.closest('[data-goto]');
      if (el) { showView(el.getAttribute('data-goto')); return; }
      var cp = e.target.closest('[data-copy]');
      if (cp) copyNumber(cp.getAttribute('data-copy'), cp.getAttribute('data-kind') || 'all');
    });
    var initial = (location.hash || '').replace('#', '');
    showView(initial || 'overview');
  }

  /* ---------- 시작 ---------- */

  function safe(name, fn) {
    try { fn(); } catch (err) {
      runtime.errors.push(name + ': ' + (err && err.message ? err.message : String(err)));
    }
  }

  function renderAll() {
    if (runtime.loaded === 0 && !document.getElementById('load-fail-banner')) {
      var banner = document.createElement('div');
      banner.id = 'load-fail-banner';
      banner.className = 'note';
      banner.style.marginBottom = '24px';
      banner.innerHTML = '<span><strong>데이터 파일을 불러오지 못했습니다.</strong> data/*.json은 상대 경로로 읽습니다. GitHub Pages 주소(https://pdy1124-cyber.github.io/life-radar/)에서 열거나, 로컬이면 저장소 루트에서 <code>python3 -m http.server</code>로 띄워 접속하세요. (index.html 직접 열기 file:// 로는 fetch가 막힙니다.)</span>';
      var main = $('#main');
      if (main) main.insertBefore(banner, main.firstChild);
    }
    safe('header', renderHeader);
    safe('overview', renderOverview);
    safe('market', renderMarket);
    safe('stocks', renderStocks);
    safe('rates', function () { fillRateFilters(); rateRows(); });
    safe('macro', renderMacro);
    safe('estate', function () { fillEstateFilters(); estateRows(); });
    safe('calendar', renderCalendar);
    safe('holidays', renderHolidays);
    safe('trade', renderTrade);
    safe('bids', function () { bindBids(); bidsRows(); });
    safe('numbers', renderNumbers);
    safe('fieldday', function () { fillCourses(); renderFieldday(); bindFieldday(); });
    safe('news', renderNews);
    safe('fx', renderFx);
    safe('status', renderStatus);
    safe('gaps', renderGaps);
    runtime.renderedAt = new Date();
  }

  document.addEventListener('DOMContentLoaded', function () {
    bindTabs();
    bindRefresh();
    loadData().then(function () {
      renderAll();
      renderStatus();
    });
    /* 정적 JSON과 별개로 브라우저가 공개 API를 직접 호출 — 실패하면 위 수집 JSON이 그대로 남는다 */
    loadFxLive();
    loadCryptoLive();
  });

  window.__lifeRadar = { data: data, runtime: runtime };
})();
