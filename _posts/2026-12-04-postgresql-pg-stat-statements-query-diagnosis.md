---
layout: post
title: "PostgreSQL pg_stat_statements로 느린 쿼리 찾기: 정규화·누적 통계·스냅샷 차분과 진단 순서"
categories: [DBA]
tags: [dba, postgresql, pg_stat_statements, query-performance, monitoring, sql, explain]
description: "PostgreSQL pg_stat_statements 확장이 쿼리를 정규화해 누적 통계를 쌓는 원리와 설치·핵심 컬럼·정렬 기준·스냅샷 차분·초기화·한계를 실행 가능한 조회 쿼리와 함께 정리하고, EXPLAIN으로 이어지는 진단 순서를 설명합니다."
---

## 먼저 답하기

### Q. "DB가 느려요"라는 말만 들었을 때, 어떤 쿼리부터 봐야 하나요?

A. 가장 먼저 필요한 것은 **어떤 쿼리가 서버 시간을 가장 많이 쓰는지**에 대한 순위입니다. 느껴지는 느림은 "한 번이 오래 걸리는 쿼리" 때문일 수도 있고, "한 번은 빠르지만 초당 수천 번 실행되는 쿼리" 때문일 수도 있습니다. PostgreSQL의 `pg_stat_statements`는 서버가 실행한 SQL을 모양이 같은 것끼리 묶어 실행 횟수, 총 실행 시간, 평균 시간, 읽은 블록 수, 임시 파일 사용량 등을 누적해서 보여 주는 공식 확장(extension)입니다. 이 순위표가 있으면 "추측으로 인덱스를 추가"하는 대신 "상위 몇 개 쿼리의 실행 계획을 본다"로 작업 순서가 바뀝니다.

### Q. 설치만 하면 바로 원인까지 알려 주나요?

A. 아닙니다. `pg_stat_statements`는 **무엇이 비싼지 알려 주는 도구**이지 **왜 비싼지 설명하는 도구**가 아닙니다. 누적 카운터이므로 "지금 이 순간" 느린 이유는 두 시점의 값을 빼서 구간을 만들어야 보이고, 대기 이벤트(락 대기 등)나 바인드 파라미터 값, 실행 계획 자체는 담기지 않습니다. 그래서 이 글은 "순위 찾기 → 원인 범주 나누기 → `EXPLAIN`으로 확인 → 변경 후 다시 비교"라는 순서로 도구의 역할과 한계를 함께 설명합니다.

### Q. 운영 DB에 켜도 안전한가요?

A. 공식 문서는 이 모듈이 쿼리 실행 때 통계를 갱신하는 비용이 있다는 전제로 설정 항목(`track`, `track_planning`, `max` 등)을 제공합니다. 이 글에서 성능 영향의 크기를 직접 측정한 것처럼 쓰지는 않습니다. 대신 켜기 전에 점검할 항목(재시작 필요 여부, 권한, 공유 메모리, 쿼리 텍스트에 민감 정보가 남는지)과 먼저 비운영 환경에서 확인하는 절차를 정리합니다.

## 먼저 알아둘 기반 기술

이 절은 본문의 「설치와 설정」「핵심 컬럼 읽기」「스냅샷 차분」을 이해하는 데 필요한 사전 개념을 가장 밑바닥부터 쌓습니다. 쿼리 한 건이 서버에서 거치는 단계에서 출발해, 같은 쿼리를 하나로 묶는 정규화, 확장이 서버 안에 자리 잡는 방식, 누적 카운터를 읽는 법, 버퍼 캐시 수치의 의미 순서로 이어집니다. 마지막의 연결 지도 표에서 각 개념이 본문 어느 절로 이어지는지 확인할 수 있습니다.

### 쿼리 한 건이 거치는 단계: 파싱·계획·실행

SQL을 서버에 보내면 PostgreSQL은 크게 세 단계를 거칩니다. 먼저 문장을 문법에 맞게 해석하는 파싱(parsing), 어떤 인덱스를 쓰고 어떤 순서로 테이블을 조인할지 비용을 비교해 고르는 계획(planning), 그 계획대로 실제로 행을 읽고 계산하는 실행(execution)입니다. 식당에 비유하면 주문서를 읽는 일, 조리 순서를 정하는 일, 실제로 요리하는 일에 해당합니다. 대부분의 쿼리에서 시간은 실행 단계에 쓰이지만, 아주 복잡한 쿼리나 파티션이 많은 테이블에서는 계획 단계도 무시하기 어려울 수 있습니다.

이 구분이 왜 필요할까요? `pg_stat_statements`의 시간 컬럼이 `total_exec_time`(실행 시간)과 `total_plan_time`(계획 시간)으로 나뉘어 있기 때문입니다. 두 값을 구분하지 않고 "쿼리가 느리다"고만 말하면, 계획 시간이 큰 쿼리에 인덱스를 추가하는 식의 엉뚱한 처방을 하게 됩니다. 이 개념은 아래 「핵심 컬럼 읽기」 절에서 시간 컬럼을 해석할 때 직접 쓰입니다.

### 쿼리 정규화와 queryid: 값만 다른 쿼리를 하나로 묶기

애플리케이션은 `SELECT * FROM orders WHERE user_id = 101`, `... = 102`처럼 값만 바꿔 같은 모양의 쿼리를 수없이 보냅니다. 이것을 문장 그대로 구분하면 통계가 수백만 줄로 흩어져 아무것도 알 수 없습니다. 그래서 상수 리터럴을 `$1`, `$2` 같은 자리 표시자로 바꾸어 "모양이 같은 쿼리"를 하나의 항목으로 묶는 과정을 정규화(normalization)라고 합니다. 묶인 항목은 쿼리 식별자 `queryid`라는 숫자로 구분됩니다. `queryid`는 파싱된 쿼리 트리를 바탕으로 계산한 해시 값입니다.

