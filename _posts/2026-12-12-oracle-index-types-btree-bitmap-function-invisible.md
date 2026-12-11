---
layout: post
title: "Oracle 인덱스 유형 선택 가이드: B-tree·비트맵·함수 기반 인덱스와 인비저블 인덱스로 안전하게 검증하기"
categories: [DBA]
tags: [dba, oracle, index, b-tree-index, bitmap-index, function-based-index, invisible-index, execution-plan, sql-tuning, dba-index-usage]
description: "Oracle Database의 B-tree, 비트맵, 함수 기반 인덱스가 각각 어떤 구조이고 어떤 질의·DML 환경에 맞는지, 복합 인덱스 순서와 인비저블 인덱스로 삭제·도입 영향을 안전하게 검증하는 방법을 조회 쿼리와 함께 처음 접하는 독자를 위해 정리합니다."
---

## 먼저 답하기

### Q. Oracle에는 인덱스 종류가 많은데, 무엇부터 알아야 하나요?

A. 대부분의 업무 테이블에서는 **B-tree 인덱스**가 기본이자 가장 자주 쓰이는 형태입니다. 그다음으로 **함수 기반 인덱스(Function-Based Index)**는 `WHERE UPPER(name) = 'KIM'`처럼 컬럼에 함수를 씌운 조건을 빠르게 만들 때, **비트맵 인덱스(Bitmap Index)**는 값의 종류가 적은 컬럼을 대상으로 한 읽기 중심 분석 환경에서 고려합니다. 마지막으로 **인비저블 인덱스(Invisible Index)**는 인덱스 종류가 아니라 "옵티마이저에게 잠시 보이지 않게 하는 속성"으로, 인덱스를 지우거나 새로 넣기 전에 영향을 시험하는 안전장치입니다.

한 줄로 정리하면 이렇습니다. 기본은 B-tree, 함수에 걸린 조건은 함수 기반, 값 종류가 적고 동시 쓰기가 적은 분석은 비트맵, 그리고 "지워도 되는지 모르겠을 때"는 먼저 인비저블로 바꿔 보십시오.

### Q. 인덱스를 많이 만들면 항상 빨라지지 않나요?

A. 아닙니다. 인덱스는 조회를 빠르게 하는 대신 `INSERT`·`UPDATE`·`DELETE`마다 함께 갱신해야 하는 **쓰기 비용**과 디스크·메모리 **저장 비용**을 냅니다. 쓰이지 않는 인덱스는 이득 없이 비용만 내는 셈입니다. 그래서 "어떤 인덱스가 실제로 쓰이는가"를 조회하는 방법과, 지우기 전에 인비저블로 확인하는 절차가 함께 필요합니다.

### Q. 이 글의 실행 결과는 실제 운영 DB에서 측정한 것인가요?

A. 아닙니다. 아래의 SQL과 실행 계획·결과는 개념을 설명하기 위한 **예시**이며, 필자가 특정 운영 환경에서 실행해 얻은 측정값이 아닙니다. 뷰 이름과 문법은 Oracle 공식 문서를 근거로 했지만, 버전(예: 19c, 21c, 23ai)과 에디션에 따라 차이가 있을 수 있습니다. 반드시 개발·검증 환경에서 먼저 실행해 보고, 운영 변경은 변경 절차를 거치십시오.

## 먼저 알아둘 기반 기술

이 절은 본문의 「인덱스 유형 한눈에 비교」「B-tree 인덱스: 구조와 접근 방식」「복합 인덱스: 컬럼 순서가 성능을 가른다」「함수 기반 인덱스」「비트맵 인덱스와 DML 동시성」「인비저블 인덱스로 안전하게 검증하기」「인덱스 사용 여부 진단 쿼리」「업무 예시: 주문 조회 튜닝 흐름」을 읽기 위한 사전 개념을 밑바닥부터 쌓습니다. 데이터가 디스크의 블록에 저장되는 방식에서 출발해, 선택도, 균형 트리 자료구조, 옵티마이저와 실행 계획, 그리고 DML과 락의 순서로 올라갑니다.

### 블록과 풀 테이블 스캔: 인덱스가 없을 때 벌어지는 일

Oracle은 테이블의 행을 **데이터 블록(data block, 기본 8KB 단위의 저장 단위)**에 나누어 저장합니다. 인덱스가 없으면 `WHERE order_id = 1001`을 찾기 위해 테이블의 모든 블록을 처음부터 끝까지 읽는 **풀 테이블 스캔(Full Table Scan)**을 합니다. 책에서 특정 단어를 찾으려고 첫 쪽부터 마지막 쪽까지 넘겨 보는 것과 같습니다. 행이 수천만 건이면 읽어야 할 블록도 수십만~수백만 개가 되어 오래 걸립니다.

인덱스는 책 뒤의 "찾아보기"입니다. 값에서 그 값이 있는 행의 위치로 바로 가게 해 줍니다. 다만 찾아보기가 항상 이득은 아닙니다. 책의 대부분을 읽어야 하는 질문이라면 찾아보기를 오가는 것보다 처음부터 읽는 편이 빠릅니다. 이 개념은 아래 「인덱스 유형 한눈에 비교」 절에서 "인덱스가 이득인 경우와 아닌 경우"를 설명하는 출발점으로, 「인덱스 사용 여부 진단 쿼리」 절에서 풀 스캔과 인덱스 접근을 구분해 읽는 근거로 쓰입니다.

### 선택도와 카디널리티: 인덱스가 얼마나 걸러 주는가

