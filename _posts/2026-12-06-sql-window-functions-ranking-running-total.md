---
layout: post
title: "SQL 윈도우 함수 입문: 행을 줄이지 않고 순위·누적·이전 행 비교를 계산하는 법"
categories: [DBA]
tags: [dba, sql, window-function, row-number, rank, lag, lead, running-total, postgresql, analytic-function]
description: "윈도우 함수가 GROUP BY 집계와 무엇이 다른지, OVER 절의 PARTITION BY·ORDER BY·프레임이 어떻게 동작하는지부터 ROW_NUMBER·RANK·DENSE_RANK, 그룹별 상위 N건, 누적 합계와 이동 평균, LAG·LEAD, 연속 구간 찾기, 실행 계획과 DBMS별 차이까지 실행 가능한 SQL과 함께 설명합니다."
---

## 먼저 답하기

### Q. 윈도우 함수는 무엇이고, 어떤 문제를 풀어 주나요?

A. **윈도우 함수(Window Function)**는 "각 행은 그대로 두고, 그 행 주변의 행 묶음(윈도우)을 보고 계산한 값을 옆 컬럼으로 붙여 주는" SQL 함수입니다. Oracle에서는 같은 개념을 **분석 함수(Analytic Function)**라고 부릅니다. 지역별 매출 순위, 날짜순 누적 합계, 직전 주문과의 금액 차이처럼 "행 하나의 값"과 "그 행이 속한 묶음의 정보"를 한 줄에서 함께 보여 주어야 하는 요구가 대표적입니다. 이런 요구를 윈도우 함수 없이 풀면 자기 조인(self join)이나 상관 서브쿼리를 겹겹이 써야 하고, 쿼리는 길어지며 같은 테이블을 여러 번 읽게 되기 쉽습니다.

### Q. `GROUP BY`로 집계하는 것과 무엇이 다른가요?

A. 가장 큰 차이는 **결과 행의 수**입니다. `GROUP BY`는 묶음마다 행 하나만 남기므로 원래 행의 세부 정보가 사라집니다. 윈도우 함수는 입력 행 수와 출력 행 수가 같습니다. 그래서 "각 주문 행과 그 주문이 속한 고객의 평균 주문 금액"을 한 줄에 나란히 놓을 수 있습니다. 반대로 요약 표 자체가 목적이라면 `GROUP BY`가 더 단순하고 빠릅니다.

### Q. 운영 DB에서 그냥 써도 안전한가요?

A. 문법 자체는 안전한 읽기 쿼리지만 **비용은 공짜가 아닙니다**. 윈도우 함수는 보통 `PARTITION BY`와 `ORDER BY` 기준으로 행을 정렬해야 하므로, 대량 테이블에서는 정렬 비용과 임시 공간(메모리·디스크)을 쓸 수 있습니다. 이 글에서는 실행 계획에서 어디를 보아야 하는지, 인덱스로 정렬을 줄일 수 있는 경우와 그렇지 않은 경우를 구분해 설명합니다. 이 글의 쿼리는 작은 예제 데이터로 의미를 설명하기 위한 것이며, 운영에 적용하기 전에는 반드시 개발·검증 환경에서 실행 계획과 실행 시간을 직접 확인해야 합니다.

## 먼저 알아둘 기반 기술

이 절은 본문의 「OVER 절 해부」「순위 함수」「누적 합계와 이동 평균」「실행 계획과 성능」을 이해하는 데 필요한 사전 개념을 가장 밑바닥부터 쌓습니다. 테이블과 행 집합의 성질에서 출발해, `GROUP BY` 집계가 행을 줄이는 방식, 정렬과 동순위(tie)의 의미, SQL이 문장을 처리하는 논리적 순서, 마지막으로 정렬 비용과 실행 계획 순서로 이어집니다. 끝의 연결 지도 표에서 각 개념이 본문 어느 절로 이어지는지 확인할 수 있습니다.

### 테이블은 순서 없는 행의 집합이다

관계형 데이터베이스(Relational Database)의 테이블은 엑셀 시트와 닮았지만 결정적으로 다른 점이 하나 있습니다. 엑셀은 위에서 몇 번째 줄인지가 의미를 가지지만, 테이블의 행은 **집합(set)**이라서 `ORDER BY`를 쓰지 않으면 어떤 순서로 돌려줄지 보장하지 않습니다. 같은 쿼리를 두 번 실행했는데 순서가 바뀌어도 DBMS는 규칙을 어긴 것이 아닙니다. 데이터 파일에 저장된 위치, 사용된 인덱스, 병렬 실행 여부에 따라 우연히 정렬된 것처럼 보일 뿐입니다.

이 성질을 모르면 "어제 번호가 순서대로 나왔는데 오늘은 왜 섞였죠?" 같은 혼란이 생기고, 윈도우 함수의 `ORDER BY`가 왜 반드시 필요한지도 이해하기 어렵습니다. 순위·누적·이전 행처럼 "순서에 의존하는 계산"은 순서를 명시적으로 정해 주어야만 결과가 결정됩니다. 이 개념은 아래 「OVER 절 해부: PARTITION BY·ORDER BY·프레임」 절에서 `OVER (ORDER BY ...)`가 필수에 가까운 이유로, 「LAG·LEAD로 이전·다음 행 비교하기」 절에서 "이전 행"의 정의로 다시 쓰입니다.

### GROUP BY 집계는 행을 줄인다

집계 함수(aggregate function)는 여러 행을 받아 값 하나를 돌려주는 함수입니다. `SUM`, `AVG`, `COUNT`, `MIN`, `MAX`가 대표적이고, `GROUP BY`와 함께 쓰면 묶음마다 값 하나를 만듭니다. 반 학생 점수 표에서 반별 평균을 구하는 상황을 떠올리면 됩니다. 학생 30명이 반 1개의 평균 한 줄로 요약되고, 학생 개개인의 이름과 점수는 결과에서 사라집니다.

```sql
-- 지역별 합계: 행이 지역 수만큼으로 줄어든다
SELECT region, SUM(amount) AS region_total
FROM   sales
GROUP  BY region;
```

그런데 "각 주문이 지역 합계에서 몇 퍼센트를 차지하는가"를 알려면 주문 행과 지역 합계가 한 줄에 있어야 합니다. `GROUP BY`만으로는 불가능해서 서브쿼리로 합계를 구한 뒤 원본에 다시 조인해야 합니다. 이 불편함이 윈도우 함수가 등장한 이유이며, 아래 「윈도우 함수란 무엇이고 왜 필요한가」 절에서 두 방식을 나란히 비교합니다.

### 정렬과 동순위: 같은 값이 여러 개일 때

`ORDER BY amount DESC`로 정렬하면 큰 금액이 위로 올라옵니다. 그런데 500이 두 건이면 둘 중 누가 먼저일까요? 값이 같은 행들을 **동순위(tie, peer)**라고 부릅니다. SQL은 동순위 사이의 순서를 보장하지 않으므로, 같은 쿼리가 실행할 때마다 다른 순서를 낼 수 있습니다. 올림픽 시상에서 공동 은메달이 두 명이면 다음 선수가 동메달인지 4위인지 규칙이 필요한 것과 같은 문제입니다.

