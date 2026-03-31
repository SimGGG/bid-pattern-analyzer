# 조달청 입찰패턴 분석 시스템

나라장터(data.go.kr) 낙찰정보서비스 API를 활용하여 공사 입찰의 경쟁사 투찰 패턴을 분석하고, 최적 입찰 구간을 도출하는 시스템입니다.

## 주요 기능

- **데이터 수집**: 낙찰목록, 개찰결과, 개찰완료(업체별 투찰정보) 자동 수집
- **경쟁사 식별**: 이분그래프 기반 공동참여율/Jaccard 유사도/지역 중복도 종합 분석
- **투찰 패턴 분석**: HHI(집중도), KDE(커널밀도추정), 시계열 추세 분석
- **최적 구간 추천**: KDE 시뮬레이션 기반 낙찰확률 산출 및 투찰률 구간 추천
- **검증 프레임워크**: Back-test, 데이터 충분성 평가, 캘리브레이션 분석

## 프로젝트 구조

```
조달청_입찰패턴분석/
├── .env                          # API 키 설정
├── .env.example                  # API 키 설정 템플릿
├── data/
│   └── bid_analysis.db           # SQLite 데이터베이스 (핵심 저장소)
├── collector/                    # 데이터 수집 패키지
│   ├── __main__.py               # 메인 수집기 (python -m collector)
│   ├── config.py                 # 공용 설정 (DB 경로 등)
│   ├── schema.py                 # DB 스키마 및 필드 매핑 정의
│   ├── db.py                     # DB CRUD 래퍼
│   └── api.py                    # API 호출 공통 유틸
├── analysis/                     # 분석 모듈
│   ├── competitor.py             # 경쟁사 식별
│   ├── pattern.py                # 투찰률 패턴 분석
│   ├── optimizer.py              # 최적 입찰 구간 추천
│   └── validator.py              # 검증 프레임워크
└── pipeline_analysis.ipynb       # 분석 파이프라인 노트북
```

## 사전 요구사항