이 개념을 모르면 두 가지 오해가 생깁니다. 하나는 "내가 실행한 값이 결과에 안 보인다"는 오해이고, 다른 하나는 "같은 쿼리인데 항목이 둘로 나뉜다"는 오해입니다. 값은 의도적으로 지워지며, 스키마가 다르거나 사용자·데이터베이스가 다르면 같은 문장도 다른 항목이 될 수 있습니다. 이 내용은 아래 「핵심 컬럼 읽기」와 「한계」 절에서 파라미터 값이 없는 이유, 항목이 나뉘는 조건으로 다시 나옵니다.

### 공유 메모리와 shared_preload_libraries: 확장이 서버 안에 자리 잡는 방식

PostgreSQL은 연결마다 별도의 서버 프로세스(backend)를 띄우고, 이 프로세스들이 함께 쓰는 메모리 영역을 공유 메모리(shared memory)라고 부릅니다. 모든 접속의 쿼리 통계를 한곳에 모으려면 어느 한 프로세스의 개인 메모리가 아니라 이 공유 메모리에 통계 표를 두어야 합니다. `pg_stat_statements`는 서버가 시작될 때 공유 메모리에 해시 테이블을 확보하고, 각 쿼리가 끝날 때마다 해당 항목의 카운터를 올립니다.

공유 메모리는 서버 시작 시점에 크기를 정해 확보하므로, 확장을 설정 파일의 `shared_preload_libraries`에 적어 서버를 **재시작**해야 합니다. `CREATE EXTENSION`만으로는 뷰가 생길 뿐 통계 수집은 시작되지 않습니다. 이 사실은 아래 「설치와 설정」 절의 순서, 그리고 `pg_stat_statements.max`로 항목 수를 제한하는 이유로 이어집니다.

### 누적 카운터와 스냅샷 차분: 합계에서 구간을 꺼내기

자동차의 총 주행거리계(odometer)를 떠올려 보면 됩니다. 계기판에는 "지금까지 총 몇 km"만 보이고, 오늘 출근길이 얼마였는지는 출발 전과 도착 후의 값을 빼야 압니다. `pg_stat_statements`의 `calls`, `total_exec_time`, `rows`는 통계를 마지막으로 초기화한 뒤 계속 늘기만 하는 누적 카운터입니다. 따라서 장애 구간을 보고 싶다면 구간 시작과 끝의 값을 따로 저장해 차이(delta)를 구해야 합니다.

이 개념이 없으면 "어제부터 켜 둔 서버에서 지금 느린 쿼리가 안 보인다"는 상황이 생깁니다. 3주 동안 쌓인 합계 속에서 오늘 한 시간의 변화는 묻히기 때문입니다. 이 방법은 아래 「스냅샷 차분으로 구간 분석하기」 절에서 실제 쿼리로 구현합니다.

### 버퍼 캐시와 블록 읽기: shared_blks_hit·read의 의미

PostgreSQL은 데이터를 8KB 단위의 블록(block, 페이지)으로 저장하고, 자주 쓰는 블록을 `shared_buffers`라는 메모리 영역(버퍼 캐시)에 올려 둡니다. 쿼리가 블록을 요청했을 때 버퍼 캐시에 있으면 hit, 없어서 운영체제나 디스크에서 가져오면 read로 집계됩니다. 여기서 read는 곧바로 "물리 디스크 읽기"를 뜻하지는 않습니다. 운영체제 페이지 캐시에서 올 수도 있기 때문입니다.

이 개념을 알아야 `shared_blks_hit`, `shared_blks_read`, `temp_blks_written` 같은 컬럼이 무엇을 말하는지 읽을 수 있습니다. 예를 들어 호출 한 번에 읽는 블록 수가 비정상적으로 많다면 불필요하게 많은 행을 훑고 있다는 신호일 수 있습니다. 이 해석은 아래 「버퍼·임시 파일·WAL로 원인 범주 나누기」 절에서 사용합니다.

### 기반 개념과 본문 절의 연결 지도

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
|---|---|---|
| 파싱·계획·실행 단계 | 핵심 컬럼 읽기 | 계획 시간과 실행 시간 컬럼을 구분해 해석 |
| 쿼리 정규화와 queryid | 핵심 컬럼 읽기 / 한계와 오해 | 값이 지워지는 이유, 항목이 묶이고 나뉘는 조건 이해 |
| 공유 메모리와 preload | 설치와 설정 | 재시작이 필요한 이유, max 설정의 의미 |
| 누적 카운터와 차분 | 스냅샷 차분으로 구간 분석하기 | 구간별 변화량을 구하는 쿼리 설계 |
| 버퍼 캐시와 블록 읽기 | 버퍼·임시 파일·WAL로 원인 범주 나누기 | 블록·임시 파일 수치로 원인 가설 세우기 |

## pg_stat_statements란 무엇이고 왜 필요한가