이 개념은 아래 「순위 함수: ROW_NUMBER·RANK·DENSE_RANK」 절의 핵심입니다. 세 함수의 차이가 바로 동순위를 처리하는 방식의 차이이기 때문입니다. 또한 「누적 합계와 이동 평균」 절에서 기본 프레임이 동순위 행을 한꺼번에 포함하는 현상도 같은 뿌리에서 나옵니다.

### SQL의 논리적 처리 순서: 윈도우 함수는 언제 계산되는가

우리가 쓰는 순서는 `SELECT ... FROM ... WHERE ...`이지만, DBMS가 논리적으로 처리하는 순서는 `FROM`(테이블과 조인) → `WHERE`(행 필터) → `GROUP BY`(묶기) → `HAVING`(묶음 필터) → `SELECT`(컬럼과 식 계산) → `ORDER BY`(최종 정렬) → 결과 행 제한(`LIMIT` 등)에 가깝습니다. 윈도우 함수는 `SELECT` 단계에서, 즉 `WHERE`와 `GROUP BY`와 `HAVING`이 끝난 **뒤에** 계산됩니다.

이 순서를 모르면 `WHERE ROW_NUMBER() OVER (...) <= 3`처럼 쓰고 오류를 만나는 이유를 이해할 수 없습니다. `WHERE`가 처리될 때는 아직 윈도우 함수 값이 존재하지 않기 때문입니다. 이 사실은 아래 「그룹별 상위 N건 뽑기」 절에서 서브쿼리나 CTE로 한 번 감싸는 패턴이 필수인 이유로 이어지고, 「자주 하는 실수」 절에서도 다시 등장합니다.

### 정렬 비용과 실행 계획: DBMS가 실제로 하는 일

**실행 계획(execution plan)**은 DBMS가 쿼리를 어떤 순서와 방법으로 실행할지 정한 설계도입니다. PostgreSQL에서는 `EXPLAIN`, Oracle에서는 `EXPLAIN PLAN`이나 `DBMS_XPLAN`, MySQL에서는 `EXPLAIN`으로 확인합니다. 정렬은 행 수가 늘수록 비싸지는 연산으로, 메모리에 다 들어가지 않으면 디스크 임시 파일을 쓰기도 합니다. 한편 이미 정렬된 인덱스를 순서대로 읽으면 별도 정렬을 건너뛸 수 있습니다.

윈도우 함수는 `PARTITION BY`·`ORDER BY` 기준으로 정렬된 입력을 필요로 하므로, 실행 계획에 정렬 단계가 하나 이상 붙기 쉽습니다. 이 개념을 알아야 아래 「실행 계획과 성능: WindowAgg와 정렬 비용」 절에서 계획을 읽고 인덱스로 개선할 수 있는지 판단할 수 있습니다.

### 기반 개념과 본문 절의 연결 지도

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
|---|---|---|
| 테이블은 순서 없는 행의 집합 | OVER 절 해부: PARTITION BY·ORDER BY·프레임 / LAG·LEAD로 이전·다음 행 비교하기 | 윈도우 안의 순서를 ORDER BY로 명시해야 하는 이유 |
| GROUP BY 집계는 행을 줄인다 | 윈도우 함수란 무엇이고 왜 필요한가 | 행 수를 유지하는 윈도우 함수와의 차이 이해 |
| 정렬과 동순위 | 순위 함수: ROW_NUMBER·RANK·DENSE_RANK / 누적 합계와 이동 평균: 프레임 지정 | 동순위 처리 방식 차이, 기본 프레임의 동순위 포함 |
| SQL의 논리적 처리 순서 | 그룹별 상위 N건 뽑기 / 자주 하는 실수 | WHERE에서 윈도우 함수를 못 쓰는 이유와 서브쿼리 패턴 |
| 정렬 비용과 실행 계획 | 실행 계획과 성능: WindowAgg와 정렬 비용 | 계획 노드 읽기와 인덱스·work_mem 판단 |
| 순서 없는 행 집합 + 논리적 처리 순서 | 업무 예시: 연속 접속 구간과 이상 변동 찾기 | 행 번호·LAG를 서브쿼리로 감싸 거르는 이유 |
| 정렬 비용과 실행 계획 | DBMS별 지원과 차이 | 같은 쿼리도 DBMS별 계획·지원 범위를 직접 확인해야 하는 이유 |
| 위 5개 개념 전체 | 적용 체크리스트 | 개념별 점검 항목으로 다시 묶어 리뷰 |

## 윈도우 함수란 무엇이고 왜 필요한가

앞서 기반 기술에서 본 것처럼 `GROUP BY`는 묶음마다 행 하나만 남깁니다. 윈도우 함수는 이 제약을 풀어 주는 도구입니다. 구조를 그림으로 요약하면 다음과 같습니다. 입력 행 전체를 파티션으로 나누고, 파티션 안에서 정렬한 뒤, 행마다 프레임(계산 대상 범위)을 정해 함수를 적용하고, 그 결과를 원래 행 옆에 붙입니다.

<figure class="article-figure"><img src="{{ '/assets/images/sql-window-function-frame.svg' | relative_url }}" alt="입력 행이 PARTITION BY로 나뉘고 ORDER BY로 정렬된 뒤 행마다 프레임이 정해져 함수 결과가 원래 행 옆 컬럼으로 붙는 윈도우 함수 구조"><figcaption>그림. 파티션으로 나누고, 정렬하고, 행마다 프레임을 정해 계산한 값을 각 행 옆에 붙인다. 이미지 출처: 직접 제작</figcaption></figure>

다음 예제 테이블로 시작하겠습니다. 지역별 영업 사원의 일별 매출 7건입니다. 이 글의 쿼리는 모두 이 데이터를 기준으로 설명하며, 결과 값은 쿼리 의미를 확인하려고 작은 샘플로 직접 계산한 값입니다.

```sql
CREATE TABLE sales (
    id       INTEGER PRIMARY KEY,
    region   VARCHAR(20) NOT NULL,
    rep      VARCHAR(20) NOT NULL,
    sold_on  DATE        NOT NULL,
    amount   INTEGER     NOT NULL
);

INSERT INTO sales VALUES
(1, '서울', '김', DATE '2026-11-01', 300),
(2, '서울', '이', DATE '2026-11-02', 500),
(3, '서울', '김', DATE '2026-11-03', 500),
(4, '서울', '박', DATE '2026-11-05', 200),
(5, '부산', '최', DATE '2026-11-01', 400),
(6, '부산', '정', DATE '2026-11-02', 100),
(7, '부산', '최', DATE '2026-11-04', 700);
```

"각 판매 건이 자기 지역 합계의 몇 퍼센트인가"를 `GROUP BY` 방식과 윈도우 함수 방식으로 비교해 보겠습니다.

