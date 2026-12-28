# 생활경제 레이더 (life-radar)

공공 API를 한 화면에 모은 정적 대시보드입니다. **키 없이도 샘플 데이터로 전부 동작**하고,
키 3개를 GitHub Secrets에 넣으면 수집기가 실데이터로 바꿔 줍니다.

- 라이브: https://pdy1124-cyber.github.io/life-radar/
- 스택: 정적 HTML/CSS/JS + GitHub Actions(수집) + GitHub Pages(호스팅). 빌드 도구·외부 라이브러리 없음.

## 탭

| 탭 | 내용 | 데이터 |
|---|---|---|
| 생활경제 요약 | 코스피·코스닥·유가·기준금리·물가·환율·예금 최고금리·청약 D-day·반도체 수출 KPI(미니 추세선 포함) | 아래 전체 |
| 시장·유가 | 코스피·코스닥·코스피200 20거래일 차트 + WTI·브렌트·두바이 + 국내 휘발유·경유 평균가 | market (+ 오피넷 키) |
| 주식·가상매매 | 코스피·코스닥·코스피200, 가상매매(모의) 보유 7칸 평가·수익률, 실현손익 원장, 키움 실계좌 연결 상태(계좌번호·금액 마스킹), 관심종목 시세 | stocks (네이버 금융 · 키움 브리지) |
| 금리·거시 | 예적금·주담대·신용대출 비교(정렬·필터) + ECOS 거시지표 | finlife, ECOS |
| 부동산·청약 | 아파트 실거래(지역·단지 필터) + 청약 캘린더 + 공휴일 | 국토부, 청약홈, 천문연 |
| 수출·입찰 | 월별 반도체 수출 차트 + 주요 품목 + 나라장터 공고 | 관세청, 나라장터 |
| 오늘의 숫자 | 대본용 숫자 카드 — 카드마다 쇼츠 훅 1줄·블로그 제목·요약 원클릭 복사 | 위 데이터 가공 |
| 필드데이 | 골프장별 기온·풍속·강수·미세먼지·일출몰·주변 식당 + 브라우저 키 테스트 | 기상청, 에어코리아, TourAPI, 천문연 |
| 뉴스·코인·글로벌 | 나스닥·S&P 500·전국 휘발유·날씨 + 암호화폐(업비트) + 실시간 환율 + 주요 뉴스 | market, news (+ 브라우저 직접 호출) |
| API 연동 상태 | 키 상태·데이터별 이번 수집 결과·마지막 성공 시각·런타임 진단·출처 | meta |

## 새로고침 · 실시간 데이터 (2026-12-13)

- 헤더 **↻ 새로고침** 버튼과 `화면 갱신 HH:MM:SS` — 버튼을 누르면 캐시를 쓰지 않고 `data/*.json`을 다시 읽어 다시 그립니다. 다른 탭에 갔다 5분 이상 지나 돌아와도 자동으로 다시 읽습니다.
- 정적 JSON `fetch`는 모두 `{ cache: 'no-store' }` + `?v=<타임스탬프>`로 CDN·브라우저 캐시를 우회합니다.
- **실시간 환율**(원/달러·100엔·위안·유로)은 브라우저가 `open.er-api.com`을 직접 호출하고, 실패하면 `api.frankfurter.dev`(ECB 고시) → 수집 파일의 한국은행 매매기준율 순으로 폴백합니다.
- **암호화폐**는 `api.upbit.com` 공개 시세를 직접 호출하고, 실패하면 `data/market.json`의 직전 수집값을 그대로 유지합니다(출처를 「수집」으로 표시).
- 실시간 값에는 조회 시각과 출처를 함께 표시하며, 어느 경로도 값을 지어내지 않습니다.

## 키 등록 (10분)

