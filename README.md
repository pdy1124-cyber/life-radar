# 생활경제 레이더 (life-radar)

공공 API를 한 화면에 모은 정적 대시보드입니다. **키 없이도 샘플 데이터로 전부 동작**하고,
키 3개를 GitHub Secrets에 넣으면 수집기가 실데이터로 바꿔 줍니다.

- 라이브: https://pdy1124-cyber.github.io/life-radar/
- 스택: 정적 HTML/CSS/JS + GitHub Actions(수집) + GitHub Pages(호스팅). 빌드 도구·외부 라이브러리 없음.

## 탭

| 탭 | 내용 | 데이터 |
|---|---|---|
| 생활경제 요약 | 기준금리·물가·환율·예금 최고금리·청약 D-day·반도체 수출 KPI | 아래 전체 |
| 금리·거시 | 예적금·주담대·신용대출 비교(정렬·필터) + ECOS 거시지표 | finlife, ECOS |
| 부동산·청약 | 아파트 실거래(지역·단지 필터) + 청약 캘린더 + 공휴일 | 국토부, 청약홈, 천문연 |
| 수출·입찰 | 월별 반도체 수출 차트 + 주요 품목 + 나라장터 공고 | 관세청, 나라장터 |
| 오늘의 숫자 | 대본용 숫자 훅 10개(수치·출처·기준일·조회 시각·복사) | 위 데이터 가공 |
| 필드데이 | 골프장별 기온·풍속·강수·미세먼지·일출몰·주변 식당 + 브라우저 키 테스트 | 기상청, 에어코리아, TourAPI, 천문연 |
| API 연동 상태 | 키 3개 상태·연동 순서·데이터 파일 상태·런타임 진단·출처 | meta |

## 키 등록 (10분)

1. [data.go.kr](https://www.data.go.kr) 가입 → 아래 서비스 **활용신청**(자동승인)
   - 기상청 단기예보·초단기실황, 기상특보, 에어코리아 대기질, TourAPI v2,
     국토부 아파트 매매 실거래가, 청약홈(odcloud), 천문연 특일·일출일몰, 나라장터 입찰, 관세청 수출입
2. 마이페이지 → 일반 인증키(**Encoding**) 복사
3. [finlife.fss.or.kr](https://finlife.fss.or.kr) → auth 키 신청
4. [ecos.bok.or.kr](https://ecos.bok.or.kr) → 인증키 신청
5. 키는 **오사카 서버** `/opt/life-radar-sync/.env` (권한 600)에 둔다 → `DATA_GO_KR_KEY`, `ODCLOUD_KEY`(없으면 DATA 키 사용), 발급 시 `FINLIFE_KEY`·`ECOS_KEY`
6. **`/opt/life-radar-sync/run.sh`** 를 실행하거나 크론(매일 06:20·12:20 KST)을 기다린다 → 수집 후 main·gh-pages로 푸시
   - 푸시는 서버의 배포키(`~/.ssh/life_radar_deploy`)로 한다. 키가 GitHub 저장소 Deploy keys에 등록되어 있어야 하며, 없으면 `out/` 에만 쌓인다.
   - GitHub Actions 방식도 가능하지만 이 저장소는 App 연결에 `workflows` 권한이 없어 워크플로 파일을 푸시할 수 없다.

키는 Actions 안에서만 읽고, 저장소에는 결과 JSON만 커밋됩니다. 화면에는 나오지 않습니다.

## 수집기

```bash
DATA_GO_KR_KEY=... FINLIFE_KEY=... ECOS_KEY=... python3 scripts/collect.py
python3 scripts/collect.py --dry-run   # 키 상태만 확인, 기록 없음
```

- 스케줄: 매일 06:20 / 12:20 KST (`cron` UTC 21:20 / 03:20)
- 키가 없으면 해당 데이터는 **건너뛰고 기존 JSON을 그대로 둡니다** → 사이트는 계속 샘플로 동작
- 수집 실패 시 `meta.json`에 `state: "error"`가 남고, 그 데이터로 만든 「오늘의 숫자」 카드는
  `갱신 지연 — 대본 사용 제외`로 표시되어 복사가 잠깁니다.

## 데이터 파일

| 파일 | 스키마 요약 |
|---|---|
| `data/meta.json` | `mode(sample/live)`, `keys[]`, `datasets[]`, `generated_at` |
| `data/macro.json` | `items[]: label, value, unit, change, change_dir, detail, stat_code` |
| `data/rates.json` | `products[]: type, bank, product, term, rate_min, rate_max, channel` |
| `data/realestate.json` | `items[]: district, dong, complex, area, floor, price(만원), date, build_year` |
| `data/applyhome.json` | `items[]: name, region, type, units, apply_start, apply_end, winner` |
| `data/holidays.json` | `items[]: date, name` |
| `data/trade.json` | `months[]: month, semiconductor, total, yoy_semiconductor` / `items[]` |
| `data/bids.json` | `items[]: title, org, category, close, price(원)` |
| `data/numbers.json` | `items[]: tag, figure, hook, interpret, source, dataset, basis_date, fetched_at` |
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
금융감독원 · 한국은행 — 공공누리 제1유형(출처표시). 금리·실거래·수출 수치는 공시·통계 기준이며
투자 권유가 아닙니다.