**카디널리티(cardinality)**는 컬럼에 서로 다른 값이 몇 종류 있는가, 또는 옵티마이저가 어떤 연산에서 몇 개의 행이 나올 것으로 예상하는가를 가리키는 말입니다. **선택도(selectivity)**는 조건이 전체 행 중 몇 퍼센트를 골라내는가입니다. 주문 번호는 행마다 값이 달라 한 건만 고르므로 선택도가 매우 좋고(높은 카디널리티), 주문 상태가 `NEW/PAID/SHIPPED/CANCELLED` 네 가지뿐이라면 한 값이 전체의 25% 이상을 고를 수 있어 선택도가 낮습니다(낮은 카디널리티).

일반적으로 B-tree 인덱스는 **고른 결과가 전체의 작은 비율**일 때 이득이 크고, 비트맵 인덱스는 **값 종류가 적은 컬럼**을 여러 개 AND/OR로 조합할 때 이득이 큽니다. 이 개념은 아래 「B-tree 인덱스」 절에서 어떤 컬럼에 인덱스를 만들지 정하는 기준으로, 「비트맵 인덱스와 DML 동시성」 절에서 낮은 카디널리티 컬럼의 처리 방식으로 쓰입니다.

### 균형 트리(B-tree): 어디서 시작해도 같은 깊이로 찾는다

**B-tree(Balanced Tree, 균형 트리)**는 데이터를 정렬된 상태로 유지하면서 어떤 값을 찾든 루트에서 리프까지의 깊이가 같게 만든 트리 구조입니다. 루트(뿌리) 블록이 "A~M은 왼쪽, N~Z는 오른쪽" 같은 갈림길을 알려 주고, 브랜치 블록이 더 잘게 나누며, 맨 아래의 **리프 블록(leaf block)**에 키 값과 그 행의 위치 정보인 **ROWID(row identifier, 행의 물리 주소)**가 정렬되어 담깁니다. 전화번호부에서 가나다 순으로 펼치는 것과 비슷합니다. 행이 수천만 건이어도 깊이가 보통 3~4단계라서 몇 번의 블록 읽기로 원하는 값에 닿습니다.

리프 블록은 서로 연결되어 있어서 `BETWEEN` 같은 범위 조건은 시작점을 찾은 뒤 옆으로 읽기만 하면 됩니다. 이 개념은 아래 「B-tree 인덱스: 구조와 접근 방식」 절에서 인덱스 유일 스캔·범위 스캔의 동작으로 그대로 쓰이고, 「복합 인덱스: 컬럼 순서가 성능을 가른다」 절에서 "정렬되어 있기 때문에 앞 컬럼이 중요하다"는 설명의 바탕이 됩니다.

### 옵티마이저와 실행 계획: 인덱스를 쓸지는 누가 정하는가

**옵티마이저(optimizer)**는 SQL을 어떤 방법으로 실행할지 비용을 계산해 고르는 Oracle의 구성 요소입니다. 개발자가 "이 인덱스를 써라"라고 쓰지 않아도, 옵티마이저가 통계 정보를 보고 풀 스캔과 인덱스 스캔 중 더 싸 보이는 쪽을 택합니다. 그 결과로 정해진 단계별 방법을 **실행 계획(execution plan)**이라 하며 `EXPLAIN PLAN`이나 `DBMS_XPLAN.DISPLAY_CURSOR`로 확인합니다.

중요한 점은 **인덱스를 만들었다고 반드시 쓰이는 것은 아니라는 것**입니다. 조건이 인덱스 컬럼에 함수를 씌웠거나, 통계가 낡았거나, 읽을 행이 너무 많으면 옵티마이저는 인덱스를 외면합니다. 옵티마이저·통계·SQL 실행 계획은 이 블로그에서 이미 다룬 주제이므로 여기서는 "인덱스 사용 여부를 실행 계획에서 읽는 법"에 필요한 만큼만 씁니다. 이 개념은 아래 「함수 기반 인덱스」 절에서 "조건 식이 인덱스 식과 같아야 한다"는 규칙으로, 「인덱스 사용 여부 진단 쿼리」 절에서 계획을 읽는 방법으로 쓰입니다.

### DML과 락: 인덱스는 쓰기 때마다 함께 바뀐다

**DML(Data Manipulation Language, 데이터 조작 언어)**은 `INSERT`, `UPDATE`, `DELETE`처럼 데이터를 바꾸는 문장입니다. 테이블에 행을 넣으면 그 테이블의 **모든 인덱스**에도 새 항목을 넣어야 하고, 인덱스 컬럼 값을 고치면 인덱스에서 옛 항목을 지우고 새 항목을 넣어야 합니다. 인덱스가 5개인 테이블에 한 행을 넣으면 사실상 6곳에 쓰는 셈입니다. 그래서 인덱스가 늘수록 대량 입력과 수정이 느려집니다.

또 **락(lock, 같은 데이터를 동시에 바꾸지 못하도록 거는 잠금)**이 인덱스 구조에 따라 다른 범위를 잡습니다. 일반 B-tree는 행 단위로 비교적 좁게 잡지만, 비트맵 인덱스는 한 행을 바꿀 때 같은 값의 비트맵 조각 전체가 잠겨 다른 세션이 막힐 수 있습니다. 이 개념은 아래 「비트맵 인덱스와 DML 동시성」 절의 핵심 위험으로, 「인비저블 인덱스로 안전하게 검증하기」 절에서 "보이지 않아도 DML 비용은 계속 낸다"는 점을 이해하는 근거로 쓰입니다.