1. [data.go.kr](https://www.data.go.kr) 가입 → 아래 서비스 **활용신청**(자동승인)
   - 기상청 단기예보·초단기실황, 기상특보, 에어코리아 대기질, TourAPI v2,
     국토부 아파트 매매 실거래가, 청약홈(odcloud), 천문연 특일·일출일몰, 나라장터 입찰, 관세청 수출입
2. 마이페이지 → 일반 인증키(**Encoding**) 복사
3. [finlife.fss.or.kr](https://finlife.fss.or.kr) → auth 키 신청
4. [ecos.bok.or.kr](https://ecos.bok.or.kr) → 인증키 신청
5. 키는 **수집 서버의 비공개 환경설정 파일**(권한 600)에 둔다 → `DATA_GO_KR_KEY`, `ODCLOUD_KEY`(없으면 DATA 키 사용), `FINLIFE_KEY`·`ECOS_KEY`, (선택) `OPINET_KEY`
   - 서버 주소·키·접속 정보는 이 저장소에 넣지 않는다.
6. 수집 서버의 `run.sh`를 실행하거나 자동 수집(매일 06:20·12:20 KST)을 기다린다 → 수집 후 main 과 gh-pages(GitHub Pages 배포 브랜치)로 푸시
   - 푸시는 서버에 등록된 배포키로 한다. 키가 GitHub 저장소 Deploy keys에 등록되어 있어야 하며, 없으면 서버 로컬에만 쌓인다.
   - GitHub Actions 방식도 가능하지만 이 저장소는 App 연결에 `workflows` 권한이 없어 워크플로 파일을 푸시할 수 없다.

키는 Actions 안에서만 읽고, 저장소에는 결과 JSON만 커밋됩니다. 화면에는 나오지 않습니다.

## 수집기

```bash
DATA_GO_KR_KEY=... FINLIFE_KEY=... ECOS_KEY=... python3 scripts/collect.py
OPINET_KEY=... python3 scripts/collect.py     # 국내 휘발유·경유까지(선택)
python3 scripts/collect.py --dry-run   # 키 상태만 확인, 기록 없음
python3 scripts/collect.py --only stocks   # 주식 데이터만 갱신
```

## 주식 · 가상매매 (`config/portfolio.json`)

- **가상매매는 모의 기록**입니다. `config/portfolio.json`의 `virtual.positions`(최대 7칸: 종목코드·수량·평단가·매수일)와 `virtual.trades`(매도일·수량·매수가·매도가·수수료·세금)를 적으면 수집기가 네이버 금융 현재가로 평가금액·수익률·실현손익을 계산해 `data/stocks.json`에 넣습니다.
- `watchlist`에 종목코드를 넣으면 관심종목 시세(현재가·등락률·거래량·20거래일 흐름)가 함께 실립니다. 키가 필요 없습니다.
- **절대 넣지 않는 것**: 계좌번호·비밀번호·API 키. 이 저장소는 공개입니다.
- **키움 실계좌**는 오사카 서버의 브리지(`scripts/kiwoom_bridge.py`, 기존 `/opt/kiwoom` 클라이언트 재사용)가 요약을 남기고, 수집기는 그 요약만 읽습니다(`KIWOOM_SUMMARY_FILE`). 기본은 **보유 종목 수·수익률만** 싣고 금액은 빼며 계좌번호는 `****-**-**`로 마스킹합니다. 금액까지 공개하려면 브리지를 `LIFE_RADAR_PUBLISH_AMOUNTS=1`로 돌려야 합니다(공개 페이지에 금액이 보입니다).
- 브리지는 **읽기 전용**(`read_only: true`, `order_capable: false`)입니다 — 잔고·예수금 조회만 호출하고 주문 API 는 부르지 않습니다.
- 키 파일 경로: `/opt/kiwoom/kiwoom_client.py` 의 기본 키 경로는 작업공간 기준(`downloads/67546330_appkey.txt`)이라 서버에서는 `/downloads/...` 로 계산돼 키를 찾지 못합니다(2026-12-18 `delayed` 원인). 브리지가 `KIWOOM_APPKEY`·`KIWOOM_SECRETKEY` 환경변수가 없으면 `/opt/kiwoom/keys/`(또는 `KIWOOM_KEYS_DIR`)의 키 파일을 명시적으로 넘깁니다.
- `#status`(API 연동 상태) 탭의 **주식 연동** 표에서 지수 세션 상태(OPEN/CLOSE/PRE_OPEN/HOLIDAY/STALE), 시세·수집 시각, 유효시간, 종목 시세 상태, 키움 브리지 연결 상태(연결됨/조회 지연/미연동)와 주문 차단 여부를 확인할 수 있습니다.
- 토큰 발급이 막히는 시간대(장 시작 전)에는 브리지가 마지막 성공 점검 기록(`/opt/kiwoom/state/check_account.log`)으로 대체해 `state: delayed`로 남깁니다. 값을 지어내지 않습니다.

- 스케줄: 매일 06:20 / 12:20 KST — **코스피·코스닥·국제유가는 키 없이** 받습니다(네이버 금융·FRED). 국내 유가만 오피넷 키가 필요합니다.

## 시장 상태 판정 (닷 검토 패키지 · 2026-12-19 적용)

- `scripts/market_semantics.py` — 시장 상태 `classify` · 확정 종가 이력 `final_history` · 콘텐츠 생성 `render_index` (닷 검토 코드 패키지 그대로).
- `assets/number_gate.js` — `numberGate(item, now)` — 지수·종목 콘텐츠를 화면 표시·복사·내보내기 시점마다 다시 검사합니다(유효시간 `valid_until` 지나면 차단).
- `config/krx_calendar.json` — 한국거래소 공식 휴장일(2026·2027, open.krx.co.kr 휴장일 조회). `standard_session` 09:00–15:30 KST, `special_sessions` 로 개장 지연·단축 거래를 반영합니다. 달력이 없거나 유효기간(`verified_through`)이 지났거나 그 해 목록이 없으면 세션 미확인 → 자동으로 `STALE`(콘텐츠 제외) 처리됩니다.
- 지수 항목(`market.json indices`, `stocks.json quotes`)의 정규화 필드:
  `source_status`(원본 API 상태) · `status`(검증 상태 OPEN/CLOSE/PRE_OPEN/HOLIDAY/STALE) · `date`(실제 거래일) · `quote_at`(원본 시세 시각, 시간대 포함) · `observed_at`(수집 성공 시각) · `generated_at`(콘텐츠 생성 시각) · `fetch_state`(ok/fallback) · `publishable` · `valid_until` · `stale_note`.
- 시세 시각과 수집 시각, 콘텐츠 생성 시각은 서로 다른 값으로 둡니다. 하나의 `fetched_at` 으로 합치지 않습니다.
- 수집 실패로 이전 값을 재사용하면 `fetch_state: "fallback"`, `status: "STALE"`, `publishable: false` 로 남기고 대본에서 제외합니다. 기준일이 없으면 오늘 날짜로 채우지 않고 `stale`.
- `data/market.json` 의 `krx_session` 에 판정에 쓴 세션(phase · expected_date · open_at · close_at · next_open_at · verified)을 남깁니다.
- 지수 차트·미니 스파크라인은 `final_history` 와 같은 규칙으로 당일 장중 값을 이력에서 빼고, 종가가 확인된 날에만 당일 값을 포함합니다.
- `numbers.json` 의 일반 지표도 `basis_period` · `cadence` · `observed_at` · `generated_at` · `fetch_state` 를 구분해 남기고, 기준일 누락·이전 값 재사용·기간 경과는 대본 사용을 잠급니다.
- 회귀 테스트:
  ```bash
  cd scripts && python3 -m unittest -v test_market_semantics test_collect_semantics test_http_retry   # 42건
  # JS(numberGate) 9건: node scripts/test_number_gate.js  (또는 quickjs 로 동일 실행)
  ```
- 키가 없으면 해당 데이터는 **건너뛰고 기존 JSON을 그대로 둡니다** → 사이트는 계속 동작
- HTTP 일시 오류(`RemoteDisconnected`·연결 리셋·타임아웃·5xx/429)는 `collect.py`의 `_http_get`에서 지수 백오프(기본 1.5s×2ⁿ, 1회 대기 상한 12s, equal jitter, 요청당 총 90s 예산, 최대 4회 시도)로 재시도합니다(2026-12-29 적용). 키·승인 등 4xx 응답은 재시도하지 않습니다.
- 재시도를 모두 소진하면 해당 데이터 파일은 덮어쓰지 않고 **마지막 정상값을 유지**하며, `meta.json`의 해당 데이터셋에 `state: "error"`, `stale: true`, `last_error_at`, 보존된 `last_ok_at`·`as_of`가 남습니다.
- 수집 실패 시 `meta.json`에 그 데이터셋이 `state: "error"`로 남고, 그 데이터로 만든 「오늘의 숫자」 카드는
  `갱신 지연 — 대본 사용 제외`로 표시되어 복사가 잠깁니다.
- `meta.json`의 `last_run`·`generated_at`은 **매 실행마다** 갱신됩니다(이전에는 내용이 같으면 파일을 쓰지 않아 화면이 이전 수집 시각을 그대로 보여 줬습니다).

## 데이터 파일

| 파일 | 스키마 요약 |
|---|---|
| `data/meta.json` | `mode(sample/live)`, `keys[]`, `datasets[]`(run_state·last_ok_at 포함), `generated_at`, `last_run` |
| `data/macro.json` | `items[]: label, value, unit, change, change_dir, detail, stat_code, history[](미니 차트)` |
| `data/market.json` | `indices[]: name, value, change, change_pct, date, source_status, status, quote_at, observed_at, fetch_state, publishable, valid_until, stale_note, history[]` / `krx_session{}` / `oils[]` (cadence·basis_period) / `fuel[]` / `global_indices[]` / `crypto[]` / `summary`, `tone` |
| `data/stocks.json` | `indices[]` / `quotes[]: code, name, market, price, change, change_pct, volume, history[]` / `watchlist[]` / `virtual{slots, used, positions[], totals, realized{trades[]}}` / `account{state, masked_account, holdings_count, pnl_pct}` |
| `config/portfolio.json` | 입력 파일 — `virtual.positions[]`(code·name·qty·avg_price·opened) · `virtual.trades[]`(code·qty·buy_price·sell_price·fee·tax·sold_at) · `watchlist[]` · `account.broker` |
| `data/rates.json` | `products[]: type, bank, product, term, rate_min, rate_max, channel` |
| `data/realestate.json` | `items[]: district, dong, complex, area, floor, price(만원), date, build_year` |
| `data/applyhome.json` | `items[]: name, region, type, units, apply_start, apply_end, winner` |
| `data/holidays.json` | `items[]: date, name` |
| `data/trade.json` | `months[]: month, semiconductor, total, yoy_semiconductor` / `items[]` |
| `data/bids.json` | `items[]: title, org, category, close, price(원)` |
| `data/numbers.json` | `items[]: tag, figure, hook, interpret, short_hook, blog_title, blog_summary, series[](선택), source, dataset, basis_date, basis_period, cadence, observed_at, generated_at, fetch_state, stale, stale_note` + 증시 항목은 `status, publishable, valid_until, quote_at, observed_at` (numberGate) |
| `data/fieldday.json` | `courses[]`, `weather{hours, air, sun, nearby, field_note}` |

## 디자인 원칙

- 네이비 `#0B1A2B` + 포인트 1색 `#2563EB`. 그라데이션·글로우·이중 그림자·UI 이모지 없음
- 구분은 `1px solid #E7E9EC` 헤어라인과 4px 배수 여백, 라운드 카드 12px·버튼 8px·칩 6px
- 숫자는 `tabular-nums`, 데스크톱·모바일(390×844) 반응형

## 로컬 실행

```bash
python3 -m http.server 8080   # 저장소 루트에서
# http://localhost:8080
```

`index.html`을 파일로 직접 열면 `fetch('data/*.json')`이 막혀 빈 화면이 됩니다. 로컬 서버를 쓰세요.

## 출처

기상청 · 한국환경공단 · 한국관광공사 · 한국천문연구원 · 국토교통부 · 한국부동산원 · 조달청 · 관세청 ·
금융감독원 · 한국은행 · 네이버 금융(한국거래소 시세) · FRED(미국 세인트루이스 연준, EIA·OPEC 원자료) ·
한국석유공사 오피넷 — 공공누리 제1유형(출처표시). 금리·실거래·수출·주가·유가 수치는 공시·통계·시세 기준이며
투자 권유가 아닙니다.