```sql
-- 방식 1: 집계 서브쿼리를 만들어 다시 조인
SELECT s.id, s.region, s.amount,
       ROUND(100.0 * s.amount / t.region_total, 1) AS pct
FROM   sales s
JOIN  (SELECT region, SUM(amount) AS region_total
       FROM   sales
       GROUP  BY region) t
  ON  t.region = s.region;

-- 방식 2: 윈도우 함수 (같은 결과, 한 번의 스캔으로 표현)
SELECT id, region, amount,
       ROUND(100.0 * amount / SUM(amount) OVER (PARTITION BY region), 1) AS pct
FROM   sales;
```

두 쿼리는 같은 의미를 가집니다. 방식 2는 짧을 뿐 아니라 의도가 "지역별 합계를 옆에 붙인다"로 곧바로 읽힙니다. 다만 "항상 윈도우 함수가 더 빠르다"는 뜻은 아닙니다. 두 방식의 성능은 데이터 크기·인덱스·DBMS 옵티마이저에 따라 달라지므로 실행 계획으로 확인해야 합니다. 아래 표는 선택 기준을 정리한 것입니다.

| 요구 | 적합한 방식 | 이유 |
|---|---|---|
| 지역별 합계 요약표만 필요 | GROUP BY | 행 수가 줄어 결과가 작고 단순 |
| 원본 행 + 그룹 통계를 한 줄에 | 윈도우 함수 | 조인 없이 행 수 유지 |
| 그룹별 순위·상위 N건 | 윈도우 함수(ROW_NUMBER 등) | 순위 계산이 함수로 제공됨 |
| 날짜순 누적 합계 | 윈도우 함수(SUM OVER ORDER BY) | 프레임으로 누적 범위 표현 |
| 이전·다음 행과 값 비교 | 윈도우 함수(LAG·LEAD) | 자기 조인 없이 인접 행 접근 |
| 아주 단순한 전체 건수 | COUNT(*) 집계 | 윈도우 함수를 쓸 이유가 없음 |

## OVER 절 해부: PARTITION BY·ORDER BY·프레임

윈도우 함수의 핵심은 함수 뒤에 붙는 `OVER (...)` 절입니다. 이 괄호 안에서 세 가지를 정합니다.

```sql
함수명(인자) OVER (
    PARTITION BY 파티션_기준_컬럼       -- 어떤 묶음으로 나눌까 (생략 가능)
    ORDER BY     정렬_기준_컬럼         -- 묶음 안에서 어떤 순서로 볼까 (함수에 따라 필수)
    프레임_절                           -- 각 행에서 계산에 쓸 범위 (생략 가능)
)
```

**PARTITION BY**는 "누구끼리 비교할까"를 정합니다. 생략하면 전체 행이 하나의 파티션입니다. `GROUP BY`와 비슷하지만 행을 합치지 않는다는 점이 다릅니다. **ORDER BY**는 파티션 안의 행 순서를 정합니다. 앞서 기반 기술에서 본 대로 테이블의 행은 순서 없는 집합이므로, 순위·누적·이전 행처럼 순서에 의존하는 함수에서는 이 정렬이 의미 자체를 결정합니다. **프레임(frame)**은 "현재 행을 기준으로 계산에 포함할 행의 범위"입니다.

가장 단순한 형태부터 확인해 보겠습니다. 파티션 없이 전체 합계, 지역별 합계, 지역별 날짜순 누적 합계를 한 쿼리에서 비교합니다.

```sql
SELECT id, region, sold_on, amount,
       SUM(amount) OVER ()                                         AS grand_total,
       SUM(amount) OVER (PARTITION BY region)                      AS region_total,
       SUM(amount) OVER (PARTITION BY region ORDER BY sold_on)     AS region_running
FROM   sales
ORDER  BY region, sold_on;
```

이 쿼리의 지역별 부분(서울·부산 7건)을 직접 계산한 결과는 다음과 같습니다.

```text
 id | region | sold_on    | amount | region_total | region_running
----+--------+------------+--------+--------------+---------------
  5 | 부산   | 2026-11-01 |    400 |         1200 |            400
  6 | 부산   | 2026-11-02 |    100 |         1200 |            500
  7 | 부산   | 2026-11-04 |    700 |         1200 |           1200
  1 | 서울   | 2026-11-01 |    300 |         1500 |            300
  2 | 서울   | 2026-11-02 |    500 |         1500 |            800
  3 | 서울   | 2026-11-03 |    500 |         1500 |           1300
  4 | 서울   | 2026-11-05 |    200 |         1500 |           1500
```

여기서 같은 `SUM`이 `OVER` 안의 내용에 따라 전혀 다른 값을 만드는 점에 주목하세요. `OVER ()`는 전체, `PARTITION BY region`은 지역 전체, `PARTITION BY region ORDER BY sold_on`은 지역 안에서 날짜순으로 "현재 행까지의 합"입니다. 마지막 경우에 `ORDER BY`를 붙였을 뿐인데 합계가 누적으로 바뀐다는 것이 윈도우 함수에서 가장 많이 놀라는 지점입니다. 이는 `ORDER BY`가 있을 때 기본 프레임이 "파티션 처음부터 현재 행까지"로 정해지기 때문이며, 이 내용은 아래 「누적 합계와 이동 평균: 프레임 지정」 절에서 자세히 다룹니다.

같은 `OVER` 정의를 여러 번 반복하게 되면 이름 붙인 윈도우를 쓸 수 있습니다. 이 문법은 PostgreSQL과 MySQL 8.0 이상에서 지원합니다.

```sql
SELECT id, region, amount,
       SUM(amount) OVER w AS running,
       AVG(amount) OVER w AS running_avg
FROM   sales
WINDOW w AS (PARTITION BY region ORDER BY sold_on);
```

## 순위 함수: ROW_NUMBER·RANK·DENSE_RANK

순위를 매기는 대표 함수 세 개는 **동순위를 다루는 방식**만 다릅니다. 앞서 기반 기술에서 본 올림픽 공동 은메달 비유를 그대로 옮기면 이해가 쉽습니다.

| 함수 | 동순위 처리 | 값 예시(500, 500, 300, 200) | 주로 쓰는 곳 |
|---|---|---|---|
| ROW_NUMBER | 동순위에도 서로 다른 번호를 순서대로 부여 | 1, 2, 3, 4 | 중복 제거, 행마다 고유 번호가 필요한 경우 |
| RANK | 동순위는 같은 번호, 다음 번호는 건너뜀 | 1, 1, 3, 4 | 올림픽식 순위, 공동 순위 후 건너뛰기 |
| DENSE_RANK | 동순위는 같은 번호, 다음 번호는 건너뛰지 않음 | 1, 1, 2, 3 | "상위 N등급" 같은 빈틈없는 순위 |

서울 지역 4건에 세 함수를 모두 적용해 보겠습니다. `ROW_NUMBER`는 동순위의 순서를 DBMS가 임의로 정할 수 있으므로, 결과를 안정적으로 만들려면 `ORDER BY`에 `id` 같은 **고유한 보조 정렬 기준**을 추가하는 것이 안전합니다.