### 연결 지도: 기반 개념이 본문 어디로 이어지는가

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
|---|---|---|
| 블록과 풀 테이블 스캔 | 「인덱스 유형 한눈에 비교」 | 인덱스가 이득인 경우와 풀 스캔이 나은 경우의 구분 |
| 블록과 풀 테이블 스캔 | 「인덱스 사용 여부 진단 쿼리」 | 실행 계획에서 풀 스캔과 인덱스 접근을 구별 |
| 선택도와 카디널리티 | 「B-tree 인덱스: 구조와 접근 방식」 | 어떤 컬럼에 B-tree를 만들지 정하는 기준 |
| 선택도와 카디널리티 | 「비트맵 인덱스와 DML 동시성」 | 낮은 카디널리티 컬럼의 비트맵 적합성 |
| 균형 트리(B-tree) | 「B-tree 인덱스: 구조와 접근 방식」 | 유일 스캔·범위 스캔·전체 스캔의 동작 |
| 균형 트리(B-tree) | 「복합 인덱스: 컬럼 순서가 성능을 가른다」 | 정렬 구조 때문에 앞 컬럼이 중요한 이유 |
| 옵티마이저와 실행 계획 | 「함수 기반 인덱스」 | 조건 식이 인덱스 식과 일치해야 하는 이유 |
| 옵티마이저와 실행 계획 | 「인덱스 사용 여부 진단 쿼리」 | 계획을 읽어 사용 여부를 확인 |
| DML과 락 | 「비트맵 인덱스와 DML 동시성」 | 비트맵 락 범위와 동시 쓰기 병목 |
| DML과 락 | 「인비저블 인덱스로 안전하게 검증하기」 | 보이지 않아도 유지 비용은 계속 발생 |

## 인덱스 유형 한눈에 비교

세부 설명에 앞서 이 글이 다루는 세 가지 유형과 인비저블 속성을 한 표에 놓고 보겠습니다. 앞서 기반 기술에서 본 선택도와 DML 비용이 선택 기준의 두 축입니다.

| 구분 | B-tree 인덱스 | 함수 기반 인덱스 | 비트맵 인덱스 | 인비저블 인덱스 |
|---|---|---|---|---|
| 정체 | 기본 인덱스(정렬 트리) | 컬럼 식의 결과를 B-tree로 저장 | 값별 비트 배열로 행 표시 | 옵티마이저에게 숨기는 속성 |
| 잘 맞는 질의 | 동등·범위·정렬, 높은 선택도 | `UPPER(col)`, `TRUNC(date)` 등 식 조건 | 값 종류가 적은 컬럼의 AND/OR 조합 | 삭제·도입 전 영향 시험 |
| 잘 맞는 환경 | OLTP와 일반 질의 전반 | 식 조건이 반복되는 곳 | 읽기 중심 분석·배치 적재 | 변경 절차 안전장치 |
| DML 비용 | 행 단위로 비교적 좁음 | B-tree와 비슷, 식 계산 비용 추가 | 같은 값 조각 락, 동시 DML에 불리 | 숨겨도 유지 비용은 계속 발생 |
| 주의점 | 컬럼 순서·NULL 처리 | 조건 식과 인덱스 식이 같아야 함 | 에디션·동시성 확인 필요 | 숨김이 곧 삭제가 아님 |

표에서 눈여겨볼 것은 마지막 열입니다. 인비저블은 다른 세 가지와 같은 층위의 "종류"가 아니라, B-tree든 함수 기반이든 비트맵이든 겹쳐 쓸 수 있는 속성입니다.

그림으로 세 유형이 데이터를 어떻게 담는지 비교해 봅니다.

<figure class="article-figure"><img src="{{ '/assets/images/oracle-index-types-btree-bitmap-function.svg' | relative_url }}" alt="B-tree 인덱스는 루트에서 브랜치를 거쳐 정렬된 리프 블록의 키와 ROWID를 찾고, 함수 기반 인덱스는 UPPER 같은 식의 결과를 키로 저장하며, 비트맵 인덱스는 값마다 행 번호별 0과 1 비트 배열을 가지는 구조 비교"><figcaption>그림. B-tree(정렬 트리), 함수 기반(식 결과를 키로 저장), 비트맵(값별 비트 배열)이 데이터를 담는 방식의 차이. 이미지 출처: 직접 제작</figcaption></figure>

## B-tree 인덱스: 구조와 접근 방식

`CREATE INDEX`에 별도 키워드가 없으면 Oracle은 B-tree 인덱스를 만듭니다. 이 글에서는 업무 주문 테이블을 가정합니다.

```sql
CREATE TABLE orders (
  order_id    NUMBER        PRIMARY KEY,
  customer_id NUMBER        NOT NULL,
  status      VARCHAR2(12)  NOT NULL,
  email       VARCHAR2(100),
  region      VARCHAR2(10)  NOT NULL,
  order_date  DATE          NOT NULL,
  amount      NUMBER(12,2)  NOT NULL
);

CREATE INDEX ix_orders_cust_date ON orders (customer_id, order_date);
```

`PRIMARY KEY`는 자동으로 유일 인덱스를 만듭니다. 위 쿼리를 `customer_id = 7`로 조회하면 옵티마이저는 트리를 따라 내려가 해당 고객의 항목이 시작되는 리프 위치를 찾고, 거기서 연속된 항목을 읽습니다. B-tree 인덱스의 대표적 접근 방식은 아래와 같습니다.