- Python 3.11 이상
- 공공데이터포털 API 키 ([발급 안내](https://www.data.go.kr/))
  - 서비스: **나라장터 낙찰정보서비스** 활용 신청 필요

### Python 패키지

```bash
pip install pandas numpy scipy matplotlib
```

## 초기 설정

### 1. API 키 등록

`.env.example`을 복사하여 `.env` 파일을 생성하고 발급받은 API 키를 입력합니다.

```bash
cp .env.example .env
```

```
# .env
DATA_GO_KR_API_KEY=발급받은_일반인증키(Decoding)
```

### 2. 데이터베이스 초기화

수집기를 처음 실행하면 빈 DB가 자동 생성됩니다. 별도의 초기화 작업은 필요하지 않습니다.

## 데이터 수집

### 수집기 개요

수집기(`collector/`)는 아래 순서로 동작하며, 실행할 때마다 자동으로 다음 작업을 판단합니다.

```
실행 → quota 확인 → 미수집 날짜범위 API 수집 → OPENG_COMPT 큐 구축 → 우선순위 순 수집 → quota 소진 시 중단
```

- **일일 API 한도**: 1,000건 (공공데이터포털 기본)
- **자동 재개**: 중단된 지점부터 자동으로 이어서 수집
- **우선순위**: P0(대상업체) > P1(경쟁사) > P2(대규모공고) > P3(일반)

### 기본 실행

```bash
# 매일 실행 (전체 자동 모드)
python -m collector --target-bizno 1298669885

# 경쟁사 목록도 지정하여 우선순위 부여
python -m collector \
    --target-bizno 1298669885 \
    --competitor-biznos 6158602968,2158173822
```

수집기는 매일 실행하면 됩니다. 마지막 실행 상태를 DB에 기록하므로, 중간에 건너뛴 날이 있어도 다음 실행 시 자동으로 이어갑니다.

### 수집 현황 확인

```bash
python -m collector --status
```

출력 예시:
```
============================================================
  수집 현황 리포트
============================================================
  날짜: 2026-03-28
  오늘 API 호출: 200/1,000 (잔여: 800)

[핵심 테이블]
  notices:      65,305건
  bid_results:  56,541건
  openg_compt:  80,176건

[OPENG_COMPT 수집 큐]
  전체: 63,269건
  완료: 76건 (0.1%)
  대기: 63,193건
  예상 소요: ~63일
============================================================
```

### 수집기 옵션

| 옵션 | 설명 | 기본값 |
|------|------|--------|
| `--status` | 수집 현황만 출력 | - |
| `--phase` | 수집 단계 선택 (`date-range`, `openg-compt`, `auto`) | `auto` |
| `--start-date` | 수집 시작일 | `2025-07-01` |
| `--end-date` | 수집 종료일 | `2025-12-31` |
| `--target-bizno` | 대상업체 사업자번호 (P0 우선순위) | - |
| `--competitor-biznos` | 경쟁사 사업자번호 (쉼표 구분, P1 우선순위) | - |
| `--daily-limit` | 일일 API 호출 제한 | `1000` |
| `--dry-run` | API 호출 없이 수집 계획만 출력 | - |
| `--rebuild-queue` | 수집 큐 재구축 (우선순위 재할당) | - |

### 수집 전략 참고

**날짜범위 API** (낙찰목록 + 개찰결과목록)는 매우 효율적입니다. 6개월분이 약 200건의 API 호출로 수집됩니다.

**OPENG_COMPT** (공고별 전체 투찰 정보)는 공고 1건당 1~11건의 API 호출이 필요합니다. 6개월 약 63,000건 공고의 전수 수집에는 매일 실행 기준 약 63일이 소요됩니다.

## 분석 실행

### Python 코드로 분석

```python
import sys; sys.path.insert(0, '.')
from analysis.competitor import CompetitorAnalyzer
from analysis.pattern import PatternAnalyzer
from analysis.optimizer import BidOptimizer
from analysis.validator import DataSufficiencyScorer

TARGET_BIZNO = '1298669885'  # 분석 대상 업체
```

#### 1. 경쟁사 식별

```python
ca = CompetitorAnalyzer()

# 대상업체 정보
info = ca.get_target_info(TARGET_BIZNO)
print(f"{info['name']}: 낙찰 {info['win_count']}건, 투찰 {info['bid_count']}건")

# 상위 10개 경쟁사
competitors = ca.identify_competitors(TARGET_BIZNO, top_n=10)
print(competitors[['업체명', '공동참여수', '전체투찰수', 'Jaccard', '종합점수']])
```

경쟁사 종합점수는 아래 가중 합산으로 산출됩니다:

```
종합점수 = 0.4 x 공동참여율 + 0.4 x Jaccard 유사도 + 0.2 x 지역중복도
```

#### 2. 투찰 패턴 분석

```python
pa = PatternAnalyzer()
comp_biznos = competitors['사업자번호'].tolist()[:5]

# 대상 + 경쟁사 패턴 비교
stats = pa.analyze_competitors(TARGET_BIZNO, comp_biznos)
print(stats[['구분', '업체명', '투찰건수', '데이터충분성', '평균(%)', 'HHI', '최빈구간']])
```

| 지표 | 의미 |
|------|------|
| HHI | Herfindahl-Hirschman Index. 1에 가까울수록 특정 구간 집중 |
| 최빈구간 | 가장 많이 투찰한 투찰률 구간 |
| 데이터충분성 | Low(n<10) / Medium(10~29) / High(30+) |

#### 3. B의 전체 투찰 이력 조회

MVP에서는 A와 동시참여한 공고만 분석했지만, 이제 **B의 전체 투찰 기록**을 조회할 수 있습니다.

```python
# B의 전체 투찰 이력 (동시참여 여부 무관)
history = ca.get_bidder_full_history('6158602968')
print(f"전체 투찰: {len(history)}건, 공고: {history['bid_ntce_no'].nunique()}건")
```

#### 4. 최적 입찰 구간 추천

```python
opt = BidOptimizer()
report = opt.generate_report(TARGET_BIZNO, rate_range=(89.5, 91.5))

print(f"추천 투찰률: {report['추천']['추천투찰률']}%")
print(f"예상 낙찰확률: {report['추천']['예상낙찰확률']:.1%}")
print(f"데이터충분성: {report['데이터충분성']}")

# 구간별 낙찰확률 상위 10개
zones = report['구간분석']
print(zones.head(10)[['순위', '투찰률', '낙찰확률']])
```

추천 엔진은 경쟁사별 KDE 모델을 구축한 뒤, 각 투찰률에서 몬테카를로 시뮬레이션으로 낙찰확률을 산출합니다.

#### 5. 검증 (데이터 충분성 + Back-test)

```python
# 데이터 충분성 평가
dss = DataSufficiencyScorer()
readiness = dss.score_analysis_readiness(TARGET_BIZNO, comp_biznos)
print(f"분석 준비도: {readiness['readiness']}")  # Ready / Partial / Insufficient

# Back-test (다월 데이터 축적 후)
from analysis.validator import generate_validation_report
val = generate_validation_report(
    target_bizno=TARGET_BIZNO,
    competitor_biznos=comp_biznos,
    split_date='2025-11-01',  # train: ~10월, test: 11월~
)
if val['backtest'] and 'metrics' in val['backtest']:
    m = val['backtest']['metrics']
    print(f"적중률: {m['avg_hit_rate']:.1%}")
    print(f"MAPE: {m['avg_mape_pct']:.2f}%")
    print(f"CI 폭: {m['avg_sharpness']:.3f}")
```

| 검증 지표 | 의미 | 이상적인 값 |
|----------|------|-----------|
| 적중률 (Hit Rate) | 실제 투찰률이 예측 90% CI 안에 든 비율 | 90% |
| MAPE | 예측 평균 vs 실제 투찰률 오차율 | 낮을수록 좋음 |
| CI 폭 (Sharpness) | 예측 구간의 평균 폭 | 좁을수록 실용적 |
| 캘리브레이션 갭 | 적중률과 기대 커버리지(90%)의 차이 | 0에 가까울수록 좋음 |

## 데이터베이스 구조

SQLite 파일: `data/bid_analysis.db`

### 핵심 데이터 테이블

| 테이블 | 내용 | 주요 컬럼 |
|--------|------|----------|
| `notices` | 개찰결과 공사 목록 | bid_ntce_no, bid_ntce_nm, prtcpt_cnum, progs_div_cd_nm |
| `bid_results` | 낙찰 목록 | bid_ntce_no, fnl_scsbid_bizno, fnl_scsbid_rate |
| `openg_compt` | 개찰완료 투찰 상세 | bid_ntce_no, bidder_bizno, bid_rate, bid_dt |

### 수집 관리 테이블

| 테이블 | 용도 |
|--------|------|
| `date_range_collection` | 날짜범위 API 수집 이력 (기간별 완료 여부) |
| `notice_collection_queue` | OPENG_COMPT 수집 큐 (우선순위, 상태 관리) |
| `daily_api_calls` | 일일 API 호출 카운터 |
| `collection_sessions` | 수집 세션 로그 |

### pandas로 직접 조회

```python
import sqlite3
import pandas as pd

conn = sqlite3.connect('data/bid_analysis.db')

# 특정 업체의 전체 투찰 기록
df = pd.read_sql_query(
    "SELECT * FROM openg_compt WHERE bidder_bizno = '1298669885'", conn
)

# 특정 공고의 전체 참여 업체
df = pd.read_sql_query(
    "SELECT * FROM openg_compt WHERE bid_ntce_no = 'R25BK01199984' ORDER BY openg_rank", conn
)

# 낙찰률 통계
df = pd.read_sql_query(
    "SELECT fnl_scsbid_bizno, COUNT(*) cnt, AVG(fnl_scsbid_rate) avg_rate "
    "FROM bid_results GROUP BY fnl_scsbid_bizno ORDER BY cnt DESC LIMIT 20", conn
)

conn.close()
```

## API 참고

본 시스템은 나라장터 낙찰정보서비스(ScsbidInfoService)의 4개 오퍼레이션을 사용합니다.

| 오퍼레이션 | 조회 방식 | 용도 |
|-----------|----------|------|
| `getScsbidListSttusCnstwk` | 날짜범위 | 공사 낙찰 목록 (낙찰업체, 낙찰률) |
| `getOpengResultListInfoCnstwk` | 날짜범위 | 개찰결과 공사 목록 (개찰완료/유찰 구분) |
| `getOpengResultListInfoOpengCompt` | 공고번호 | 공고별 전체 참여업체 투찰 정보 |
| `getOpengResultListInfoCnstwkPreparPcDetail` | 공고번호 | 예비가격 상세 (향후 확장 예정) |

공식 문서: [나라장터 낙찰정보서비스 API](https://www.data.go.kr/)

## 주의사항

- **API 일일 한도**: 1,000건/일. 수집기가 자동으로 quota를 관리하며, 소진 시 안내 후 중단합니다.
- **DB 파일**: Google Drive에 위치하므로 SQLite journal mode를 `DELETE`로 설정합니다 (WAL 모드는 동기화 충돌 발생). 이미 코드에 반영되어 있습니다.
- **데이터 신뢰도**: 투찰 건수 30건 미만의 업체는 패턴 분석 신뢰도가 낮습니다 (`데이터충분성: Low`). 수집이 누적될수록 분석 정확도가 향상됩니다.
- **수집 기간**: 현재 기본 설정은 2025년 7월~12월(6개월)입니다. `--start-date`, `--end-date` 옵션으로 변경할 수 있습니다.