```sql
SELECT id, region, amount,
       ROW_NUMBER() OVER (PARTITION BY region ORDER BY amount DESC, id) AS rn,
       RANK()       OVER (PARTITION BY region ORDER BY amount DESC)     AS rk,
       DENSE_RANK() OVER (PARTITION BY region ORDER BY amount DESC)     AS dr
FROM   sales
ORDER  BY region, rn;
```

```text
 id | region | amount | rn | rk | dr
----+--------+--------+----+----+----
  7 | 부산   |    700 |  1 |  1 |  1
  5 | 부산   |    400 |  2 |  2 |  2
  6 | 부산   |    100 |  3 |  3 |  3
  2 | 서울   |    500 |  1 |  1 |  1
  3 | 서울   |    500 |  2 |  1 |  1
  1 | 서울   |    300 |  3 |  3 |  2
  4 | 서울   |    200 |  4 |  4 |  3
```

서울의 500원 두 건(id 2, 3)에 주목하세요. `RANK`는 둘 다 1등이고 다음이 3등입니다. `DENSE_RANK`는 둘 다 1등이고 다음이 2등입니다. `ROW_NUMBER`는 1, 2로 갈라 놓되, 어느 쪽이 먼저인지는 `ORDER BY amount DESC, id`처럼 보조 기준을 주어야 재현 가능합니다. 보조 기준이 없는 `ROW_NUMBER`는 실행 때마다 결과가 달라질 수 있어서 "어제 보고서와 오늘 보고서의 1등이 다르다" 같은 문제를 낳습니다.

그 밖에 비율·구간을 다루는 함수도 있습니다. `NTILE(n)`은 파티션을 n개의 구간으로 거의 같은 크기로 나누고, `PERCENT_RANK`와 `CUME_DIST`는 백분위 위치를 0과 1 사이 값으로 돌려줍니다. 고객을 매출 상위 25% 구간으로 나눌 때 `NTILE(4)`를 쓰는 식입니다.

```sql
-- 전체 판매 건을 금액 기준 2개 구간으로 나누기
SELECT id, amount,
       NTILE(2) OVER (ORDER BY amount) AS half
FROM   sales
ORDER  BY amount;
```

## 그룹별 상위 N건 뽑기

실무에서 윈도우 함수를 가장 자주 쓰는 장면은 "그룹마다 상위 N건"입니다. 지역별 최고 매출 1건, 고객별 최근 주문 3건, 상품 카테고리별 인기 5개 같은 요구입니다. 기반 기술에서 본 SQL의 논리적 처리 순서 때문에, 윈도우 함수는 `WHERE`에 직접 쓸 수 없고 **한 번 감싸야** 합니다.

```sql
-- 잘못된 시도: WHERE 단계에서는 윈도우 함수 값이 아직 없다
-- SELECT * FROM sales WHERE ROW_NUMBER() OVER (PARTITION BY region ORDER BY amount DESC) <= 1;
-- ERROR: window functions are not allowed in WHERE   (PostgreSQL의 오류 메시지 형태)

-- 올바른 패턴: 서브쿼리(또는 CTE)로 번호를 먼저 매기고 바깥에서 거른다
SELECT id, region, rep, amount
FROM  (SELECT s.*,
              ROW_NUMBER() OVER (PARTITION BY region ORDER BY amount DESC, id) AS rn
       FROM   sales s) ranked
WHERE rn <= 1;
```

```text
 id | region | rep | amount
----+--------+-----+--------
  7 | 부산   | 최  |    700
  2 | 서울   | 이  |    500
```

여기서 한 가지 판단이 필요합니다. 서울의 500원은 id 2와 id 3 두 건이 동률입니다. `ROW_NUMBER`는 한 건만 남기고, `RANK`를 쓰면 동률을 모두 남깁니다. 요구사항이 "정확히 1건"인지 "공동 1등 모두"인지를 먼저 정하고 함수를 고르세요.

```sql
-- 공동 1등을 모두 포함하고 싶다면 RANK
SELECT id, region, rep, amount
FROM  (SELECT s.*,
              RANK() OVER (PARTITION BY region ORDER BY amount DESC) AS rk
       FROM   sales s) ranked
WHERE rk = 1;
-- 서울은 id 2, id 3 두 건이 모두 나온다
```

같은 원리로 **중복 데이터 제거**도 가능합니다. 이메일이 같은 고객 행이 여러 개 있을 때 가장 최근 것만 남기고 나머지를 찾는 예입니다.

```sql
CREATE TABLE cust (id INTEGER PRIMARY KEY, email VARCHAR(50), created DATE);
INSERT INTO cust VALUES
(1, 'a@x.com', DATE '2026-01-01'),
(2, 'a@x.com', DATE '2026-03-01'),
(3, 'b@x.com', DATE '2026-02-01'),
(4, 'a@x.com', DATE '2026-05-01');

-- 이메일별로 최신순 번호를 매기고, 2번째 이후(오래된 중복)를 조회
SELECT id, email, created
FROM  (SELECT c.*,
              ROW_NUMBER() OVER (PARTITION BY email ORDER BY created DESC) AS rn
       FROM   cust c) t
WHERE rn > 1;
```

```text
 id | email   | created
----+---------+------------
  2 | a@x.com | 2026-03-01
  1 | a@x.com | 2026-01-01
```

이 결과는 id 4가 최신이라 남기고 id 2와 id 1이 중복 후보임을 보여 줍니다. 실제로 지울 때는 먼저 위 조회로 대상을 눈으로 확인하고, 백업과 트랜잭션 안에서 수행해야 합니다. 이 글에서는 삭제 쿼리를 실행한 경험을 쓰지 않으며, 조회로 후보를 확인하는 단계까지만 보여 드립니다.

참고로 PostgreSQL 13 이상은 `FETCH FIRST n ROWS WITH TIES`로 동률을 포함한 상위 N건을 구할 수 있고, 그룹별이 아닌 전체 상위 N건이라면 이쪽이 더 간단합니다. 그룹별 상위 N건은 여전히 윈도우 함수 패턴이 가장 보편적입니다. 또 다른 대안으로 `LATERAL` 조인이 있는데, 그룹 수가 적고 그룹 안의 정렬을 인덱스로 처리할 수 있을 때 유리한 경우가 있습니다. 어느 쪽이 나은지는 데이터 분포에 달려 있으므로 실행 계획으로 비교하세요.

## 누적 합계와 이동 평균: 프레임 지정

앞서 `SUM(...) OVER (PARTITION BY region ORDER BY sold_on)`가 누적 합계를 만든다고 했습니다. 이 동작을 정확히 이해하려면 **프레임(frame)**을 알아야 합니다. 프레임은 "현재 행을 기준으로 계산에 포함할 행의 범위"이며, 형식은 다음과 같습니다.

```sql
{ ROWS | RANGE | GROUPS } BETWEEN 시작 AND 끝
-- 시작/끝의 값: UNBOUNDED PRECEDING | n PRECEDING | CURRENT ROW | n FOLLOWING | UNBOUNDED FOLLOWING
```