| 접근 방식 | 실행 계획의 표기 | 언제 나타나는가 |
|---|---|---|
| 유일 스캔 | `INDEX UNIQUE SCAN` | 유일 키에 `=` 조건 (결과 최대 1행) |
| 범위 스캔 | `INDEX RANGE SCAN` | 비유일 키 `=`, 범위(`BETWEEN`, `>`), 앞부분 일치 |
| 전체 스캔 | `INDEX FULL SCAN` | 인덱스 전체를 정렬 순서로 읽음(정렬 생략에 유리) |
| 고속 전체 스캔 | `INDEX FAST FULL SCAN` | 인덱스 블록을 다중 블록 읽기로 읽음(정렬 보장 없음) |
| 스킵 스캔 | `INDEX SKIP SCAN` | 복합 인덱스 앞 컬럼 조건 없이 뒷 컬럼만 조건일 때 |

다음은 위 쿼리의 계획을 확인하는 방법입니다. 출력은 예시입니다.

```sql
EXPLAIN PLAN FOR
SELECT order_id, amount
FROM   orders
WHERE  customer_id = 7
AND    order_date >= DATE '2026-12-01';

SELECT * FROM TABLE(DBMS_XPLAN.DISPLAY);
```

```text
-- 예시 출력(개념 설명용, 실제 측정 결과가 아님)
| Id | Operation                           | Name                |
|  0 | SELECT STATEMENT                    |                     |
|  1 |  TABLE ACCESS BY INDEX ROWID BATCHED| ORDERS              |
|* 2 |   INDEX RANGE SCAN                  | IX_ORDERS_CUST_DATE |

Predicate Information (identified by operation id):
   2 - access("CUSTOMER_ID"=7 AND "ORDER_DATE">=TO_DATE(' 2026-12-01 00:00:00'))
```

`INDEX RANGE SCAN` 다음에 `TABLE ACCESS BY INDEX ROWID`가 보이는 것은 인덱스에서 ROWID를 얻고 그 ROWID로 테이블 블록을 다시 읽는다는 뜻입니다. 이 두 번째 읽기가 많아지면 비용이 올라갑니다. 필요한 컬럼이 모두 인덱스에 들어 있으면 테이블 접근을 생략할 수 있는데, 이를 흔히 커버링(covering) 인덱스 효과라 부릅니다. 위 인덱스에 `amount`를 추가한 `(customer_id, order_date, amount)`를 만들면 `SELECT order_id, amount`는 인덱스만으로 답할 수 있습니다(`order_id`는 PK 인덱스와 별개라서 이 예에서는 테이블 접근이 남을 수 있으므로, 실제로는 계획에서 확인해야 합니다).

**NULL 처리**도 알아 두어야 합니다. 단일 컬럼 B-tree 인덱스는 키 값이 모두 `NULL`인 행을 인덱스에 넣지 않습니다. 그래서 `WHERE email IS NULL`은 `email` 단일 인덱스를 쓰지 못하고 풀 스캔을 할 수 있습니다. 복합 인덱스는 구성 컬럼 중 하나라도 `NULL`이 아니면 항목이 들어가므로 상황이 달라집니다. 이 점은 Oracle 고유의 동작이라 다른 DBMS 경험자가 자주 놓칩니다.

또 인덱스를 못 쓰게 만드는 대표적 습관이 있습니다.

| 나쁜 습관 | 이유 | 개선 |
|---|---|---|
| `WHERE TO_CHAR(order_date,'YYYYMMDD') = '20261201'` | 컬럼에 함수를 씌워 일반 인덱스 키와 불일치 | `order_date >= DATE '2026-12-01' AND order_date < DATE '2026-12-02'` |
| `WHERE email LIKE '%@example.com'` | 앞이 와일드카드라 정렬 순서로 범위를 못 정함 | 뒤집은 값 저장 또는 별도 검색 설계 |
| `WHERE customer_id = '7'` (문자) | 컬럼이 숫자면 암묵적 형 변환이 컬럼 쪽에 걸릴 수 있음 | 리터럴·바인드를 컬럼 타입에 맞춤 |
| `WHERE status <> 'CANCELLED'` | 대부분의 행이 해당해 선택도 낮음 | 풀 스캔이 더 나을 수 있음을 인정 |

## 복합 인덱스: 컬럼 순서가 성능을 가른다

여러 컬럼으로 만든 **복합 인덱스(composite index)**는 첫 컬럼 순서로 정렬되고, 같은 첫 컬럼 안에서 둘째 컬럼 순으로 정렬됩니다. 앞서 기반 기술에서 본 B-tree의 정렬 성질 때문에 `(customer_id, order_date)` 인덱스는 "전화번호부에서 성 → 이름 순"과 같습니다. 성을 알면 바로 찾지만 이름만 알면 처음부터 찾아야 합니다.

컬럼 순서를 정하는 일반 원칙은 다음과 같습니다. 이는 일반적 지침이며 워크로드에 따라 예외가 있으므로 실행 계획으로 확인하십시오.

| 상황 | 권장 | 이유 |
|---|---|---|
| 앞 컬럼에 `=` 조건이 항상 있음 | `=` 조건 컬럼을 앞에 | 좁은 범위로 바로 진입 |
| 범위 조건(`>=`, `BETWEEN`)이 있음 | 범위 컬럼을 `=` 컬럼 뒤에 | 범위 컬럼 뒤의 컬럼은 범위 탐색에 기여가 작음 |
| 정렬(`ORDER BY`)을 인덱스로 대신하고 싶음 | 정렬 컬럼을 `=` 컬럼 바로 뒤에 | 정렬 연산 생략 가능 |
| 첫 컬럼 조건이 자주 빠짐 | 별도 인덱스 또는 순서 재검토 | 스킵 스캔은 첫 컬럼 값 종류가 적을 때만 현실적 |