`pg_stat_statements`는 PostgreSQL 배포본의 contrib 모듈로 제공되는 공식 확장입니다. 서버가 실행한 SQL 문장의 계획·실행 통계를 추적하며, 조회는 같은 이름의 뷰(view)로 합니다. 확장이 없어도 `pg_stat_activity` 뷰로 지금 실행 중인 쿼리는 볼 수 있지만, 이미 끝난 쿼리는 사라집니다. 서버 로그의 느린 쿼리 기록(`log_min_duration_statement`)은 임계값을 넘은 개별 실행만 남기므로, "짧지만 압도적으로 자주 실행되는 쿼리"를 놓치기 쉽습니다. 누적 통계가 있어야 두 종류를 같은 기준(총 시간)으로 비교할 수 있습니다.

아래 그림은 쿼리가 정규화되어 공유 메모리의 통계 표에 쌓이고, 운영자가 뷰로 조회·스냅샷 차분을 하는 흐름입니다.

<figure class="article-figure"><img src="{{ '/assets/images/pg-stat-statements-flow.svg' | relative_url }}" alt="쿼리가 정규화되어 queryid별로 공유 메모리 통계 표에 누적되고 뷰 조회와 스냅샷 차분으로 EXPLAIN 분석으로 이어지는 흐름"><figcaption>그림. 쿼리는 정규화되어 queryid별 누적 통계로 쌓이고, 스냅샷 차분으로 구간을 만든 뒤 EXPLAIN으로 원인을 확인한다. 이미지 출처: 직접 제작</figcaption></figure>

## 설치와 설정: 재시작이 필요한 이유

앞서 기반 기술에서 본 공유 메모리 때문에, 설치는 두 단계입니다. 첫째, `postgresql.conf`에서 라이브러리를 미리 적재하도록 설정하고 서버를 재시작합니다. 둘째, 조회할 데이터베이스에서 확장을 생성합니다.

```conf
# postgresql.conf
shared_preload_libraries = 'pg_stat_statements'   # 이미 다른 값이 있으면 쉼표로 추가
pg_stat_statements.max = 5000                     # 추적할 서로 다른 쿼리 항목 수(기본값 5000)
pg_stat_statements.track = top                    # top: 최상위 쿼리만, all: 함수 안의 중첩 쿼리 포함
pg_stat_statements.track_utility = on             # DDL·COPY 같은 유틸리티 명령도 추적
pg_stat_statements.track_planning = off           # 계획 시간 추적(켜면 비용이 늘 수 있어 기본 off)
```

```sql
-- 재시작 후, 조회할 데이터베이스에서 한 번만 실행
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

-- 로드 여부와 설정 확인
SHOW shared_preload_libraries;
SELECT name, setting FROM pg_settings WHERE name LIKE 'pg_stat_statements.%';
```

`track_planning`은 기본이 꺼져 있습니다. 공식 문서는 이 옵션이 같은 쿼리를 매우 많은 동시 접속에서 실행하는 경우 성능 저하를 일으킬 수 있다고 경고합니다. 그래서 먼저 끄고 시작해 실행 시간 위주로 보다가, 계획 시간이 의심될 때 비운영 환경에서 켜 보는 순서를 권합니다. 또 `compute_query_id` 설정이 `auto`(기본값)이면 확장이 로드되어 있을 때 `queryid`가 계산됩니다. 확장 로드 여부를 확인하는 `SHOW` 문이 비어 있으면 설정이 반영되지 않은 것입니다.

설치 직후에는 뷰가 비어 있습니다. 통계는 설정 이후 실행된 쿼리부터 쌓이므로, "내일 아침 출근 시간대를 보고 싶다"면 하루 전에 미리 켜 두는 계획이 필요합니다.

## 핵심 컬럼 읽기: 시간·호출·행·블록

가장 기본이 되는 조회는 총 실행 시간 상위 쿼리입니다. 아래 쿼리는 PostgreSQL 13 이상에서 동작하는 컬럼 이름(`total_exec_time`, `mean_exec_time`)을 사용합니다. 12 이하 버전은 `total_time`, `mean_time`이라는 이름이므로 사용 중인 버전의 문서를 확인합니다.

```sql
SELECT queryid,
       calls,
       round(total_exec_time::numeric, 1)  AS total_ms,
       round(mean_exec_time::numeric, 2)   AS mean_ms,
       round(stddev_exec_time::numeric, 2) AS stddev_ms,
       rows,
       left(regexp_replace(query, '\s+', ' ', 'g'), 100) AS query_head
FROM pg_stat_statements
ORDER BY total_exec_time DESC
LIMIT 10;
```

다음은 이 쿼리가 낼 수 있는 모양을 보여 주는 **설명용 예시 출력**입니다(실제 측정값이 아닙니다).

```text
      queryid       | calls  | total_ms  | mean_ms | stddev_ms |  rows   | query_head
--------------------+--------+-----------+---------+-----------+---------+-----------------------------------------
  1827364510293847  | 920000 | 1840000.0 |    2.00 |      0.40 |  920000 | SELECT * FROM orders WHERE user_id = $1
 -4402918374651029  |    120 |  960000.0 | 8000.00 |   1500.00 | 4800000 | SELECT ... FROM orders o JOIN items i ...
```

이 예시는 첫 줄이 "한 번은 2ms로 빠르지만 총 시간은 가장 큰 쿼리", 둘째 줄이 "한 번에 8초씩 걸리는 쿼리"입니다. 어느 쪽을 먼저 고칠지는 사용자 체감과 서버 부하 중 무엇이 문제인지에 따라 달라집니다.

각 컬럼의 해석을 표로 정리합니다.