세 가지 모드의 차이는 다음과 같습니다. `GROUPS`는 PostgreSQL 11 이상 등 일부 DBMS에서만 지원합니다.

| 모드 | 범위를 세는 단위 | 동순위(peer) 처리 | 기억할 점 |
|---|---|---|---|
| ROWS | 물리적인 행 개수 | 동순위여도 행 단위로 정확히 자름 | 이동 평균처럼 "직전 N행"에 적합 |
| RANGE | 정렬 기준 값의 범위 | 같은 값의 행(peer)을 한꺼번에 포함 | ORDER BY가 있고 프레임 생략 시 기본값 |
| GROUPS | 동순위 묶음 개수 | 동순위 묶음 단위로 자름 | 지원 DBMS가 제한적 |

프레임을 생략했을 때의 기본값이 함정입니다. `ORDER BY`가 **없으면** 프레임은 파티션 전체이고, `ORDER BY`가 **있으면** 기본은 `RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW`입니다. 기반 기술에서 본 동순위 개념이 여기서 효과를 냅니다. 서울 지역에서 금액이 같은 두 행의 누적값을 비교해 보겠습니다.

```sql
SELECT id, amount,
       SUM(amount) OVER (ORDER BY amount)                                              AS range_default,
       SUM(amount) OVER (ORDER BY amount ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS rows_cumul
FROM   sales
WHERE  region = '서울'
ORDER  BY id;
```

```text
 id | amount | range_default | rows_cumul
----+--------+---------------+-----------
  1 |    300 |           500 |        500
  2 |    500 |          1500 |       1000
  3 |    500 |          1500 |       1500
  4 |    200 |           200 |        200
```

해석해 보겠습니다. 정렬은 금액 오름차순이라 200, 300, 500, 500 순입니다. `ROWS` 방식은 행을 하나씩 더해 200, 500, 1000, 1500이 되고(출력은 id 순이라 id 1이 500, id 2가 1000, id 3이 1500, id 4가 200으로 보입니다), `RANGE` 기본 방식은 금액이 같은 두 행을 동순위로 묶어 둘 다 1500을 줍니다. 즉 **동순위가 있는 컬럼으로 정렬하면서 누적 합계를 구할 때 기본 프레임은 의도와 다른 값을 줄 수 있습니다.** 날짜처럼 고유한 값으로 정렬하면 차이가 없지만, 같은 날짜가 여러 건일 수 있다면 `ROWS`를 명시하거나 정렬 기준에 `id`를 추가하는 습관이 안전합니다.

이동 평균은 프레임의 대표적 활용입니다. 최근 3일 이동 평균을 일별 매출로 구해 보겠습니다.

```sql
CREATE TABLE daily (d DATE PRIMARY KEY, amt INTEGER);
INSERT INTO daily VALUES
(DATE '2026-11-01', 100), (DATE '2026-11-02', 200), (DATE '2026-11-03', 150),
(DATE '2026-11-04', 400), (DATE '2026-11-05', 250);

SELECT d, amt,
       ROUND(AVG(amt) OVER (ORDER BY d ROWS BETWEEN 2 PRECEDING AND CURRENT ROW), 1) AS ma3,
       COUNT(*)      OVER (ORDER BY d ROWS BETWEEN 2 PRECEDING AND CURRENT ROW)      AS n_rows
FROM   daily;
```

```text
 d          | amt | ma3   | n_rows
------------+-----+-------+-------
 2026-11-01 | 100 | 100.0 |      1
 2026-11-02 | 200 | 150.0 |      2
 2026-11-03 | 150 | 150.0 |      3
 2026-11-04 | 400 | 250.0 |      3
 2026-11-05 | 250 | 266.7 |      3
```

처음 두 행은 앞 행이 부족해서 `n_rows`가 3 미만입니다. 이 값을 함께 출력하면 "이 평균은 3일치가 다 찬 값인가"를 구분할 수 있습니다. 또 `ROWS`는 **행 개수**를 세므로, 날짜가 빠진 날(휴일 등)이 있으면 "최근 3일"이 아니라 "최근 3건"이 됩니다. 달력 기준 3일을 원한다면 `RANGE BETWEEN INTERVAL '2 days' PRECEDING AND CURRENT ROW`처럼 값 범위를 쓸 수 있는데, 이 문법은 PostgreSQL 11 이상, Oracle 등에서 지원하며 DBMS마다 허용 형태가 다르므로 문서를 확인해야 합니다.

전체 대비 비율도 빈번한 요구입니다. 분모에 `SUM(...) OVER ()`를 쓰면 됩니다.

```sql
SELECT d, amt,
       ROUND(100.0 * amt / SUM(amt) OVER (), 1) AS pct_of_total
FROM   daily;
-- 100 -> 9.1, 200 -> 18.2, 150 -> 13.6, 400 -> 36.4, 250 -> 22.7
```

## LAG·LEAD로 이전·다음 행 비교하기

`LAG(컬럼, n, 기본값)`는 **정렬상 n행 앞** 행의 값을, `LEAD`는 n행 뒤 행의 값을 가져옵니다. 기반 기술에서 본 대로 "앞"과 "뒤"는 `ORDER BY`가 정해야 의미가 생깁니다. 자기 조인으로 "직전 행"을 찾으려면 `ON b.id = a.id - 1` 같은 위험한 가정이 필요하지만, `LAG`는 번호가 비어 있어도 정렬 기준대로 인접 행을 정확히 찾아 줍니다.

```sql
SELECT id, sold_on, amount,
       LAG(amount)  OVER (ORDER BY sold_on)               AS prev_amount,
       amount - LAG(amount) OVER (ORDER BY sold_on)       AS diff,
       LEAD(amount) OVER (ORDER BY sold_on)               AS next_amount
FROM   sales
WHERE  region = '서울';
```

```text
 id | sold_on    | amount | prev_amount | diff | next_amount
----+------------+--------+-------------+------+------------
  1 | 2026-11-01 |    300 |             |      |         500
  2 | 2026-11-02 |    500 |         300 |  200 |         500
  3 | 2026-11-03 |    500 |         500 |    0 |         200
  4 | 2026-11-05 |    200 |         500 | -300 |
```

첫 행에는 앞 행이 없어서 `prev_amount`가 NULL이고, 마지막 행에는 뒤 행이 없어서 `next_amount`가 NULL입니다. NULL이 부담스럽다면 세 번째 인자로 기본값을 줄 수 있습니다. `LAG(amount, 1, 0)`은 앞 행이 없을 때 0을 돌려줍니다. 다만 0이 "실제 값 0"과 구분되지 않는 의미 혼동이 생길 수 있으니, 보고용 쿼리가 아니라면 NULL을 그대로 두고 `COALESCE`로 출력 단계에서만 바꾸는 편이 안전합니다.

파티션과 함께 쓰면 "고객별로 직전 주문과의 간격"처럼 훨씬 실용적인 계산이 됩니다.