스킵 스캔은 첫 컬럼의 서로 다른 값 개수가 매우 적을 때, 각 값마다 따로 인덱스를 탐색하는 방식으로 뒷 컬럼 조건을 처리합니다. 예를 들어 `(region, order_date)` 인덱스에서 `region`이 5종류뿐이면 `order_date`만 조건이어도 스킵 스캔이 쓰일 수 있지만, 값 종류가 많으면 비효율적이라 옵티마이저가 외면합니다. 기대하기보다 계획으로 확인하는 편이 안전합니다.

인덱스 컬럼과 순서는 다음 쿼리로 점검합니다. `OWNER`와 이름은 독자의 환경에 맞게 바꾸십시오.

```sql
SELECT index_name, column_position, column_name, descend
FROM   dba_ind_columns
WHERE  table_owner = 'APP'
AND    table_name  = 'ORDERS'
ORDER  BY index_name, column_position;
```

같은 선두 컬럼을 가진 인덱스가 여러 개이면 중복 후보입니다. `(customer_id)`와 `(customer_id, order_date)`가 함께 있으면 앞의 단일 인덱스는 뒤의 복합 인덱스가 대부분 대신할 수 있어, 삭제 후보로 검토할 만합니다. 다만 곧바로 지우지 말고 아래 「인비저블 인덱스로 안전하게 검증하기」 절의 절차를 거치십시오.

## 함수 기반 인덱스

컬럼에 함수를 씌운 조건은 일반 B-tree 인덱스를 쓰지 못합니다. 예를 들어 이메일을 대소문자 구분 없이 찾으려고 아래처럼 쓰면, `email`에 일반 인덱스가 있어도 풀 스캔이 됩니다. 인덱스에 저장된 값은 원래 값이고, 조건은 `UPPER(email)`의 결과를 묻기 때문입니다.

```sql
SELECT order_id FROM orders WHERE UPPER(email) = 'KIM@EXAMPLE.COM';
```

**함수 기반 인덱스(Function-Based Index)**는 식의 결과를 키로 저장해 이 문제를 해결합니다. 앞서 기반 기술에서 본 옵티마이저는 "질의의 식이 인덱스의 식과 같다"는 것을 확인해야 이 인덱스를 쓰므로, 두 식이 일치해야 합니다.

```sql
CREATE INDEX ix_orders_upper_email ON orders (UPPER(email));

-- 같은 식이어야 사용 가능
SELECT order_id FROM orders WHERE UPPER(email) = 'KIM@EXAMPLE.COM';
```

생성된 식은 딕셔너리 뷰에서 확인합니다.

```sql
SELECT index_name, column_expression
FROM   dba_ind_expressions
WHERE  table_owner = 'APP' AND table_name = 'ORDERS';
```

함수 기반 인덱스를 쓸 때의 주의점은 다음과 같습니다. 첫째, 함수는 **결정적(deterministic)**이어야 합니다. 같은 입력에 항상 같은 결과를 내야 인덱스 값이 일관되며, 사용자 정의 함수는 `DETERMINISTIC`으로 선언해야 하고 선언이 사실과 다르면 잘못된 결과가 나올 수 있습니다. 둘째, 질의의 식이 조금만 달라도(`LOWER` vs `UPPER`, 공백 제거 유무) 인덱스를 쓰지 못합니다. 셋째, 같은 목적을 **가상 컬럼(virtual column)**에 인덱스를 만드는 방식으로도 달성할 수 있습니다. 가상 컬럼은 식을 컬럼 정의에 두므로 코드에서 식을 반복하지 않고 컬럼 이름으로 질의하게 해 일관성이 좋습니다. 기존 SQL을 바꾸기 어려우면 함수 기반 인덱스, 새로 설계하는 테이블이라면 가상 컬럼을 검토할 만합니다.

## 비트맵 인덱스와 DML 동시성

**비트맵 인덱스(Bitmap Index)**는 키 값마다 "각 행이 이 값을 가지는가"를 1과 0의 배열로 저장합니다. 앞서 기반 기술에서 본 낮은 카디널리티 컬럼에 어울립니다. `status`가 네 종류라면 `NEW`, `PAID`, `SHIPPED`, `CANCELLED` 각각에 행 개수만큼의 비트 배열이 생기고, 값이 `PAID`인 행의 위치에 1이 켜집니다. 여러 조건은 비트 배열끼리 AND/OR 연산으로 합치므로 `status = 'PAID' AND region = 'KR'`처럼 낮은 카디널리티 조건을 여러 개 묶을 때 효율적입니다. 비트 배열은 압축되어 크기도 작습니다.

```sql
CREATE BITMAP INDEX bix_orders_status ON orders (status);
CREATE BITMAP INDEX bix_orders_region ON orders (region);

SELECT COUNT(*)
FROM   orders
WHERE  status = 'PAID' AND region = 'KR';
```

이런 구조는 읽기 중심 분석에는 좋지만 쓰기에는 불리합니다. 한 행의 `status`를 `PAID`에서 `SHIPPED`로 바꾸면 두 값의 비트맵 조각이 함께 바뀌고, 이 조각은 **여러 행을 한꺼번에 가리키므로 그 범위의 다른 행을 바꾸려는 세션도 대기**할 수 있습니다. 그래서 동시에 많은 세션이 DML을 하는 OLTP 테이블에는 일반적으로 권장되지 않습니다. 반면 야간 배치로 대량 적재한 뒤 낮에는 읽기만 하는 데이터 마트·집계 테이블에는 잘 맞습니다.