| 컬럼 | 의미 | 읽는 법 |
|---|---|---|
| `calls` | 실행 횟수 | 호출 빈도. 애플리케이션 루프(N+1)의 단서 |
| `total_exec_time` | 실행 시간 합계(ms) | 서버 시간을 가장 많이 쓰는 쿼리 순위의 기준 |
| `mean_exec_time` | 평균 실행 시간(ms) | 한 번의 비용. 사용자 체감 지연의 근사치 |
| `stddev_exec_time` | 실행 시간 표준편차 | 값이 평균에 비해 크면 조건·캐시·락에 따라 편차가 큼 |
| `rows` | 반환·영향 행 수 합계 | `rows / calls`로 한 번에 몇 행을 돌려주는지 계산 |
| `shared_blks_hit/read` | 버퍼 캐시 적중·읽기 블록 | 호출당 읽은 블록 수로 비효율적인 스캔 의심 |
| `temp_blks_read/written` | 임시 파일 블록 | 정렬·해시가 `work_mem`을 넘어 디스크를 썼는지 단서 |
| `wal_bytes` | 생성한 WAL 바이트 | 쓰기 부하가 큰 쿼리 식별 |

앞서 기반 기술의 정규화 때문에 `query` 컬럼에는 `$1` 같은 자리 표시자만 보입니다. 어떤 값으로 실행했는지는 알 수 없다는 뜻이므로, 값에 따라 느려지는 쿼리(데이터 분포가 한쪽으로 치우친 경우)는 `EXPLAIN`을 돌릴 때 대표 값을 직접 골라야 합니다.

## 정렬 기준에 따라 보이는 것이 다르다

같은 뷰도 정렬 기준을 바꾸면 다른 문제가 보입니다. 하나의 순위만 보고 결론 내리지 않도록, 목적별 질의를 나눠 둡니다.

```sql
-- 1) 서버 시간을 가장 많이 쓰는 쿼리: 용량·부하 관점
SELECT queryid, calls, total_exec_time, mean_exec_time
FROM pg_stat_statements ORDER BY total_exec_time DESC LIMIT 10;

-- 2) 한 번이 느린 쿼리: 사용자 체감 관점 (표본이 너무 적은 항목 제외)
SELECT queryid, calls, mean_exec_time, max_exec_time
FROM pg_stat_statements WHERE calls >= 20
ORDER BY mean_exec_time DESC LIMIT 10;

-- 3) 가장 자주 호출되는 쿼리: N+1·캐시 후보
SELECT queryid, calls, mean_exec_time
FROM pg_stat_statements ORDER BY calls DESC LIMIT 10;

-- 4) 호출당 읽은 블록이 많은 쿼리: 비효율 스캔 후보
SELECT queryid, calls,
       (shared_blks_hit + shared_blks_read)::numeric / calls AS blks_per_call
FROM pg_stat_statements WHERE calls >= 20
ORDER BY blks_per_call DESC LIMIT 10;
```

| 정렬 기준 | 주로 찾는 문제 | 주의할 점 |
|---|---|---|
| `total_exec_time` | 전체 부하 상위 쿼리 | 호출이 많은 쿼리가 항상 위로 올라옴 |
| `mean_exec_time` | 한 번이 느린 쿼리 | 호출 1~2회짜리 배치·관리 쿼리가 섞임 |
| `calls` | 과도한 반복 호출 | 정상적인 헬스 체크 쿼리가 상위에 올 수 있음 |
| 호출당 블록 수 | 비효율적인 스캔 | 대량 집계 쿼리는 원래 많이 읽음 |

## 업무 예시: 주문 목록이 퇴근 시간대에 느려지는 사례

아래는 가상의 시나리오입니다. 이커머스 운영 DB에서 "주문 목록 화면이 저녁에 느려진다"는 문의가 들어왔다고 가정합니다. 이 글에서 실제로 운영해 본 경험을 말하는 것은 아니며, 진단 순서를 보이기 위한 예시입니다.

1. **순위 확인**: 위 쿼리로 `total_exec_time` 상위 10개를 뽑습니다. 상위 1위가 주문 목록 조회이고 평균은 2ms지만 호출이 90만 건이라면, 한 번을 줄이는 것보다 호출 횟수·캐시를 먼저 의심합니다.
2. **원인 범주 분리**: 호출당 블록 수를 계산해 봅니다. 값이 매우 크다면 필요한 행보다 훨씬 많은 행을 읽는 것입니다.
3. **실행 계획 확인**: 대표 값을 골라 `EXPLAIN (ANALYZE, BUFFERS)`로 확인합니다. 인덱스 없는 순차 스캔이 보이면 인덱스 후보를 설계합니다. 이때 운영 테이블에 직접 `ANALYZE` 옵션으로 쓰기 쿼리를 돌리지 않도록 주의합니다. `ANALYZE`는 쿼리를 실제로 실행하기 때문입니다.
4. **변경과 재측정**: 인덱스를 추가한 뒤 구간 차분(아래 절)으로 같은 `queryid`의 `mean_exec_time`과 `blks_per_call`이 바뀌었는지 비교합니다.

```sql
-- 대표 값으로 계획 확인 (읽기 전용 SELECT에서만 ANALYZE 사용)
EXPLAIN (ANALYZE, BUFFERS)
SELECT * FROM orders WHERE user_id = 101 ORDER BY created_at DESC LIMIT 20;
```

## 버퍼·임시 파일·WAL로 원인 범주 나누기

순위가 나오면 다음 질문은 "시간이 CPU 계산인가, 읽기인가, 쓰기인가"입니다. 아래 쿼리는 호출당 지표로 원인 가설을 세우는 출발점입니다.