```sql
-- 고객별 주문 간격(일): 파티션을 나누지 않으면 다른 고객의 주문과 섞여 버린다
SELECT customer_id, ordered_at,
       ordered_at - LAG(ordered_at) OVER (PARTITION BY customer_id ORDER BY ordered_at) AS days_since_prev
FROM   orders;   -- orders 테이블은 설명을 위한 가상의 테이블
```

`LAG`와 `LEAD`의 짝으로 `FIRST_VALUE`, `LAST_VALUE`, `NTH_VALUE`가 있습니다. `LAST_VALUE`는 기본 프레임이 "현재 행까지"라서 의도와 다르게 현재 행 값을 그대로 돌려주는 함정이 유명합니다. 파티션의 진짜 마지막 값을 원한다면 프레임을 `ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING`으로 명시하세요.

```sql
SELECT id, amount,
       LAST_VALUE(amount) OVER (ORDER BY id)                                                   AS wrong_last,
       LAST_VALUE(amount) OVER (ORDER BY id ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING) AS real_last
FROM   sales
WHERE  region = '서울';
-- wrong_last는 행마다 자기 자신의 amount, real_last는 모든 행에서 마지막 행의 amount(200)
```

## 업무 예시: 연속 접속 구간과 이상 변동 찾기

두 가지 업무 예시로 지금까지의 도구를 결합해 보겠습니다. 첫째는 **연속 구간 찾기**입니다. 사용자의 로그인 기록에서 "연속으로 접속한 날들의 구간"을 구하는 요구는 출석 이벤트, 스트릭(streak) 집계 등에서 자주 나옵니다. 아이디어는 이렇습니다. 날짜가 하루씩 연속이면 `날짜 - 행 번호`가 같은 값으로 유지되고, 하루라도 건너뛰면 값이 달라집니다. 이 값을 그룹 키로 쓰면 연속 구간이 됩니다.

```sql
CREATE TABLE logins (user_id INTEGER, login_date DATE);
INSERT INTO logins VALUES
(1, DATE '2026-11-01'), (1, DATE '2026-11-02'), (1, DATE '2026-11-03'),
(1, DATE '2026-11-06'), (1, DATE '2026-11-07'),
(2, DATE '2026-11-02'), (2, DATE '2026-11-04');

SELECT user_id,
       MIN(login_date) AS streak_start,
       MAX(login_date) AS streak_end,
       COUNT(*)        AS days
FROM  (SELECT user_id, login_date,
              login_date - (ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY login_date))::int AS grp
       FROM   logins) t
GROUP  BY user_id, grp
ORDER  BY user_id, streak_start;
```

```text
 user_id | streak_start | streak_end | days
---------+--------------+------------+------
       1 | 2026-11-01   | 2026-11-03 |    3
       1 | 2026-11-06   | 2026-11-07 |    2
       2 | 2026-11-02   | 2026-11-02 |    1
       2 | 2026-11-04   | 2026-11-04 |    1
```

위 쿼리는 PostgreSQL 문법(날짜에서 정수를 빼면 날짜)으로 썼습니다. Oracle에서는 `login_date - ROW_NUMBER() OVER (...)`가 날짜 산술로 그대로 동작하고, MySQL에서는 `DATE_SUB(login_date, INTERVAL ROW_NUMBER() OVER (...) DAY)`처럼 바꿔야 하는 식으로 DBMS별 날짜 연산 표기를 맞춰야 합니다. 같은 날 로그인이 여러 건일 수 있다면 먼저 `SELECT DISTINCT user_id, login_date`로 중복을 제거하고 시작해야 번호가 어긋나지 않습니다.

둘째는 **이상 변동 탐지**입니다. 일별 매출이 직전일 대비 크게 변한 날을 찾으려면 `LAG`로 변화율을 계산하고 바깥에서 조건을 걸면 됩니다.

```sql
SELECT d, amt, prev_amt,
       ROUND(100.0 * (amt - prev_amt) / prev_amt, 1) AS change_pct
FROM  (SELECT d, amt, LAG(amt) OVER (ORDER BY d) AS prev_amt
       FROM   daily) t
WHERE  prev_amt IS NOT NULL
  AND  ABS(amt - prev_amt) >= 0.5 * prev_amt;   -- 직전일 대비 50% 이상 변동
```

앞의 예제 데이터에서 11월 4일(150원에서 400원, 약 +166.7%)과 11월 2일(100원에서 200원, +100.0%)이 걸러집니다. 이렇게 조건을 한 번 감싸야 하는 이유도 앞서 본 논리적 처리 순서 때문입니다. 임계값 50%는 설명용 숫자이며, 실제 기준은 업무 특성과 데이터 분포를 보고 정해야 합니다.

## 실행 계획과 성능: WindowAgg와 정렬 비용

윈도우 함수는 쿼리를 짧게 만들지만, DBMS 내부에서는 정렬을 요구하는 경우가 많습니다. PostgreSQL의 실행 계획에서 윈도우 계산은 `WindowAgg` 노드로 나타나고, 그 아래에 `Sort` 노드(또는 이미 정렬된 인덱스 스캔)가 붙습니다. 다음은 구조를 설명하기 위한 **형태 예시**이며, 비용과 행 수 값은 환경에 따라 완전히 달라집니다.

```sql
EXPLAIN (ANALYZE, BUFFERS)
SELECT id, region, amount,
       RANK() OVER (PARTITION BY region ORDER BY amount DESC) AS rk
FROM   sales;
```

```text
WindowAgg  (cost=... rows=...)
  ->  Sort  (cost=... rows=...)
        Sort Key: region, amount DESC
        Sort Method: quicksort  Memory: 25kB
        ->  Seq Scan on sales  (cost=... rows=...)
```

읽는 순서는 아래에서 위입니다. 테이블을 읽고(`Seq Scan`), `PARTITION BY`와 `ORDER BY`에 맞춰 정렬하고(`Sort`), 정렬된 흐름 위에서 윈도우 함수를 계산합니다(`WindowAgg`). 확인할 지점은 세 가지입니다.

첫째, `Sort Method`입니다. `quicksort Memory:`는 메모리에서 끝난 정렬이고, `external merge Disk:`는 메모리를 넘쳐 디스크 임시 파일을 쓴 정렬입니다. 디스크 정렬이 나타나면 `work_mem` 설정 또는 정렬 대상 행 수를 줄이는 방법(필터를 `WHERE`에서 미리 적용, 필요한 컬럼만 선택)을 검토합니다. `work_mem`은 정렬 연산마다 쓰이는 메모리 한도라서, 세션 단위로 값을 올릴 수 있지만 동시 쿼리가 많은 운영 서버에서 무작정 올리면 메모리 부족을 부를 수 있습니다.

둘째, 정렬을 인덱스로 대체할 수 있는지입니다. `PARTITION BY region ORDER BY amount DESC`와 같은 순서의 인덱스가 있으면 DBMS가 인덱스를 순서대로 읽어 `Sort`를 건너뛸 수 있습니다.