| 질문 | B-tree가 유리한 쪽 | 비트맵이 유리한 쪽 |
|---|---|---|
| 컬럼 값 종류 | 많음(주문번호, 이메일) | 적음(상태, 지역, 성별) |
| 질의 형태 | 한두 행을 정확히 찾기 | 여러 조건 AND/OR 조합 집계 |
| 동시 DML | 많아도 비교적 안전 | 적어야 안전 |
| 갱신 빈도 | 수시 | 주기적 대량 적재 위주 |
| 제공 여부 | 모든 에디션 | 에디션에 따라 다름(공식 라이선스 문서 확인) |

비트맵 인덱스는 에디션에 따라 사용 가능 여부가 달라질 수 있으므로, 도입 전에 Oracle 공식 라이선스 안내와 계약 조건을 확인하십시오. 또 많은 환경에서 `NULL`도 비트맵에는 들어가므로 `IS NULL` 조건에는 B-tree보다 비트맵이 유리한 경우가 있습니다. 이는 일반적 설명이며 버전별 세부는 공식 문서로 확인해야 합니다.

현재 스키마에 어떤 비트맵 인덱스가 있는지는 다음 쿼리로 봅니다.

```sql
SELECT owner, index_name, table_name, index_type, status, visibility
FROM   dba_indexes
WHERE  owner = 'APP'
AND    index_type LIKE '%BITMAP%';
```

## 인덱스 사용 여부 진단 쿼리

인덱스가 실제로 쓰이는지 알아보는 방법은 크게 둘입니다. 하나는 SQL 단위로 **실행 계획**을 보는 방법이고, 다른 하나는 인덱스 단위로 **사용 이력**을 보는 방법입니다.

SQL 단위로는 이미 실행되어 공유 풀에 남은 계획에서 특정 인덱스가 등장하는 문장을 찾습니다. 앞서 기반 기술에서 본 풀 스캔과 인덱스 접근을 구별해 읽는 방법입니다.

```sql
SELECT sql_id, plan_hash_value, operation, options, object_name
FROM   v$sql_plan
WHERE  object_owner = 'APP'
AND    object_name  = 'IX_ORDERS_CUST_DATE'
ORDER  BY sql_id, id;
```

반대로 특정 테이블에 대해 풀 스캔이 많이 일어나는 문장을 찾을 수도 있습니다.

```sql
SELECT p.sql_id, s.executions, s.elapsed_time/1e6 AS elapsed_sec, p.object_name
FROM   v$sql_plan p JOIN v$sql s
       ON s.sql_id = p.sql_id AND s.child_number = p.child_number
WHERE  p.object_owner = 'APP'
AND    p.object_name  = 'ORDERS'
AND    p.operation = 'TABLE ACCESS' AND p.options = 'FULL'
ORDER  BY s.elapsed_time DESC FETCH FIRST 10 ROWS ONLY;
```

`V$SQL_PLAN`은 공유 풀에 남아 있는 계획만 보여 주므로, 한동안 실행되지 않았거나 이미 밀려난 문장은 보이지 않습니다. 장기 이력은 AWR(Automatic Workload Repository)의 `DBA_HIST_SQL_PLAN`을 쓰는데, AWR은 별도 라이선스 대상일 수 있어 사용 가능 여부를 확인해야 합니다.

인덱스 단위 사용 이력은 Oracle 12.2부터 `DBA_INDEX_USAGE`와 `V$INDEX_USAGE_INFO` 뷰로 제공됩니다. 다음은 마지막 사용 시각을 보는 예입니다. 수집 방식과 정확도에 대한 설명은 반드시 해당 버전의 공식 문서(Database Reference)에서 확인하십시오. 일부 사용이 집계에서 빠질 수 있으므로 이 값만으로 삭제 결정을 내리지 않습니다.

```sql
SELECT i.index_name, i.visibility, u.total_access_count, u.last_used
FROM   dba_indexes i
LEFT JOIN dba_index_usage u
       ON u.owner = i.owner AND u.name = i.index_name
WHERE  i.owner = 'APP' AND i.table_name = 'ORDERS'
ORDER  BY u.last_used NULLS FIRST;
```

`LAST_USED`가 비어 있거나 오래된 인덱스는 삭제 후보일 뿐 증거가 아닙니다. 월말 정산, 분기 보고서처럼 드문 작업에서만 쓰는 인덱스가 있을 수 있기 때문입니다. 이 후보를 곧바로 삭제하지 않고 안전하게 검증하는 방법이 다음 절의 인비저블 인덱스입니다.

## 인비저블 인덱스로 안전하게 검증하기

**인비저블 인덱스(Invisible Index)**는 인덱스를 삭제하지 않고 옵티마이저의 후보에서만 제외하는 기능입니다(Oracle 11g 이후). 인덱스 구조는 그대로 있고 DML이 일어날 때마다 계속 갱신되지만, 옵티마이저는 이 인덱스를 계획에 넣지 않습니다. 앞서 기반 기술에서 본 DML 비용은 숨겨도 계속 내므로, 인비저블은 **쓰기 비용을 줄이는 수단이 아니라 영향 확인용 안전장치**입니다. 문제가 생기면 `VISIBLE`로 되돌리기만 하면 되어 재생성 시간이 필요 없습니다. 삭제한 뒤 재생성하려면 대형 테이블에서는 수십 분 이상 걸릴 수 있는 것과 대조적입니다.

```sql
-- 1) 삭제 후보 인덱스를 옵티마이저에게 숨긴다
ALTER INDEX app.ix_orders_cust_only INVISIBLE;

-- 2) 상태 확인
SELECT index_name, visibility FROM dba_indexes
WHERE owner = 'APP' AND index_name = 'IX_ORDERS_CUST_ONLY';

-- 3) 문제가 생기면 즉시 복구
ALTER INDEX app.ix_orders_cust_only VISIBLE;
```