```sql
SELECT queryid, calls,
       round(total_exec_time::numeric / calls, 2)                       AS ms_per_call,
       round((shared_blks_read)::numeric / calls, 1)                    AS read_blks_per_call,
       round(100.0 * shared_blks_hit
             / nullif(shared_blks_hit + shared_blks_read, 0), 1)        AS hit_pct,
       round(temp_blks_written::numeric / calls, 1)                     AS temp_blks_w_per_call,
       round(wal_bytes::numeric / calls, 0)                             AS wal_bytes_per_call
FROM pg_stat_statements
WHERE calls >= 20
ORDER BY total_exec_time DESC
LIMIT 10;
```

| 관찰된 패턴 | 가설 | 다음 확인 |
|---|---|---|
| `read_blks_per_call`이 크고 hit 비율이 낮음 | 큰 범위 스캔, 캐시에 없는 데이터 접근 | `EXPLAIN (BUFFERS)`에서 스캔 방식, 인덱스 조건 |
| `temp_blks_written`이 0이 아님 | 정렬·해시 작업이 `work_mem` 초과 | 정렬 컬럼 인덱스, `work_mem` 조정 검토 |
| `wal_bytes_per_call`이 큼 | 대량 UPDATE·INSERT, 인덱스 많은 테이블 | 쓰기 배치 크기, 불필요한 인덱스 |
| 시간은 큰데 블록·임시 파일이 모두 작음 | CPU 계산, 락 대기, 클라이언트 지연 | `pg_stat_activity`의 대기 이벤트, 락 조회 |

마지막 줄이 중요합니다. 시간 합계는 큰데 읽기·쓰기 지표가 작다면 **락이나 클라이언트 측 지연으로 기다린 시간**이 섞였을 가능성이 있습니다. 이 확장은 대기 이벤트를 쿼리별로 기록하지 않으므로, 그 시점에 `pg_stat_activity`의 `wait_event`를 함께 봐야 합니다.

## 스냅샷 차분으로 구간 분석하기

앞서 기반 기술에서 본 누적 카운터를 구간으로 바꾸려면, 주기적으로 값을 저장하고 두 시점을 빼면 됩니다. 아래는 별도의 진단용 스키마에 스냅샷 테이블을 만드는 간단한 예입니다. 스냅샷 보관은 운영 정책에 맞는 주기와 보관 기간을 정해 적용하며, 이 글에서 권장 주기를 측정한 것은 아닙니다.

```sql
CREATE SCHEMA IF NOT EXISTS diag;

CREATE TABLE IF NOT EXISTS diag.pgss_snapshot AS
SELECT now() AS captured_at, userid, dbid, queryid, calls,
       total_exec_time, rows, shared_blks_hit, shared_blks_read, temp_blks_written
FROM pg_stat_statements WHERE false;

-- 주기적으로(예: 스케줄러가) 실행
INSERT INTO diag.pgss_snapshot
SELECT now(), userid, dbid, queryid, calls,
       total_exec_time, rows, shared_blks_hit, shared_blks_read, temp_blks_written
FROM pg_stat_statements;
```

```sql
-- 두 시점(a: 시작, b: 끝) 사이의 변화량 상위 쿼리
WITH a AS (SELECT * FROM diag.pgss_snapshot WHERE captured_at = :'t_start'),
     b AS (SELECT * FROM diag.pgss_snapshot WHERE captured_at = :'t_end')
SELECT b.queryid,
       b.calls - coalesce(a.calls, 0)                                     AS d_calls,
       round((b.total_exec_time - coalesce(a.total_exec_time, 0))::numeric, 1) AS d_total_ms,
       round(((b.total_exec_time - coalesce(a.total_exec_time, 0))
              / nullif(b.calls - coalesce(a.calls, 0), 0))::numeric, 2)   AS d_mean_ms
FROM b LEFT JOIN a USING (userid, dbid, queryid)
WHERE b.calls > coalesce(a.calls, 0)
ORDER BY d_total_ms DESC
LIMIT 10;
```

차분 쿼리에서는 두 가지를 조심합니다. 첫째, 두 스냅샷 사이에 `pg_stat_statements_reset()`을 호출했거나 서버가 재시작되면 끝 시점 값이 시작 시점보다 작아져 음수 차분이 나옵니다. 위 쿼리는 `b.calls > a.calls`인 행만 남겨 이 경우를 걸러냅니다. 둘째, 항목 수가 `max`를 넘어 오래된 항목이 제거(deallocation)되면 일부 쿼리가 비어 보일 수 있으므로 아래 「통계 초기화·제거와 보관」 절의 `pg_stat_statements_info`로 제거 횟수를 함께 봅니다.

## 통계 초기화·제거와 보관

통계는 `pg_stat_statements_reset()`으로 비울 수 있고, 공식 문서 기준으로 사용자·데이터베이스·`queryid`를 인수로 줘서 일부 항목만 초기화하는 형태도 지원합니다. 튜닝을 마친 뒤 "새 기준선"을 만들려는 경우에 쓰지만, 초기화는 되돌릴 수 없고 다른 사람이 보던 비교 기준도 함께 사라집니다. 초기화 전에는 위의 스냅샷 테이블에 한 번 저장해 두는 습관이 안전합니다.

```sql
-- 제거(deallocation) 횟수와 마지막 초기화 시각 확인 (PostgreSQL 14+)
SELECT dealloc, stats_reset FROM pg_stat_statements_info;

-- 특정 queryid 하나만 초기화 (userid, dbid, queryid 순; 0은 전체)
SELECT pg_stat_statements_reset(0, 0, 1827364510293847);
```