```sql
-- 파티션 컬럼 + 정렬 컬럼 순서로 만든 인덱스 (정렬 생략 가능성을 만드는 후보)
CREATE INDEX idx_sales_region_amount ON sales (region, amount DESC);
```

이 인덱스가 실제로 쓰일지는 통계, 행 수, 선택도에 따라 옵티마이저가 판단합니다. 작은 테이블에서는 인덱스가 있어도 순차 스캔과 정렬을 택하는 것이 정상입니다. 인덱스는 쓰기 비용과 저장 공간도 늘리므로, "윈도우 함수 쿼리 하나" 때문에 만들기보다는 자주 실행되는 쿼리에서 정렬 비용이 실제로 문제로 확인되었을 때 후보로 검토합니다.

셋째, **같은 윈도우 정의를 여러 함수에 재사용**하면 정렬이 한 번으로 줄 수 있습니다. 파티션·정렬 기준이 다른 `OVER`가 여러 개면 계획에 `WindowAgg`와 `Sort`가 여러 번 나타납니다. 쿼리를 작성할 때 가능하면 정렬 기준을 같게 맞추면 비용이 줄어드는 경우가 많습니다.

```sql
-- 정렬 기준이 서로 다른 두 윈도우: 정렬이 두 번 필요할 수 있다
SELECT id,
       RANK() OVER (PARTITION BY region ORDER BY amount DESC) AS rk_by_amount,
       RANK() OVER (PARTITION BY region ORDER BY sold_on)     AS rk_by_date
FROM   sales;

-- 정렬 기준을 같게 맞출 수 있다면 한 번의 정렬로 처리될 가능성이 커진다
SELECT id,
       RANK()       OVER w AS rk,
       DENSE_RANK() OVER w AS drk
FROM   sales
WINDOW w AS (PARTITION BY region ORDER BY amount DESC);
```

또 하나, "그룹별 상위 N건"처럼 윈도우 함수로 번호를 매긴 뒤 바깥에서 거르는 패턴은 **전체 행에 번호를 먼저 매기고** 나서 거릅니다. 행이 수억 건이고 상위 3건만 필요하다면, 파티션 키 수가 적을 때 `LATERAL` 조인과 `LIMIT`을 이용하는 방식이 더 적은 행만 읽을 가능성이 있습니다. 반대로 파티션 키가 매우 많다면 윈도우 함수 방식이 단순하고 안정적입니다. 둘 중 무엇이 빠른지는 일반론이 아니라 계획과 실행 시간으로 확인할 문제입니다.

## 자주 하는 실수

윈도우 함수에서 반복되는 실수를 정리합니다. 대부분 앞서 본 기반 개념과 연결됩니다.

| 실수 | 증상 | 원인 | 해결 |
|---|---|---|---|
| WHERE에 윈도우 함수 사용 | 오류 발생 | 윈도우 함수는 SELECT 단계에서 계산됨 | 서브쿼리·CTE로 감싸고 바깥에서 필터 |
| ROW_NUMBER에 보조 정렬 없음 | 실행마다 결과가 달라짐 | 동순위 순서가 비결정적 | ORDER BY에 고유 컬럼 추가 |
| 정렬 컬럼에 동순위가 있는데 기본 프레임 사용 | 누적 합계가 동순위 행에서 같은 값 | 기본 RANGE 프레임이 peer를 함께 포함 | ROWS 프레임을 명시하거나 고유 기준 추가 |
| LAST_VALUE가 현재 행 값을 반환 | 마지막 값이 아니라 자기 값이 나옴 | 기본 프레임이 현재 행까지 | UNBOUNDED FOLLOWING까지 프레임 명시 |
| 파티션 누락 | 다른 그룹의 행이 섞여 계산됨 | PARTITION BY 생략 시 전체가 한 파티션 | 비교 단위를 PARTITION BY로 명시 |
| 윈도우 함수 안에 집계 중첩 | 문법 오류 또는 의도와 다른 값 | GROUP BY 이후 단계에서 계산됨을 놓침 | GROUP BY 결과를 서브쿼리로 만들고 바깥에서 윈도우 적용 |

마지막 항목은 헷갈리기 쉬우니 예를 하나 봅니다. `GROUP BY`와 윈도우 함수를 한 쿼리에 쓰면 윈도우 함수는 **그룹 집계 결과 행**을 입력으로 받습니다. 지역별 합계의 순위를 구하는 쿼리가 대표적입니다.

```sql
-- 지역별 합계를 먼저 구하고(GROUP BY), 그 결과 위에서 순위를 매긴다(윈도우)
SELECT region,
       SUM(amount)                              AS region_total,
       RANK() OVER (ORDER BY SUM(amount) DESC)  AS region_rank
FROM   sales
GROUP  BY region;
```

```text
 region | region_total | region_rank
--------+--------------+------------
 서울   |         1500 |           1
 부산   |         1200 |           2
```

이 쿼리가 동작하는 이유는 처리 순서에서 `GROUP BY`가 먼저 끝나고, 그 결과 행(지역당 한 행)에 대해 `SELECT` 단계에서 `RANK()`가 계산되기 때문입니다. `OVER (ORDER BY SUM(amount) DESC)`처럼 집계 결과를 윈도우의 정렬 기준으로 쓸 수 있습니다.

## DBMS별 지원과 차이

윈도우 함수는 SQL 표준(SQL:2003에서 도입)에 포함된 기능이라 주요 DBMS가 지원하지만, 세부 문법과 지원 범위에는 차이가 있습니다. 아래 표는 이 글에서 다룬 기능 위주의 개략 비교입니다. 버전에 따라 달라질 수 있으므로 사용 중인 버전의 공식 문서를 반드시 확인하세요.

| 항목 | PostgreSQL | Oracle | MySQL | MariaDB | Tibero |
|---|---|---|---|---|---|
| 용어 | 윈도우 함수 | 분석 함수(Analytic Function) | 윈도우 함수 | 윈도우 함수 | 분석 함수 계열 제공(세부는 버전 문서 확인) |
| 도입 | 8.4부터 | 오래전부터 | 8.0부터(5.7 이하는 미지원) | 10.2부터 | 사용 버전 문서 확인 |
| 이름 붙인 WINDOW 절 | 지원 | 미지원(분석 함수에서는 OVER 안에 직접 기술) | 지원 | 지원 | 사용 버전 문서 확인 |
| GROUPS 프레임 모드 | 11부터 지원 | 확인 필요 | 미지원 | 미지원 | 확인 필요 |
| 동률 포함 상위 N | FETCH FIRST ... WITH TIES(13부터) | FETCH FIRST ... WITH TIES(12c부터) | 미지원(RANK 등으로 대체) | 미지원 | 사용 버전 문서 확인 |

표에서 "확인 필요"로 둔 칸은 이 글을 쓰면서 직접 검증하지 못했다는 뜻입니다. 특히 Tibero는 Oracle과 호환되는 문법을 많이 제공하지만, 기능별 지원 범위와 버전 제약은 공식 매뉴얼(제품 문서)로 확인한 뒤 적용해야 합니다. 마이그레이션 상황이라면 같은 쿼리를 대상 DBMS에서 작은 데이터로 실행해 결과가 같은지 먼저 비교하는 것이 가장 확실합니다.