한 세션에서만 숨겨진 인덱스를 시험해 보고 싶다면 세션 파라미터를 씁니다. 이 방식은 반대로 **새 인덱스를 인비저블로 만든 뒤 특정 세션에서만 효과를 시험**할 때 유용합니다. 전체 사용자에게 영향을 주지 않고 새 인덱스를 검증하는 방법입니다.

```sql
-- 새 인덱스를 인비저블로 생성(다른 세션의 계획은 바뀌지 않음)
CREATE INDEX ix_orders_status_date ON orders (status, order_date) INVISIBLE ONLINE;

-- 내 세션에서만 인비저블 인덱스를 사용하도록 허용
ALTER SESSION SET optimizer_use_invisible_indexes = TRUE;

EXPLAIN PLAN FOR
SELECT order_id FROM orders WHERE status = 'PAID' AND order_date >= DATE '2026-12-01';
SELECT * FROM TABLE(DBMS_XPLAN.DISPLAY);
```

여기서 `ONLINE`은 인덱스를 만드는 동안 테이블의 DML을 허용하는 옵션입니다. 실행 계획에서 새 인덱스가 선택되고 효과가 확인되면 `ALTER INDEX ... VISIBLE`로 전체에 공개합니다. 삭제와 도입 모두에 쓰는 절차를 정리하면 아래와 같습니다.

<figure class="article-figure"><img src="{{ '/assets/images/oracle-invisible-index-validation-flow.svg' | relative_url }}" alt="삭제 후보 인덱스를 인비저블로 전환하고 관찰 기간 동안 실행 계획과 응답 시간을 점검한 뒤 문제가 없으면 삭제하고 문제가 있으면 VISIBLE로 되돌리는 절차, 그리고 새 인덱스를 인비저블로 만들어 세션 단위로 시험한 뒤 공개하는 절차"><figcaption>그림. 인비저블 인덱스를 이용한 삭제 전 검증 절차와 신규 인덱스의 세션 단위 시험 절차. 이미지 출처: 직접 제작</figcaption></figure>

| 단계 | 삭제 검증 | 도입 검증 |
|---|---|---|
| 1 | 사용 이력·계획으로 후보 선정 | 질의와 계획 분석으로 인덱스 설계 |
| 2 | `INVISIBLE`로 전환 | `INVISIBLE`로 생성 |
| 3 | 한 업무 주기(월말 등) 관찰 | 세션 파라미터로 계획과 시간 비교 |
| 4 | 이상 없으면 `DROP`, 있으면 `VISIBLE` | 효과 확인 후 `VISIBLE` |
| 주의 | 관찰 기간 동안 DML 비용은 지속 | 통계 수집·공유 풀 계획 재생성 영향 확인 |

인비저블 인덱스의 함정도 있습니다. 첫째, **제약조건은 계속 강제**됩니다. 유일 인덱스를 인비저블로 해도 중복 값은 계속 거절되며 이는 무결성 보호이므로 당연합니다. 둘째, 인덱스가 숨겨지면 **외래 키(FK) 컬럼의 잠금 동작**이 달라질 수 있습니다. 부모 행을 삭제하거나 키를 바꿀 때 자식 테이블의 FK 컬럼에 인덱스가 없으면 자식 테이블 전체에 락이 걸릴 수 있는데, 옵티마이저가 쓰지 않더라도 이 락 동작은 실제 인덱스의 존재 여부에 따라 결정된다고 알려져 있으니, FK 컬럼 인덱스를 숨기기 전에는 공식 문서와 시험 환경에서 반드시 확인하십시오. 셋째, 이미 공유 풀에 캐시된 계획은 즉시 바뀌지 않을 수 있습니다. 변경 직후에는 대표 SQL을 실제로 실행해 계획을 확인해야 합니다.

## 업무 예시: 주문 조회 튜닝 흐름

가상의 주문 시스템에서 "고객별 최근 주문 조회" 화면이 느려졌다는 제보가 들어왔다고 가정합니다(실제 사례가 아닌 설명용 시나리오입니다).

1. **현상 확인**: 느린 SQL의 `sql_id`를 찾아 `DBMS_XPLAN.DISPLAY_CURSOR`로 계획을 봅니다. `TABLE ACCESS FULL`이 보이고 필터가 `customer_id`라면 인덱스가 없거나 못 쓰는 상태입니다.
2. **원인 분류**: 컬럼에 함수가 걸려 있는지(`TO_CHAR(order_date, ...)`), 형 변환이 있는지, 통계가 낡았는지 확인합니다. 조건이 `customer_id = :1 AND order_date >= :2`로 정상인데 인덱스가 없다면 인덱스를 설계합니다.
3. **인덱스 설계**: 등치 컬럼 `customer_id`를 앞에, 범위·정렬 컬럼 `order_date`를 뒤에 두어 `(customer_id, order_date)`를 만듭니다. 대형 테이블이면 `INVISIBLE ONLINE`으로 먼저 생성합니다.
4. **세션 검증**: `optimizer_use_invisible_indexes`를 켠 세션에서 계획이 `INDEX RANGE SCAN`으로 바뀌고 논리적 읽기(buffer gets)가 줄어드는지 비교합니다. 줄어든 정도는 실제로 측정해야 알 수 있으며 이 글에 수치를 제시하지 않습니다.
5. **공개와 관찰**: 효과가 확인되면 `VISIBLE`로 바꾸고, 같은 시간대의 DML 응답 시간이 나빠지지 않았는지 관찰합니다.
6. **정리**: 새 인덱스가 기존 `(customer_id)` 단일 인덱스를 대체하면, 그 단일 인덱스를 `INVISIBLE`로 바꿔 한 업무 주기를 지켜본 뒤 삭제합니다.