`dealloc` 값이 계속 늘어난다면 서로 다른 쿼리 모양이 `pg_stat_statements.max`보다 많다는 뜻입니다. 이때는 오래 쓰이지 않은 항목이 밀려나므로 순위 분석의 신뢰가 떨어집니다. `max`를 늘리면 공유 메모리 사용량이 함께 늘어나므로, 항목 수와 메모리 사이의 균형을 보고 조정합니다. 한편 ORM이 `IN (...)` 목록 길이를 매번 다르게 만들면 목록 길이마다 다른 항목이 생길 수 있습니다. 이런 경우는 쿼리 생성 방식을 고치는 것이 근본 해결입니다.

## 한계와 오해: 이 도구가 알려 주지 않는 것

첫째, 바인드 파라미터 값이 없습니다. 정규화된 쿼리만 보이므로 특정 값에서만 느린 사례는 로그(`auto_explain`, `log_min_duration_statement`)나 애플리케이션 로그와 함께 봐야 합니다. 둘째, 실행 계획 자체가 저장되지 않습니다. 계획이 바뀐 시점(plan flip)을 확인하려면 `auto_explain`이나 별도 수집 도구가 필요합니다. 셋째, 쿼리별 대기 이벤트가 없습니다. 넷째, 쿼리 텍스트에는 민감한 문자열이 남을 수 있습니다. 상수는 정규화로 지워지지만 컬럼 이름·테이블 이름·주석 형태로 업무 정보가 드러날 수 있어, 조회 권한을 제한합니다. 다른 사용자의 쿼리 텍스트는 일반 사용자에게는 가려지며, 모니터링 계정에는 `pg_read_all_stats` 역할을 부여하는 방식이 공식 문서에 설명되어 있습니다.

```sql
-- 모니터링 전용 계정에 통계 조회 권한 부여
GRANT pg_read_all_stats TO monitoring_user;
```

다섯째, `track_utility`가 켜져 있으면 DDL·`COPY` 등 유틸리티 명령도 항목에 포함됩니다. 이는 마이그레이션 구간을 추적할 때 유용하지만, 순위에 섞여 해석을 방해할 수 있으므로 필터링 기준을 정해 둡니다.

## 다른 진단 수단과 비교하기

| 수단 | 보여 주는 것 | 강점 | 한계 |
|---|---|---|---|
| `pg_stat_statements` | 쿼리 모양별 누적 통계 | 전체 순위, 호출 빈도, 블록·WAL 지표 | 값·계획·대기 이벤트 없음 |
| `pg_stat_activity` | 현재 실행 중인 세션 | 대기 이벤트, 현재 쿼리, 트랜잭션 나이 | 지나간 쿼리는 사라짐 |
| 느린 쿼리 로그 | 임계값을 넘은 개별 실행 | 실제 값, 시각, 세션 정보 | 빠르지만 자주 도는 쿼리를 놓침 |
| `auto_explain` | 느린 실행의 실제 계획 | 계획 변경 추적 | 로그 용량, 추가 비용 |
| `EXPLAIN (ANALYZE, BUFFERS)` | 한 쿼리의 상세 계획 | 원인 확인 | 대표 값 선택 필요, 쓰기 쿼리는 실제 실행됨 |

이 표에서 보듯 `pg_stat_statements`는 "어디를 볼지" 정하는 첫 단계입니다. 이후는 `EXPLAIN`이 이어받습니다. 이 글의 앞선 PostgreSQL 글인 인덱스 비대나 SKIP LOCKED 작업 큐를 다룬 글에서처럼, 상위 쿼리가 확인되면 인덱스·락·VACUUM 같은 개별 주제로 내려가 점검합니다.

## 같은 쿼리가 둘로 나뉘거나 다른 쿼리가 하나로 묶이는 경우

앞서 기반 기술에서 본 정규화는 "값만 다르면 같은 항목"이라는 단순한 규칙처럼 보이지만, 실제로는 몇 가지 조건에 따라 항목이 나뉘거나 합쳐집니다. 공식 문서 기준으로 항목은 데이터베이스, 사용자, 그리고 쿼리 식별자(`queryid`)의 조합으로 구분됩니다. 그래서 같은 SQL 문장이라도 `app_user`가 실행한 것과 `batch_user`가 실행한 것은 별개 행입니다. 서비스 계정이 하나뿐이라면 문제가 없지만, 계정을 기능별로 나눈 환경에서는 "같은 쿼리의 전체 부하"를 보려면 `queryid`로 한 번 더 합계를 내야 합니다.

```sql
-- 사용자·DB가 나뉜 항목을 queryid 기준으로 합산
SELECT queryid,
       sum(calls)                         AS calls,
       round(sum(total_exec_time)::numeric, 1) AS total_ms,
       count(*)                           AS entry_cnt
FROM pg_stat_statements
GROUP BY queryid
ORDER BY total_ms DESC
LIMIT 10;
```

또 `queryid`는 쿼리 트리에서 계산되므로, 테이블이 참조하는 객체 식별자(OID)가 달라지면 다른 값이 될 수 있습니다. 같은 이름의 테이블을 삭제 후 다시 만들거나, 다른 서버로 복제본을 만들었을 때 값이 일치한다고 가정하면 안 됩니다. 이 때문에 서로 다른 서버의 `queryid`를 직접 대조하기보다 정규화된 `query` 문자열과 함께 비교하는 것이 안전합니다. 공식 문서도 `queryid`가 PostgreSQL 주 버전이 바뀌면 달라질 수 있어 서로 다른 버전 사이에서 비교하지 말라고 안내합니다.