## 적용 체크리스트

새 윈도우 함수 쿼리를 작성하거나 리뷰할 때 다음을 순서대로 확인하면 대부분의 실수를 걸러 낼 수 있습니다.

1. 요구가 "행을 유지한 채 그룹 정보 추가"인가, 아니면 요약표인가? 요약표라면 `GROUP BY`를 먼저 검토한다.
2. 비교 단위가 명확한가? 필요한 `PARTITION BY` 컬럼이 빠지지 않았는가?
3. 순서에 의존하는 함수에 `ORDER BY`가 있는가? 동순위가 가능하면 고유 컬럼으로 보조 정렬을 두었는가?
4. 동순위 처리 방침을 정했는가(`ROW_NUMBER` / `RANK` / `DENSE_RANK`)?
5. 누적·이동 계산에서 프레임을 명시했는가? 기본 프레임이 `RANGE`임을 알고 선택했는가?
6. 윈도우 결과로 거르려면 서브쿼리나 CTE로 감쌌는가?
7. 실행 계획에서 `Sort Method`가 디스크로 넘치지 않는가? 정렬 기준이 다른 `OVER` 절이 불필요하게 많지 않은가?
8. 대상 DBMS와 버전에서 사용한 문법(`WINDOW` 절, `GROUPS`, `RANGE` 간격 등)이 지원되는가?

## 한계와 적용 기준 Q&A

### Q. 윈도우 함수를 쓰면 항상 자기 조인이나 서브쿼리보다 빠른가요?

A. 아닙니다. 윈도우 함수는 표현을 단순하게 만들어 주지만, 성능은 실행 계획이 결정합니다. 정렬 비용이 큰 대용량 테이블에서는 적절한 인덱스가 있는 `LATERAL` 조인이나 사전 집계 테이블이 더 빠를 수 있습니다. 반대로 같은 테이블을 여러 번 읽던 쿼리를 윈도우 함수로 바꾸어 읽기 횟수가 줄면 개선되는 경우도 많습니다. 어느 쪽인지는 동일한 데이터에서 두 쿼리의 실행 계획과 실행 시간을 비교해서 판단해야 하며, 이 글은 그 측정을 직접 수행하지 않았습니다.

### Q. `COUNT(DISTINCT ...)`를 윈도우 함수로 쓸 수 있나요?

A. DBMS마다 다릅니다. PostgreSQL은 윈도우 집계에서 `DISTINCT`를 지원하지 않습니다(`DISTINCT is not implemented for window functions` 오류). 고유 개수를 파티션별로 붙이고 싶다면 서브쿼리로 `GROUP BY ... COUNT(DISTINCT ...)`를 먼저 구한 뒤 조인하거나, 문제를 `DENSE_RANK`로 바꿔 푸는 우회법을 씁니다. 사용 중인 DBMS 문서에서 윈도우 집계의 `DISTINCT` 지원 여부를 확인하세요.

### Q. 결과가 실행할 때마다 조금씩 달라집니다. 왜 그런가요?

A. 가장 흔한 원인은 `ORDER BY` 기준에 동순위가 있는데 보조 정렬 기준이 없는 경우입니다. `ROW_NUMBER`, `LAG`, `LEAD`, `FIRST_VALUE`, 프레임이 `ROWS`인 누적 합계가 모두 영향을 받습니다. 정렬 기준에 기본 키 같은 고유 컬럼을 마지막에 추가해 순서를 결정적으로 만드세요.

### Q. 윈도우 함수로 만든 결과를 UPDATE나 DELETE에 바로 쓸 수 있나요?

A. 윈도우 함수는 `SELECT` 목록과 `ORDER BY`에서만 쓸 수 있고 `WHERE`, `GROUP BY`, `HAVING`에는 직접 쓸 수 없습니다. 변경 작업에 활용하려면 윈도우 함수를 서브쿼리나 CTE 안에서 계산하고, 바깥 `UPDATE`나 `DELETE`에서 그 결과의 키로 대상을 지정하는 방식을 씁니다. 변경 전에는 같은 서브쿼리를 `SELECT`로 먼저 실행해 대상 행을 눈으로 확인하고, 트랜잭션과 백업을 준비하는 것이 기본입니다.

### Q. 이 글의 결과 값은 실제 DBMS에서 실행한 것인가요?

A. 이 글의 결과 표는 작은 샘플 데이터를 대상으로 쿼리의 의미를 확인해 직접 계산한 값입니다. PostgreSQL 문법으로 쓴 쿼리가 많지만 모든 DBMS에서 그대로 동작한다고 보장하지 않습니다. 실행 계획 예시는 노드 구조를 설명하기 위한 형태이며 실제 비용·시간 수치를 담지 않았습니다. 운영에 적용하기 전에는 사용 중인 DBMS와 버전에서 직접 실행해 결과와 계획을 확인하세요.

### Q. 처음 배우는 사람은 무엇부터 연습하면 좋나요?

A. 순서대로 `SUM(...) OVER ()` → `SUM(...) OVER (PARTITION BY ...)` → `ROW_NUMBER() OVER (PARTITION BY ... ORDER BY ...)` → `LAG`/`LEAD` → 프레임 지정 순으로 익히기를 권합니다. 각 단계에서 `OVER` 안의 한 요소를 더하거나 빼 보면서 결과가 어떻게 바뀌는지 관찰하는 것이 가장 빠릅니다. 샘플 데이터를 직접 만들어 같은 쿼리의 `ORDER BY`를 바꿔 보고, 동순위가 있을 때 `ROW_NUMBER`·`RANK`·`DENSE_RANK`가 어떻게 갈라지는지 눈으로 확인해 보세요.

<h3 class="references-heading">참고 자료</h3>

- [PostgreSQL 공식 문서: Window Functions (튜토리얼)](https://www.postgresql.org/docs/current/tutorial-window.html)
- [PostgreSQL 공식 문서: Window Function Processing](https://www.postgresql.org/docs/current/queries-table-expressions.html#QUERIES-WINDOW)
- [PostgreSQL 공식 문서: Window Functions (내장 함수 목록)](https://www.postgresql.org/docs/current/functions-window.html)
- [PostgreSQL 공식 문서: SELECT (WINDOW 절과 프레임 문법)](https://www.postgresql.org/docs/current/sql-select.html)
- [Oracle Database SQL Language Reference: Analytic Functions](https://docs.oracle.com/en/database/oracle/oracle-database/19/sqlrf/Analytic-Functions.html)
- [MariaDB Knowledge Base: Window Functions](https://mariadb.com/kb/en/window-functions/)
- [MariaDB Knowledge Base: Window Functions Overview](https://mariadb.com/kb/en/window-functions-overview/)
- [SQLite Documentation: Window Functions](https://www.sqlite.org/windowfunctions.html)