분석 계열 질의가 별도로 있다면 이야기가 달라집니다. 야간에 적재되는 `orders_dw` 테이블에서 `status`, `region`으로 건수를 세는 대시보드는 비트맵 인덱스를 시험해 볼 수 있지만, 이 테이블에 낮에도 갱신이 몰린다면 비트맵 대신 B-tree 또는 집계 테이블·물리적 요약 같은 다른 수단을 검토해야 합니다.

## 인덱스 도입·삭제 전 점검 체크리스트

- 조건이 인덱스 컬럼에 함수나 형 변환을 걸고 있지 않은가
- 조건이 고르는 행의 비율이 충분히 작은가(선택도)
- 복합 인덱스의 앞 컬럼이 `=` 조건으로 항상 쓰이는가
- 같은 선두 컬럼을 가진 중복 인덱스는 없는가
- 해당 테이블의 DML 빈도와 기존 인덱스 개수는 감당 가능한가
- 비트맵이라면 동시 DML이 적은 환경인가, 에디션 조건을 확인했는가
- 삭제 전에 인비저블로 한 업무 주기 이상 관찰했는가
- FK 컬럼 인덱스를 숨기거나 지울 때 잠금 영향을 시험했는가

## 한계와 적용 기준 Q&A

### Q. 인덱스가 있는데 옵티마이저가 쓰지 않으면 힌트로 강제하면 되나요?

A. 힌트는 마지막 수단입니다. 통계가 낡았거나, 조건이 인덱스를 쓸 수 없는 형태이거나, 인덱스를 쓰면 오히려 느린 선택도일 수 있습니다. 원인을 모른 채 힌트를 고정하면 데이터가 바뀐 뒤 오히려 느려지는 계획이 굳습니다. 안정된 계획이 필요하면 이미 다룬 SQL Plan Management 같은 수단이 있습니다. 먼저 통계와 조건 형태를 점검하십시오.

### Q. 인덱스는 몇 개까지가 적당한가요?

A. 정해진 숫자는 없습니다. 읽기 위주 테이블은 많아도 되고, 초당 수천 건이 입력되는 테이블은 소수여야 합니다. 기준은 "이 인덱스가 어떤 SQL을 위한 것인가"를 설명할 수 있는가이며, 설명할 수 없는 인덱스는 인비저블 검증 대상입니다.

### Q. 인덱스를 만들면 파티션 테이블에서도 같은가요?

A. 파티션 테이블에는 로컬(local) 인덱스와 글로벌(global) 인덱스라는 선택지가 추가됩니다. 이는 파티션 설계와 함께 이미 다룬 글에서 설명했으므로 여기서는 반복하지 않고, 이 글의 선택 기준(선택도, DML 비용, 계획 확인)이 그대로 적용된다는 점만 확인해 두십시오.

### Q. 비트맵 인덱스를 OLTP에 쓰면 정말 안 되나요?

A. 모든 경우에 금지는 아니지만 동시 DML이 많은 테이블에서는 락 대기가 생기기 쉬워 일반적으로 권장되지 않습니다. 쓰기가 거의 없는 참조 테이블, 적재 후 읽기만 하는 테이블은 후보가 될 수 있습니다. 반드시 부하와 비슷한 시험에서 락 대기를 관찰한 뒤 결정하십시오.

### Q. 이 글의 쿼리를 운영 DB에서 바로 실행해도 되나요?

A. 조회 뷰(`DBA_INDEXES`, `V$SQL_PLAN` 등)는 조회 권한이 필요하며, 대형 시스템에서는 `V$` 조회도 부하가 될 수 있습니다. `ALTER INDEX`, `CREATE INDEX` 같은 변경 문장은 락과 계획 변화를 일으킬 수 있으므로 시험 환경에서 먼저 검증하고 변경 승인 절차를 따르십시오. 필자는 특정 운영 시스템에서 이 절차를 수행해 얻은 결과를 제시하지 않았습니다.

<h3 class="references-heading">참고 자료</h3>

- [Oracle Database 19c Database Concepts: Indexes and Index-Organized Tables](https://docs.oracle.com/en/database/oracle/oracle-database/19/cncpt/indexes-and-index-organized-tables.html)
- [Oracle Database 19c SQL Tuning Guide: Optimizer Access Paths](https://docs.oracle.com/en/database/oracle/oracle-database/19/tgsql/optimizer-access-paths.html)
- [Oracle Database 19c Administrator's Guide: Managing Indexes](https://docs.oracle.com/en/database/oracle/oracle-database/19/admin/managing-indexes.html)
- [Oracle Database 19c Database Reference: DBA_INDEX_USAGE](https://docs.oracle.com/en/database/oracle/oracle-database/19/refrn/DBA_INDEX_USAGE.html)
- [Oracle Database 19c Database Reference: DBA_INDEXES](https://docs.oracle.com/en/database/oracle/oracle-database/19/refrn/DBA_INDEXES.html)
- [Oracle Database 19c SQL Language Reference: CREATE INDEX](https://docs.oracle.com/en/database/oracle/oracle-database/19/sqlrf/CREATE-INDEX.html)
- [Oracle Database Licensing Information User Manual (19c)](https://docs.oracle.com/en/database/oracle/oracle-database/19/dblic/index.html)