반대로 서로 다른 의도의 쿼리가 하나로 보이는 경우도 있습니다. ORM이 만든 쿼리는 같은 모양이어도 호출하는 화면이 다를 수 있습니다. 이럴 때는 SQL 주석에 호출 위치를 태그로 넣는 방법(`/* orders-list */`)을 쓰는 팀이 있지만, 주석은 정규화 과정에서 제거되어 `queryid`에는 반영되지 않는다는 점을 확인해야 합니다. 호출 위치별 구분이 필요하면 `application_name`을 `pg_stat_activity`에서 함께 보거나 애플리케이션 계측 도구의 트레이스와 `queryid`를 연결하는 방법을 별도로 설계합니다.

## 정기 리뷰 절차: 한 번 보고 끝내지 않기

성능 진단은 장애 때만 하는 일이 아니라, 변화를 기록해 두면 다음 장애에서 기준선이 됩니다. 아래는 팀이 정할 수 있는 최소한의 주간 리뷰 절차 예시이며, 특정 조직의 운영 경험을 서술한 것이 아닙니다.

1. 매주 같은 시각에 스냅샷 두 개(주 시작·주 끝)를 비교해 `d_total_ms` 상위 10개를 기록합니다.
2. 전주 상위 목록과 비교해 새로 올라온 쿼리, 순위가 크게 오른 쿼리를 표시합니다.
3. 배포 이력과 대조합니다. 순위 변화가 특정 배포 직후에 시작되었다면 코드 변경이 원인일 가능성이 높습니다.
4. 상위 쿼리마다 소유 팀과 처리 방침(인덱스 추가, 쿼리 수정, 캐시 도입, 허용)을 한 줄로 남깁니다.
5. 처리한 쿼리는 다음 주 같은 `queryid`로 효과를 확인하고, 효과가 없으면 가설을 폐기합니다.

이런 기록은 "왜 이 인덱스가 있는지", "왜 이 쿼리는 그대로 두었는지"를 나중에 설명하는 근거가 됩니다. 인덱스는 읽기를 빠르게 하지만 쓰기 비용과 저장 공간을 늘리므로, 효과를 확인하지 않은 채 쌓인 인덱스는 이후 `wal_bytes`와 VACUUM 부담으로 되돌아올 수 있습니다.

## 쿼리 개선 후 효과를 판정하는 법

개선 효과는 "느낌"이 아니라 **같은 조건의 두 구간**을 비교해야 합니다. 예를 들어 인덱스를 추가한 날 아침과 저녁의 트래픽이 다르면 평균 시간이 달라 보일 수 있습니다. 따라서 `d_calls`가 비슷한 구간, 같은 요일·시간대를 고르고 호출당 지표(`d_mean_ms`, 호출당 블록 수)를 비교합니다. 호출 수가 크게 다르면 총 시간이 아니라 호출당 값으로 비교해야 공정합니다.

| 비교 지표 | 개선 판정에 쓰는 법 | 주의할 점 |
|---|---|---|
| 호출당 평균 시간 | 변경 전후 구간의 `d_mean_ms` 비교 | 캐시 상태가 다르면 첫 구간에 불리할 수 있음 |
| 호출당 읽은 블록 | 계획 개선(인덱스 사용)의 직접 증거 | 데이터 양 증가 때문에 늘 수도 있음 |
| `stddev_exec_time` | 편차 감소는 안정성 개선의 단서 | 구간 차분에서는 직접 계산할 수 없어 누적값 추세만 참고 |
| 총 실행 시간 | 서버 부하 감소 확인 | 호출 수가 줄어 생긴 효과와 섞임 |

효과가 없을 때도 가치가 있는 정보입니다. 예컨대 인덱스를 추가했는데 호출당 블록 수가 그대로라면, 옵티마이저가 그 인덱스를 선택하지 않았거나 조건이 인덱스를 못 타는 형태라는 뜻입니다. 이때는 `EXPLAIN`으로 돌아가 통계 정보(`ANALYZE` 최신 여부)와 조건식의 형태를 확인합니다.

## 다른 DBMS와의 개념 대응

취업 준비생이나 다른 DB를 쓰던 분이 이 도구를 이해할 때 도움이 되도록, 비슷한 역할을 하는 기능의 위치만 짚어 둡니다. 제품마다 수집 단위와 지표 정의가 다르므로 같은 컬럼이 있다고 가정하지 않습니다.

| 제품 | 비슷한 역할의 기능 | 차이 |
|---|---|---|
| PostgreSQL | `pg_stat_statements` 확장 | 확장 설치와 재시작 필요, 쿼리 모양별 누적 |
| Oracle | AWR 보고서의 SQL 통계, V$SQL | SQL ID 단위, 라이선스·팩 조건 확인 필요 |
| MySQL | Performance Schema의 문장 요약 테이블 | 다이제스트(digest) 단위 정규화 |
| Tibero | 해당 제품 문서의 성능 뷰 | 제품·버전 문서를 기준으로 확인 |

서로 다른 DBMS를 함께 운영하는 팀은 도구 이름보다 "정규화 단위, 누적 여부, 초기화 방식, 대기 이벤트 포함 여부"를 기준으로 표준 절차를 만들어 두면 이전이 쉽습니다.

## 대기 이벤트는 pg_stat_activity로 보완하기

시간 합계는 큰데 블록·임시 파일 지표가 작았던 경우를 앞에서 짚었습니다. 이때는 지금 실행 중인 세션이 무엇을 기다리는지 `pg_stat_activity`에서 확인합니다. 이 뷰는 현재 시점의 스냅샷이므로, 문제가 재현되는 동안 몇 차례 반복해서 조회해야 패턴이 보입니다. 한 번의 조회로 결론을 내리면 우연히 비어 있던 순간을 근거로 삼는 실수를 하게 됩니다.

```sql
SELECT pid, state, wait_event_type, wait_event,
       now() - xact_start  AS xact_age,
       now() - query_start AS query_age,
       left(query, 80)     AS query_head
FROM pg_stat_activity
WHERE state <> 'idle' AND pid <> pg_backend_pid()
ORDER BY query_start;
```

여기서 `wait_event_type`이 `Lock`인 세션이 여럿이라면 순위 상위 쿼리의 느림은 쿼리 자체가 아니라 다른 트랜잭션이 잡은 락 때문일 수 있습니다. 이 경우 `pg_stat_statements`의 순위를 근거로 인덱스를 추가해도 효과가 없습니다. 두 도구를 함께 쓰면 "무엇이 느린가"(통계)와 "지금 무엇을 기다리는가"(활동)를 나누어 진단할 수 있습니다. 쿼리가 끝난 뒤에도 남는 기록이 필요하다면 느린 쿼리 로그에 락 대기 로깅(`log_lock_waits`)을 켜는 방법을 공식 문서에서 확인해 검토합니다.

## 적용 체크리스트

- 확장을 켜기 전: 재시작 가능 시간대 확보, `shared_preload_libraries` 기존 값 확인, 비운영 환경에서 먼저 켜 보기
- 켠 직후: `SHOW shared_preload_libraries`와 `CREATE EXTENSION` 결과 확인, 뷰에 행이 쌓이는지 확인
- 조회 권한: 모니터링 계정에 `pg_read_all_stats` 부여, 일반 사용자 조회 범위 점검
- 정기 점검: 스냅샷 저장, `dealloc` 증가 여부, 상위 10개 쿼리 변화 기록
- 변경 후: 같은 `queryid`의 `mean_exec_time`, 호출당 블록 수를 변경 전과 비교

## 한계와 적용 기준 Q&A

### Q. `total_exec_time`이 가장 큰 쿼리를 고치면 가장 큰 효과가 나나요?

A. 항상 그렇지는 않습니다. 총 시간이 큰 이유가 호출 횟수라면 쿼리 자체보다 호출 패턴(N+1, 캐시 부재)을 고쳐야 합니다. 또 백그라운드 배치가 큰 비중을 차지해도 사용자 체감과는 무관할 수 있으므로, 사용자 요청 경로의 쿼리와 구분해서 봅니다.

### Q. 항목이 갑자기 사라지거나 `calls`가 줄었습니다. 왜 그런가요?

A. 초기화(`pg_stat_statements_reset`), 서버 재시작(설정에 따라 파일 저장·복원이 되기도 합니다), 항목 수 초과로 인한 제거가 대표 원인입니다. 어느 경우인지 `pg_stat_statements_info`와 서버 로그로 확인하고, 차분 쿼리는 감소를 걸러내도록 작성합니다.

### Q. 계획 시간까지 보려면 항상 `track_planning`을 켜야 하나요?

A. 아닙니다. 실행 시간이 대부분인 워크로드에서는 꺼 두고 시작하는 것이 안전합니다. 쿼리가 매우 복잡하거나 파티션이 많아 계획이 오래 걸린다는 단서가 있을 때, 비운영 환경에서 켜고 영향을 확인한 뒤 결정합니다.

### Q. 이 글의 쿼리를 그대로 운영에 붙여도 되나요?

A. 컬럼 이름은 PostgreSQL 버전에 따라 다릅니다(13에서 `total_time`이 `total_exec_time`으로, 17에서 일부 블록 시간 컬럼 이름이 변경됨). 사용 중인 버전의 공식 문서로 컬럼을 확인하고, 조회 쿼리를 비운영 환경에서 먼저 돌린 뒤 적용합니다. 예시 출력의 숫자는 설명용이며 실제 측정 결과가 아닙니다.

### Q. 다른 DBMS에도 비슷한 도구가 있나요?

A. 있습니다. Oracle의 AWR·ASH(앞선 글에서 다룬 DB Time 기반 진단), MySQL의 Performance Schema 요약 테이블이 비슷한 역할을 하지만, 수집 단위와 지표가 달라 컬럼을 일대일로 대응시키면 안 됩니다. 각 제품의 문서를 기준으로 사용합니다.

<h3 class="references-heading">참고 자료</h3>

- [PostgreSQL 공식 문서: pg_stat_statements](https://www.postgresql.org/docs/current/pgstatstatements.html)
- [PostgreSQL 공식 문서: Using EXPLAIN](https://www.postgresql.org/docs/current/using-explain.html)
- [PostgreSQL 공식 문서: The Cumulative Statistics System](https://www.postgresql.org/docs/current/monitoring-stats.html)
- [PostgreSQL 공식 문서: auto_explain](https://www.postgresql.org/docs/current/auto-explain.html)
- [PostgreSQL 공식 문서: Resource Consumption (shared_buffers, work_mem)](https://www.postgresql.org/docs/current/runtime-config-resource.html)
- [PostgreSQL 공식 문서: Predefined Roles (pg_read_all_stats)](https://www.postgresql.org/docs/current/predefined-roles.html)
- [PostgreSQL 공식 문서: Error Reporting and Logging (log_min_duration_statement, log_lock_waits)](https://www.postgresql.org/docs/current/runtime-config-logging.html)
