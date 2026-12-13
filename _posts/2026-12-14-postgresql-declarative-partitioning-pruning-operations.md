---
layout: post
title: "PostgreSQL 선언적 파티셔닝: 범위 파티션·프루닝·ATTACH/DETACH로 큰 테이블을 나누고 보관하는 법"
categories: [DBA]
tags: [dba, postgresql, partitioning, partition-pruning, range-partition, detach-partition, sql, explain, data-retention]
description: "PostgreSQL 선언적 파티셔닝이 무엇이고 왜 쓰는지, 범위·리스트·해시 파티션의 차이, 파티션 키와 기본키 제약, 파티션 프루닝이 동작하는 조건과 깨지는 쿼리, DEFAULT 파티션 함정, ATTACH·DETACH로 보관 주기를 운영하는 방법을 PostgreSQL 16에서 실행한 쿼리와 함께 정리합니다."
---

## 먼저 답하기

### Q. PostgreSQL 파티셔닝은 무엇이고 왜 쓰나요?

A. **파티셔닝(partitioning)**은 하나의 큰 테이블을 특정 열의 값 기준으로 여러 작은 물리 테이블(파티션)로 나누어 저장하되, 사용자에게는 여전히 하나의 테이블처럼 보이게 하는 기능입니다. 서랍 하나에 몇 년 치 영수증을 몽땅 넣어 두는 대신 "2026년 10월", "2026년 11월" 서랍으로 나누어 두는 것과 같습니다. 11월 영수증이 필요하면 11월 서랍만 열면 되고, 오래된 서랍은 통째로 꺼내 보관하거나 버리면 됩니다.

PostgreSQL 10부터 **선언적 파티셔닝(declarative partitioning)**이 들어왔습니다. 테이블을 만들 때 `PARTITION BY RANGE (열)`처럼 선언만 하면 PostgreSQL이 행을 알맞은 파티션에 넣고, 조회 때는 필요 없는 파티션을 건너뜁니다. 이전에 쓰던 상속과 트리거 기반 방식보다 훨씬 간단하고 안전합니다.

### Q. 파티셔닝을 하면 쿼리가 자동으로 빨라지나요?

A. 아닙니다. 파티셔닝은 "쿼리 속도 향상 버튼"이 아니라 **데이터를 다루는 단위를 쪼개는 도구**입니다. 쿼리 조건에 파티션 키가 제대로 들어 있어 PostgreSQL이 불필요한 파티션을 제외(프루닝)할 수 있을 때만 읽는 양이 줄어듭니다. 이 글 4절에서 같은 데이터인데 쿼리 모양에 따라 한 파티션만 읽거나 전체를 읽는 모습을 실제로 확인합니다. 파티셔닝의 가장 확실한 이득은 사실 속도보다 **오래된 데이터를 `DELETE` 대신 파티션 단위로 분리·삭제하는 운영 편의**입니다.

### Q. 이 글의 실행 결과는 어디서 나온 건가요?

A. 이 글의 쿼리와 출력은 제가 PostgreSQL 16에서 임시 데이터베이스를 만들어 직접 실행한 것입니다. 데이터는 `generate_series`로 만든 가상의 주문 13만 건이며 실제 서비스 데이터가 아닙니다. 따라서 비용(cost) 값과 크기(KB)는 이 실험 환경의 숫자이고, 운영 환경의 성능 수치로 일반화할 수 없습니다. 이 글은 운영 중인 시스템에서 파티셔닝을 적용한 경험담이 아니라, 동작 원리와 실행해 본 예제를 정리한 글입니다.

## 먼저 알아둘 기반 기술

이 절은 본문의 「왜 큰 테이블을 나누는가」「파티션 종류와 키 선택」「파티션 키와 기본키 제약」「파티션 프루닝이 동작하는 조건」「ATTACH와 DETACH로 보관 주기 운영하기」「DEFAULT 파티션의 함정」「인덱스·통계·VACUUM과 파티션」「진단 쿼리」를 읽기 위한 사전 개념을 아래에서 위로 쌓습니다. 테이블과 행이 디스크에 어떻게 저장되는지에서 출발해, 인덱스와 풀 스캔, 실행 계획, 제약 조건, 락 순서로 올라갑니다.

### 테이블 힙과 풀 스캔: 데이터는 어떻게 읽히는가

PostgreSQL의 일반 테이블은 **힙(heap)**이라는 구조로 저장됩니다. 힙은 8KB 크기의 페이지를 줄줄이 이어 놓은 파일이고, 행은 들어온 순서대로 대충 쌓입니다. 정렬되어 있지 않으므로 "11월 10일 주문"을 찾으려면 쓸 수 있는 방법이 둘입니다. 처음부터 끝까지 다 읽는 **순차 스캔(Seq Scan, 풀 스캔)**, 또는 인덱스로 위치를 먼저 찾는 **인덱스 스캔**입니다.

테이블이 작을 때는 풀 스캔도 빠릅니다. 하지만 수십억 행이 쌓이면 조건에 맞는 행이 단 몇 건이어도 읽을 양이 전체 크기에 비례해 커집니다. 파티셔닝은 이 "읽을 범위 자체"를 줄이려는 시도입니다. 이 개념은 아래 「파티션 프루닝이 동작하는 조건」 절에서 "읽지 않아도 되는 파티션을 건너뛴다"는 말의 기준점으로 쓰입니다.

### 인덱스: 위치를 빨리 찾는 별도 자료구조

**인덱스(index)**는 책 뒤의 색인처럼 특정 열 값에서 행 위치로 가는 지름길입니다. PostgreSQL의 기본 인덱스는 B-tree이며, 범위 조건(`BETWEEN`, `>=`)에도 쓸 수 있습니다. 다만 인덱스는 테이블 하나에 붙는 것이므로 테이블이 매우 커지면 인덱스도 함께 커지고, 인덱스 자체를 재구성(`REINDEX`)하는 시간도 길어집니다.

파티션된 테이블에서 인덱스를 만들면 각 파티션마다 개별 인덱스가 만들어집니다. 파티션이 작으므로 인덱스도 작고, 오래된 파티션을 분리하면 그 인덱스도 함께 빠집니다. 이 점은 아래 「인덱스·통계·VACUUM과 파티션」 절에서 운영 이점으로 이어집니다. 이미 다룬 인덱스 비대 글에서 본 `REINDEX` 부담이 파티션 단위로 쪼개지는 효과이기도 합니다.

### 실행 계획: 쿼리가 어떻게 실행될지 미리 보는 지도

**실행 계획(execution plan)**은 옵티마이저가 쿼리를 어떤 순서와 방법으로 실행할지 정한 결과이며, `EXPLAIN`으로 볼 수 있습니다. `Seq Scan on orders_2026_11`처럼 어떤 테이블을 어떤 방식으로 읽는지, `Append`처럼 여러 자식 결과를 이어 붙이는지가 나옵니다. `EXPLAIN ANALYZE`는 실제로 실행해 행 수와 시간까지 보여 줍니다.

파티셔닝을 이해하려면 실행 계획을 읽을 수 있어야 합니다. 파티션이 몇 개나 읽혔는지가 곧 프루닝 성공 여부이기 때문입니다. 이 개념은 아래 「파티션 프루닝이 동작하는 조건」과 「진단 쿼리」 절에서 직접 쓰입니다.

### 제약 조건과 유일성: 규칙을 DB가 지키게 하는 방법

**기본키(Primary Key)**와 **유니크 제약(Unique Constraint)**은 "이 값은 중복될 수 없다"를 DB가 보장하게 하는 규칙입니다. PostgreSQL은 이 규칙을 지키기 위해 **유니크 인덱스**를 사용합니다. 새 행이 들어올 때 인덱스를 조회해 같은 값이 이미 있는지 확인합니다.

그런데 파티션된 테이블에서는 인덱스가 파티션마다 따로 있습니다. 서로 다른 파티션 사이의 중복을 확인하려면 모든 파티션의 인덱스를 뒤져야 하는데, PostgreSQL은 그렇게 하지 않습니다. 그 결과 아래 「파티션 키와 기본키 제약」 절에서 보는 "유일성 제약에는 파티션 키가 반드시 포함되어야 한다"는 규칙이 생깁니다.

### 락과 DDL: 구조를 바꿀 때 누가 기다리는가

**락(lock)**은 여러 세션이 같은 데이터를 동시에 바꿀 때 충돌을 막는 장치입니다. `ALTER TABLE` 같은 구조 변경(DDL, Data Definition Language)은 보통 강한 락(`ACCESS EXCLUSIVE`)을 잡아 읽기·쓰기를 모두 기다리게 만들 수 있습니다. 운영 중 DDL이 위험한 이유입니다.

파티션 분리·부착(`DETACH`, `ATTACH`)은 이 락의 영향 범위와 지속 시간이 운영 가능성을 좌우합니다. `DETACH PARTITION ... CONCURRENTLY` 같은 옵션이 왜 있는지, 그리고 왜 DEFAULT 파티션이 있으면 쓸 수 없는지가 아래 「ATTACH와 DETACH로 보관 주기 운영하기」와 「DEFAULT 파티션의 함정」 절에서 이어집니다.

### 기반 개념 연결 지도

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
|---|---|---|
| 힙과 풀 스캔 | 왜 큰 테이블을 나누는가 | 읽을 범위가 테이블 크기에 비례하는 문제의 출발점 |
| 인덱스 | 인덱스·통계·VACUUM과 파티션 | 파티션별 인덱스가 작아지고 함께 분리되는 이점 |
| 실행 계획 | 파티션 프루닝이 동작하는 조건 | 읽힌 파티션 수로 프루닝 성공 여부 판정 |
| 제약 조건과 유일성 | 파티션 키와 기본키 제약 | 파티션 키가 유니크 제약에 포함되어야 하는 이유 |
| 락과 DDL | ATTACH와 DETACH로 보관 주기 운영하기 | 분리·부착 시 락 부담과 CONCURRENTLY 옵션의 의미 |
| 락과 DDL | DEFAULT 파티션의 함정 | DEFAULT가 있으면 동시 분리가 막히는 제약 |

## 왜 큰 테이블을 나누는가

로그, 주문, 이벤트, 감사 기록처럼 **시간이 지나면서 끝없이 쌓이는 테이블**은 몇 가지 공통 고통을 겪습니다. 먼저 앞서 기반 기술에서 본 대로 풀 스캔 범위가 계속 커집니다. 둘째, 오래된 데이터를 지울 때 `DELETE FROM orders WHERE ordered_at < '2025-01-01'`처럼 수천만 행을 지우면 행마다 삭제 표시가 남고 트랜잭션 로그(WAL)가 크게 생기며, 이후 VACUUM이 정리해야 하는 죽은 튜플이 대량으로 쌓입니다. 셋째, 인덱스와 테이블이 커지면서 백업·복구·유지보수 단위도 커집니다.

파티셔닝은 이 고통을 "시간 구간별 서랍"으로 나누는 방식으로 줄입니다. 가장 큰 효과는 **보관 주기 관리**입니다. 서랍 단위로 분리하면 `DROP TABLE` 한 번으로 수천만 행이 즉시 사라지고, 죽은 튜플이나 대량 WAL이 생기지 않습니다. 반대로 같은 규모의 `DELETE`는 행 단위로 처리됩니다.

그렇다고 모든 테이블이 파티셔닝 대상은 아닙니다. 아래 표는 파티셔닝을 고려할 상황과 피할 상황의 구분입니다.

| 구분 | 파티셔닝을 고려할 상황 | 피하거나 미룰 상황 |
|---|---|---|
| 데이터 모양 | 시간·지역 등 자연스러운 구간 키가 있음 | 구간 키가 없고 조회 조건이 제각각 |
| 조회 패턴 | 대부분의 쿼리가 파티션 키 조건을 포함 | 키 조건 없이 전체를 자주 조회 |
| 보관 정책 | 오래된 데이터를 주기적으로 삭제·보관 | 삭제하지 않고 계속 보관 |
| 테이블 크기 | 수천만~수억 행 이상 또는 수십 GB 이상 | 수십만 행 수준(인덱스만으로 충분) |
| 운영 여력 | 파티션 생성·삭제를 자동화할 수 있음 | 사람이 손으로 매월 DDL을 해야 함 |

PostgreSQL 공식 문서도 파티셔닝의 이점이 "테이블 크기가 데이터베이스 서버의 물리 메모리를 넘을 정도로 큰 경우"에 가장 크다고 설명합니다. 작은 테이블에 파티션을 많이 만들면 오히려 계획 시간이 늘고 관리 대상만 늘어납니다.

## 파티션 종류와 키 선택

PostgreSQL은 세 가지 파티션 방식을 지원합니다. 파티션 키로 쓸 열을 고르고 값을 어떻게 나눌지에 따라 달라집니다.

| 방식 | 나누는 기준 | 대표 용도 | 주의점 |
|---|---|---|---|
| RANGE(범위) | 연속된 값 구간(날짜, 번호 구간) | 시계열 로그, 월별 주문 | 구간이 겹치거나 비면 안 됨, 구간 추가를 미리 해야 함 |
| LIST(목록) | 이산 값 목록(지역 코드, 상태) | 지역별·테넌트별 분리 | 값 목록에 없는 값은 DEFAULT가 없으면 삽입 실패 |
| HASH(해시) | 해시값을 나눈 나머지 | 특별한 구간 키가 없을 때 균등 분산 | 보관·삭제 단위로는 의미 없음, 프루닝은 등호 조건에서만 유리 |

시계열 데이터라면 대부분 RANGE가 자연스럽습니다. 이 글의 예시도 `ordered_at` 열을 기준으로 월별 RANGE 파티션을 만듭니다. 한 가지 더, 파티션 키는 한 열이 아니라 여러 열이나 식(expression)을 쓸 수도 있지만 처음에는 하나의 열로 단순하게 시작하는 편이 운영이 쉽습니다.

파티션 키를 고를 때의 기준은 세 가지입니다. 첫째, **대부분의 쿼리가 이 열에 조건을 걸어야 합니다.** 쿼리에 키가 없으면 프루닝이 불가능합니다. 둘째, **보관·삭제 정책의 단위와 일치해야 합니다.** 월 단위로 지우는 정책이라면 월별 파티션이 맞습니다. 셋째, **파티션 수가 적당해야 합니다.** 일별 파티션을 10년 치 만들면 3,650개가 되어 계획 시간과 관리 부담이 커지므로, 보관 기간과 데이터 양에 맞춰 월·주·일 단위를 정합니다.

## 범위 파티션 만들기

이제 실제로 만들어 봅니다. 아래 DDL은 PostgreSQL 16에서 실행한 것입니다. 월별 주문 테이블을 범위 파티션으로 만들고, 어느 범위에도 해당하지 않는 행을 받을 DEFAULT 파티션도 함께 만들었습니다. 시간대 혼동을 막기 위해 경계값에 `+09`(KST)를 명시했습니다.

```sql
CREATE TABLE orders (
  order_id    bigint GENERATED ALWAYS AS IDENTITY,
  ordered_at  timestamptz NOT NULL,
  customer_id int NOT NULL,
  amount      numeric(12,2) NOT NULL,
  PRIMARY KEY (order_id, ordered_at)
) PARTITION BY RANGE (ordered_at);

CREATE TABLE orders_2026_10 PARTITION OF orders
  FOR VALUES FROM ('2026-10-01+09') TO ('2026-11-01+09');
CREATE TABLE orders_2026_11 PARTITION OF orders
  FOR VALUES FROM ('2026-11-01+09') TO ('2026-12-01+09');
CREATE TABLE orders_2026_12 PARTITION OF orders
  FOR VALUES FROM ('2026-12-01+09') TO ('2027-01-01+09');
CREATE TABLE orders_default PARTITION OF orders DEFAULT;
```

범위의 시작은 **포함**, 끝은 **미포함**입니다. `FROM ('2026-11-01+09') TO ('2026-12-01+09')`은 11월 1일 00시(KST) 이상, 12월 1일 00시 미만을 뜻하므로 인접한 파티션 사이에 틈도 겹침도 생기지 않습니다. 이 규칙은 앞서 QA 글에서 다룬 경계값 분석의 "포함·미포함" 문제와 같은 종류이며, 파티션 경계가 정확히 닿는 순간의 행이 어디로 가는지 확인해 둘 만합니다.

13만 건의 가상 데이터를 넣고 통계를 수집한 뒤 각 파티션의 경계와 행 수를 조회했습니다. 경계는 서버 시간대(UTC)로 출력되어 `+09`가 15:00 UTC로 보입니다.

```sql
INSERT INTO orders (ordered_at, customer_id, amount)
SELECT timestamptz '2026-10-01+09' + (g * interval '1 minute'), g % 1000, (g % 500)+1
FROM generate_series(0, 130000) g;
ANALYZE orders;

SELECT c.relname, pg_get_expr(c.relpartbound, c.oid) AS bound, c.reltuples::bigint
FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
WHERE i.inhparent = 'orders'::regclass ORDER BY 1;
```

```text
    relname     |                                  bound                                   | reltuples
----------------+--------------------------------------------------------------------------+-----------
 orders_2026_10 | FOR VALUES FROM ('2026-09-30 15:00:00+00') TO ('2026-10-31 15:00:00+00') |     44640
 orders_2026_11 | FOR VALUES FROM ('2026-10-31 15:00:00+00') TO ('2026-11-30 15:00:00+00') |     43200
 orders_2026_12 | FOR VALUES FROM ('2026-11-30 15:00:00+00') TO ('2026-12-31 15:00:00+00') |     42161
 orders_default | DEFAULT                                                                  |         0
```

이 쿼리의 `pg_inherits`와 `pg_class`는 PostgreSQL 시스템 카탈로그입니다. 파티션 구조를 한눈에 점검하는 가장 기본적인 진단 쿼리이며, 운영에서도 "다음 달 파티션이 이미 만들어져 있는가"를 확인할 때 쓸 수 있습니다. 파티션 트리를 보려면 `pg_partition_tree('orders')` 함수도 있습니다.

```sql
SELECT relid::regclass, parentrelid::regclass, isleaf, level
FROM pg_partition_tree('orders');
```

## 파티션 키와 기본키 제약

앞서 기반 기술에서 본 대로, 파티션된 테이블의 유일성 제약은 파티션 키 열을 **반드시 포함**해야 합니다. 위 DDL에서 기본키를 `(order_id, ordered_at)`로 정의한 이유입니다. `order_id` 하나만 기본키로 지정하려고 하면 PostgreSQL이 거부합니다. 파티션 키가 `d`인 테이블에 `id`만 기본키로 지정해 직접 실행해 본 결과입니다.

```sql
CREATE TABLE bad (id bigint PRIMARY KEY, d date) PARTITION BY RANGE (d);
```

```text
ERROR:  unique constraint on partitioned table must include all partitioning columns
DETAIL:  PRIMARY KEY constraint on table "bad" lacks column "d" which is part of the partition key.
```

이유는 앞서 본 대로 인덱스가 파티션마다 따로 있기 때문입니다. 서로 다른 파티션에 같은 `id`가 들어와도 각 파티션의 인덱스는 서로를 모릅니다. 파티션 키를 제약에 포함하면 "같은 키 값은 같은 파티션에만 들어간다"는 사실을 이용해 각 파티션 안에서의 유일성만 검사해도 전체 유일성이 보장됩니다.

이 제약은 설계에 영향을 줍니다. 위 예시에서 `order_id`는 `IDENTITY`로 자동 증가하므로 사실상 유일하지만, DB가 이를 **강제**하는 것은 `(order_id, ordered_at)` 조합입니다. 외부 시스템이 `order_id`만으로 주문을 조회하는 경우 파티션 키 조건이 없으므로 모든 파티션의 인덱스를 훑게 됩니다. 이 경우를 대비해 주문 ID에 시간 정보를 담는 설계를 쓰기도 합니다. 이전에 다룬 UUIDv7 글이 이 맥락에서 참고가 됩니다. 주의할 점은 **외래키 제약**입니다. 파티션 테이블을 참조하는 외래키는 PostgreSQL 12부터 지원하지만 참조 대상의 유니크 키에 파티션 키가 포함되어야 하므로, 설계 초기에 확인하는 편이 안전합니다.

| 제약 | 파티션 테이블에서의 규칙 | 설계 시 영향 |
|---|---|---|
| PRIMARY KEY / UNIQUE | 파티션 키 열을 모두 포함해야 함 | 단일 ID 유일성을 DB가 강제할 수 없음 |
| 외래키(참조하는 쪽) | 파티션 테이블이 다른 테이블을 참조하는 것은 가능 | 일반 테이블 참조와 유사 |
| 외래키(참조되는 쪽) | PostgreSQL 12부터 지원, 참조 키가 유니크 규칙을 만족해야 함 | 참조 키에 파티션 키 포함 필요 |
| EXCLUDE 제약 | 파티션 키 포함 조건 적용 | 사용 제한이 큼 |

## 파티션 프루닝이 동작하는 조건

**파티션 프루닝(partition pruning)**은 쿼리 조건을 보고 읽을 필요가 없는 파티션을 계획 단계 또는 실행 단계에서 제외하는 최적화입니다. 파티셔닝이 쿼리를 빠르게 만든다면 그 이유의 거의 전부가 프루닝입니다. 같은 테이블에 두 가지 모양의 쿼리를 던져 비교했습니다.

먼저 파티션 키(`ordered_at`)에 범위 조건을 직접 걸었을 때입니다.

```sql
EXPLAIN SELECT count(*) FROM orders
WHERE ordered_at >= '2026-11-10+09' AND ordered_at < '2026-11-11+09';
```

```text
 Aggregate  (cost=969.59..969.60 rows=1 width=8)
   ->  Seq Scan on orders_2026_11 orders  (cost=0.00..966.00 rows=1435 width=0)
         Filter: ((ordered_at >= '2026-11-09 15:00:00+00'::timestamp with time zone) AND (ordered_at < '2026-11-10 15:00:00+00'::timestamp with time zone))
```

실행 계획에 `orders_2026_11` **하나만** 나옵니다. 10월, 12월, DEFAULT 파티션은 계획에서 사라졌습니다. 이것이 프루닝입니다. 이 실험은 인덱스를 만들기 전이라 파티션 안에서는 순차 스캔을 쓰지만, 그래도 읽는 범위는 전체의 약 3분의 1로 줄었습니다.

다음은 같은 날짜를 찾되 파티션 키에 **함수를 씌운** 쿼리입니다.

```sql
EXPLAIN SELECT count(*) FROM orders
WHERE date_trunc('day', ordered_at) = '2026-11-10+09';
```

```text
 Aggregate  (cost=2912.90..2912.91 rows=1 width=8)
   ->  Append  (cost=0.00..2911.27 rows=651 width=0)
         ->  Seq Scan on orders_2026_10 orders_1  ...
         ->  Seq Scan on orders_2026_11 orders_2  ...
         ->  Seq Scan on orders_2026_12 orders_3  ...
         ->  Seq Scan on orders_default orders_4  ...
```

이번에는 네 파티션이 모두 `Append` 아래에 나타났고, 총 비용(cost)도 약 3배(969 → 2,912)가 되었습니다. `date_trunc('day', ordered_at)`는 열 값을 가공한 식이라 PostgreSQL이 "이 식의 결과가 어느 파티션 구간에 속하는지"를 판단할 수 없기 때문입니다. 비용 숫자는 이 실험 환경의 옵티마이저 추정치이며 절대 시간이 아닙니다.

<figure class="article-figure"><img src="{{ '/assets/images/postgresql-range-partition-pruning-flow.svg' | relative_url }}" alt="부모 테이블 orders가 월별 파티션과 DEFAULT 파티션을 갖고 파티션 키 조건 쿼리는 한 파티션만 읽고 키를 가공한 조건은 모든 파티션을 읽는 흐름"><figcaption>그림. 범위 파티션 구조와 프루닝이 되는 쿼리·안 되는 쿼리의 차이. 이미지 출처: 직접 제작</figcaption></figure>

### 프루닝이 되는 조건과 깨지는 조건

경험적으로 정리하면 다음과 같습니다. 모두 위 실험과 PostgreSQL 공식 문서의 설명에 기반한 일반 원칙이며, 정확한 동작은 버전과 옵티마이저 판단에 따라 달라질 수 있으므로 반드시 `EXPLAIN`으로 확인해야 합니다.

| 조건 형태 | 프루닝 | 비고 |
|---|---|---|
| `ordered_at >= X AND ordered_at < Y` | 가능 | 가장 권장하는 형태 |
| `ordered_at = X` | 가능 | 등호 조건 |
| `date_trunc('day', ordered_at) = X` | 불가 | 열에 함수 적용, 범위 조건으로 바꿔야 함 |
| `ordered_at::date = X` | 불가(일반적으로) | 열 캐스팅도 가공에 해당 |
| 파티션 키 조건 없음 | 불가 | 모든 파티션 스캔 |
| 바인드 변수·서브쿼리 값 | 실행 시 프루닝 | 실행 단계에서 제외(`Subplans Removed`) |

날짜 하루를 찾으려면 `ordered_at >= '2026-11-10+09' AND ordered_at < '2026-11-11+09'`처럼 **키를 가공하지 않고 범위로 바꿔 써야** 합니다. 인덱스가 열 가공으로 못 쓰이는 문제와 같은 원리이므로 이미 익숙한 규칙입니다.

### 계획 시 프루닝과 실행 시 프루닝

위 실험은 조건 값이 리터럴(상수)이라 계획 단계에서 프루닝이 끝났습니다. 값이 바인드 변수(`$1`)이거나 서브쿼리 결과라면 계획 시점에는 모르므로 **실행 시 프루닝**이 동작합니다. 준비된 문장(prepared statement)에 제네릭 계획을 강제해 직접 확인한 결과입니다.

```sql
PREPARE q(timestamptz) AS
  SELECT count(*) FROM orders
  WHERE ordered_at >= $1 AND ordered_at < $1 + interval '1 day';
SET plan_cache_mode = force_generic_plan;
EXPLAIN (ANALYZE, COSTS OFF, TIMING OFF, SUMMARY OFF) EXECUTE q('2026-12-10+09');
```

```text
 Aggregate (actual rows=1 loops=1)
   ->  Append (actual rows=1440 loops=1)
         Subplans Removed: 2
         ->  Seq Scan on orders_2026_12 orders_1 (actual rows=1440 loops=1)
               Filter: ((ordered_at >= $1) AND (ordered_at < ($1 + '1 day'::interval)))
               Rows Removed by Filter: 40721
```

`Subplans Removed: 2`가 실행 시 프루닝의 표식입니다. 이 실험에서는 인덱스를 만들지 않았기 때문에 선택된 파티션 안에서도 `Rows Removed by Filter`가 큰 숫자로 나왔습니다. 실제 운영에서는 파티션 키 외의 조회 열에 인덱스를 붙여 이 필터링 비용을 줄입니다.

프루닝은 설정 `enable_partition_pruning`(기본 `on`)으로 켜고 끕니다. 아래는 이 설정을 일부러 끈 뒤 같은 쿼리를 실행한 결과로, 프루닝이 꺼지면 조건에 맞지 않는 12월·DEFAULT 파티션까지 `Append`에 포함됩니다. 실험 확인용일 뿐 운영 설정을 바꾸라는 뜻이 아닙니다.

```text
 Aggregate
   ->  Append
         ->  Seq Scan on orders_2026_11 orders_1
         ->  Seq Scan on orders_2026_12 orders_2
         ->  Seq Scan on orders_default orders_3
```

위 출력에서 10월 파티션이 없는 이유는 이 시점에 10월 파티션을 이미 분리(DETACH)해 두었기 때문입니다. 다음 절에서 다룹니다.

## ATTACH와 DETACH로 보관 주기 운영하기

파티셔닝의 가장 큰 운영 이득은 오래된 데이터를 **분리(detach)**하고 새 데이터 구간을 **부착(attach)**하는 작업이 행 단위가 아니라 파티션 단위로 끝난다는 점입니다.

### 오래된 파티션 분리하기

오래된 10월 파티션을 부모에서 떼어 냅니다.

```sql
ALTER TABLE orders DETACH PARTITION orders_2026_10;
```

분리된 `orders_2026_10`은 이제 독립된 일반 테이블입니다. 데이터는 그대로 있으므로 압축 백업, 별도 스키마로 이동, 아카이브 스토리지로의 덤프 등을 거친 뒤 `DROP TABLE`로 지우면 됩니다. 같은 규모의 `DELETE`와 달리 죽은 튜플이나 대량 WAL이 생기지 않습니다. 분리 직후 `pg_class`를 조회하면 테이블과 그 인덱스(기본키 인덱스, 보조 인덱스)가 독립 객체로 남아 있음을 확인할 수 있습니다.

기본 `DETACH PARTITION`은 부모 테이블에 `ACCESS EXCLUSIVE` 락을 잡으므로 트래픽이 많은 시간에는 대기가 길어질 수 있습니다. PostgreSQL 14부터는 `CONCURRENTLY` 옵션이 있어 더 약한 락으로 분리를 진행합니다. 다만 제약이 있습니다. 직접 시도한 결과, DEFAULT 파티션이 있는 상태에서는 이 옵션이 거부되었습니다.

```sql
ALTER TABLE orders DETACH PARTITION orders_2026_10 CONCURRENTLY;
```

```text
ERROR:  cannot detach partitions concurrently when a default partition exists
```

이 오류의 의미는 다음 절에서 설명합니다. `CONCURRENTLY`는 트랜잭션 블록 안에서 쓸 수 없고, 도중에 실패하면 "분리 중" 상태가 남을 수 있어 `ALTER TABLE ... DETACH PARTITION ... FINALIZE`로 마무리해야 하는 경우도 있습니다. 운영 절차에 넣기 전에 공식 문서의 제약 사항을 확인하고 테스트 환경에서 연습하십시오.

### 새 파티션 부착하기와 경계 검증

새 달이 오기 전에 다음 달 파티션을 미리 만들어 두어야 합니다. 가장 안전한 방법은 독립 테이블로 먼저 만들고 데이터를 준비한 뒤 `ATTACH PARTITION`으로 붙이는 것입니다. 붙이는 테이블에 파티션 범위를 벗어난 행이 하나라도 있으면 거부됩니다. 직접 만든 2027년 2월 행이 들어 있는 테이블을 1월 범위로 붙이려 한 결과입니다.

```sql
CREATE TABLE orders_2027_01 (LIKE orders INCLUDING ALL);
INSERT INTO orders_2027_01 (ordered_at, customer_id, amount) VALUES ('2027-02-01+09', 1, 1);
ALTER TABLE orders ATTACH PARTITION orders_2027_01
  FOR VALUES FROM ('2027-01-01+09') TO ('2027-02-01+09');
```

```text
ERROR:  partition constraint of relation "orders_2027_01" is violated by some row
```

PostgreSQL은 부착 전에 테이블 전체를 스캔해 모든 행이 범위 안인지 검사하며, 이 검사 동안 락을 잡습니다. 공식 문서는 부착 전에 파티션 범위와 같은 `CHECK` 제약을 미리 추가해 두면 이 검증 스캔을 생략할 수 있다고 설명합니다. 큰 테이블을 붙일 때 락 시간을 줄이는 기법이며, 이 글에서는 같은 이름의 테이블이 남아 있어 해당 시나리오의 성공 출력은 확인하지 못했습니다. 따라서 이 절차는 공식 문서 기준의 설명으로 이해하고, 적용 전에 테스트 환경에서 직접 확인하십시오.

범위가 겹치는 파티션도 거부됩니다. 12월 파티션과 겹치는 구간으로 새 파티션을 만들려 한 결과입니다.

```sql
CREATE TABLE orders_x PARTITION OF orders
  FOR VALUES FROM ('2026-12-15+09') TO ('2027-01-15+09');
```

```text
ERROR:  partition "orders_x" would overlap partition "orders_2026_12"
```

### 파티션 생성 자동화

새 파티션을 매월 손으로 만들면 언젠가 빠뜨리고, 빠뜨린 순간부터 해당 월 데이터는 DEFAULT 파티션으로 흘러들거나 삽입이 실패합니다. 그래서 운영에서는 스케줄러(cron, 쿼츠, 앱 배치)나 `pg_partman` 같은 확장으로 미리 만들기를 자동화합니다. 아래는 다음 달 파티션을 만드는 간단한 PL/pgSQL 예시입니다. 이 코드는 개념을 보여 주는 예시이며, 이 글에서 별도로 실행해 검증한 코드는 아닙니다.

```sql
-- 개념 예시: 다음 달 파티션이 없으면 만든다
DO $$
DECLARE
  next_start date := date_trunc('month', now() + interval '1 month')::date;
  next_end   date := (next_start + interval '1 month')::date;
  part_name  text := 'orders_' || to_char(next_start, 'YYYY_MM');
BEGIN
  IF to_regclass(part_name) IS NULL THEN
    EXECUTE format(
      'CREATE TABLE %I PARTITION OF orders FOR VALUES FROM (%L) TO (%L)',
      part_name, next_start::text || '+09', next_end::text || '+09');
  END IF;
END $$;
```

자동화에서 가장 중요한 것은 **감시**입니다. "다음 달 파티션이 만들어졌는가"를 모니터링하지 않으면 자동화가 조용히 실패해도 월초까지 아무도 모릅니다.

| 방식 | 장점 | 단점 |
|---|---|---|
| 수동 DDL | 단순 | 빠뜨릴 위험, 사람 의존 |
| 스케줄러 + SQL 스크립트 | 이해하기 쉽고 이식 가능 | 직접 오류 처리와 알람 구현 필요 |
| pg_partman 등 확장 | 생성·보관 정책을 설정으로 관리 | 확장 설치·버전 호환 관리 필요 |

## DEFAULT 파티션의 함정

DEFAULT 파티션은 어느 범위에도 맞지 않는 행을 받는 안전망입니다. 없으면 범위 밖 값을 삽입할 때 오류가 나는데, 있으면 조용히 DEFAULT로 들어갑니다. 안전해 보이지만 함정이 있습니다. 파티션 범위 밖인 2028년 1월 행을 넣어 확인했습니다.

```sql
INSERT INTO orders (ordered_at, customer_id, amount) VALUES ('2028-01-01+09', 1, 1);
SELECT tableoid::regclass, count(*) FROM orders GROUP BY 1 ORDER BY 1;
```

```text
    tableoid    | count
----------------+-------
 orders_2026_10 | 44640
 orders_2026_11 | 43200
 orders_2026_12 | 42161
 orders_default |     1
```

행이 오류 없이 `orders_default`로 들어갔습니다. 삽입이 성공하니 눈에 띄지 않지만 이 행은 **프루닝으로 항상 검사 대상에 포함되는** 곳에 쌓입니다. 앞서 본 실행 계획에서 `orders_default`가 매번 `Append`에 끼어 있던 것도 이 때문입니다. DEFAULT 파티션에는 어떤 범위든 들어올 수 있으므로 옵티마이저는 항상 포함시켜야 합니다.

더 큰 문제는 **DEFAULT 파티션에 쌓인 행이 새 파티션 생성을 막는다는 점**입니다. 다음 달 파티션을 만들려는데 DEFAULT 안에 그 범위에 해당하는 행이 이미 있으면 PostgreSQL이 충돌로 거부합니다. 또 앞서 본 대로 DEFAULT가 있으면 `DETACH ... CONCURRENTLY`를 쓸 수 없습니다. 그래서 DEFAULT 파티션은 "있으면 안전"이 아니라 **"비어 있어야 정상인 경보 장치"**로 다루는 것이 좋습니다. 주기적으로 `SELECT count(*) FROM orders_default`를 감시해 0이 아니면 알람을 내는 운영이 현실적입니다.

| 선택 | 장점 | 단점 |
|---|---|---|
| DEFAULT 파티션 없음 | 범위 밖 삽입이 즉시 오류로 드러남 | 파티션 미생성 시 서비스 쓰기 실패 위험 |
| DEFAULT 파티션 있음 | 쓰기가 막히지 않음 | 조용한 적체, 프루닝 효율 저하, 동시 분리 불가 |
| DEFAULT 있음 + 건수 감시 | 서비스 연속성과 감지를 절충 | 감시와 정리 절차 필요 |

어느 쪽이 맞는지는 서비스 성격에 달려 있습니다. 쓰기 실패가 치명적인 서비스는 DEFAULT를 두고 감시하고, 데이터 정합성이 더 중요한 곳은 DEFAULT 없이 파티션 자동 생성을 이중으로 감시하는 식입니다.

## 인덱스·통계·VACUUM과 파티션

파티션된 부모 테이블에 인덱스를 만들면 PostgreSQL이 모든 기존 파티션과 앞으로 만들 파티션에 같은 인덱스를 자동으로 붙입니다. 실제로 `CREATE INDEX ON orders (customer_id, ordered_at);`를 실행했을 때, 분리된 `orders_2026_10`에도 `orders_2026_10_customer_id_ordered_at_idx`라는 파티션 단위 인덱스가 존재했고 분리 뒤에도 그 인덱스가 테이블과 함께 남았습니다. 각 파티션의 인덱스가 작고, 파티션을 분리·삭제할 때 인덱스도 함께 사라지므로 앞서 본 인덱스 비대 문제도 파티션 단위로 쪼개집니다.

운영 측면에서 정리할 점은 다음과 같습니다.

- **통계 수집**: `ANALYZE`는 파티션별로 통계를 모으지만, 부모 테이블에 대한 통계는 자동 `autovacuum`이 수집하지 않으므로 부모에 대한 `ANALYZE orders`를 별도로 실행해야 합니다. 이 글의 실험에서도 `ANALYZE orders`를 직접 실행했습니다. 부모 통계는 파티션 전체를 가로지르는 조인 계획 등에 쓰입니다.
- **VACUUM**: autovacuum은 파티션을 각각 독립 테이블로 취급합니다. 오래되어 변경이 없는 파티션은 vacuum 대상에서 사실상 빠지고, 쓰기가 몰리는 최신 파티션만 집중적으로 관리됩니다. 앞서 다룬 autovacuum 글에서 본 "변경량 기준 트리거"가 파티션별로 적용되는 셈입니다.
- **크기 모니터링**: 파티션별 크기를 확인하면 편중이나 폭증을 쉽게 알 수 있습니다.

```sql
SELECT c.relname, pg_size_pretty(pg_total_relation_size(c.oid)) AS total_size
FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
WHERE i.inhparent = 'orders'::regclass ORDER BY 1;
```

```text
    relname     | total_size
----------------+------------
 orders_2026_11 | 5256 kB
 orders_2026_12 | 5136 kB
 orders_default | 40 kB
```

위 크기는 인덱스(기본키와 보조 인덱스)를 포함한 파티션별 합계이며 이 실험 데이터 기준입니다.

## 파티셔닝이 만드는 새 비용

파티셔닝은 공짜가 아닙니다. 파티션 수가 늘수록 옵티마이저가 계획 단계에서 살펴볼 대상이 늘어 **계획 시간(planning time)**이 길어집니다. 짧은 쿼리를 초당 수천 번 실행하는 OLTP(Online Transaction Processing, 온라인 트랜잭션 처리) 서비스에서 파티션이 수천 개라면 이 오버헤드가 눈에 띌 수 있습니다. 또한 파티션 하나당 파일(테이블과 인덱스)이 늘어 카탈로그와 파일 시스템 관리 부담이 생깁니다. PostgreSQL 공식 문서도 "너무 많은 파티션은 계획 시간과 메모리 사용을 증가시킨다"고 경고합니다.

| 비용 항목 | 내용 | 완화 방법 |
|---|---|---|
| 계획 시간 증가 | 파티션 수에 비례해 계획 단계 작업 증가 | 파티션 단위를 월·주 등으로 굵게, 보관 기간 제한 |
| 관리 자동화 필요 | 생성·삭제·감시 절차가 있어야 함 | 스케줄러 또는 확장과 모니터링 |
| 제약 제한 | 유일성에 파티션 키 포함 필요 | 설계 초기에 ID·참조 구조 확정 |
| 파티션 간 이동 | 키 값이 바뀌어 다른 파티션으로 가는 UPDATE는 삭제 후 삽입처럼 동작 | 파티션 키는 변하지 않는 열로 선택 |
| 쿼리 규율 | 키 조건 없는 쿼리는 이득이 없음 | 쿼리 리뷰와 `EXPLAIN` 점검 |

이 글에서는 파티션 수에 따른 계획 시간을 직접 측정하지 않았습니다. 정확한 임계 개수는 하드웨어, 쿼리 모양, PostgreSQL 버전에 달려 있으므로 일반 숫자를 제시하기보다 자신의 환경에서 `EXPLAIN (ANALYZE)`의 `Planning Time`을 측정해 판단하는 방법을 권합니다.

## 업무 예시: 주문 이력의 13개월 보관 정책

가상의 요구사항을 하나 가정합니다. "주문 이력은 13개월간 온라인 조회가 가능해야 하고, 그 이전 데이터는 월 단위로 아카이브 후 삭제한다. 대부분의 조회는 최근 1개월 범위의 기간 조회다." 이 요구사항에 파티셔닝을 적용하는 설계 순서는 다음과 같습니다.

1. **키 선택**: 보관·삭제 단위가 월이고 조회 조건이 기간이므로 `ordered_at` 월별 RANGE.
2. **유일성 설계**: 기본키는 `(order_id, ordered_at)`. 외부에 노출하는 주문 번호는 생성 시각 정보를 담거나 별도 조회 테이블을 둔다.
3. **월간 절차**: 월초 전에 다음 달 파티션 생성, 월초에 13개월 이전 파티션을 분리해 아카이브 후 삭제.
4. **감시**: ① 다음 달 파티션 존재 여부, ② `orders_default` 행 수, ③ 파티션별 크기 추이.
5. **쿼리 규칙**: 날짜 조회는 `>= AND <` 범위로 쓰고 열을 가공하지 않는다. 리뷰에서 `EXPLAIN`으로 읽은 파티션 수를 확인한다.

아카이브 절차를 단계로 쓰면 다음과 같습니다. 단, 이 절차는 이 글의 가상 요구사항에 맞춘 설계 예시이며 운영에서 검증한 절차가 아닙니다.

```sql
-- 1) 13개월 전 파티션 분리 (DEFAULT 파티션이 없거나 비어 있다면 CONCURRENTLY 고려)
ALTER TABLE orders DETACH PARTITION orders_2025_11;

-- 2) 분리된 테이블을 덤프 등으로 아카이브 (OS 명령 예시)
--    pg_dump -t orders_2025_11 -Fc -f orders_2025_11.dump dbname

-- 3) 아카이브가 확인되면 삭제
DROP TABLE orders_2025_11;
```

`DROP TABLE`은 되돌릴 수 없으므로 아카이브 파일의 무결성(복원 테스트 포함)을 확인한 다음 실행해야 합니다. 같은 보관 정책을 `DELETE`로 구현했을 때와 비교하면, 파티션 방식은 삭제 시간이 데이터량에 거의 비례하지 않고 죽은 튜플이 남지 않는다는 이점이 있습니다. 그렇다고 숫자로 "몇 배 빠르다"고 말할 수는 없습니다. 이 글에서는 `DELETE`와 `DROP`의 시간 비교를 측정하지 않았기 때문입니다.

## 진단과 점검 쿼리 모음

운영 중 파티션 상태를 점검하는 데 바로 쓸 수 있는 쿼리를 모았습니다. 앞서 소개한 쿼리들을 용도별로 묶은 것입니다.

```sql
-- 1) 부모별 파티션 목록과 경계
SELECT c.relname, pg_get_expr(c.relpartbound, c.oid) AS bound
FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid
WHERE i.inhparent = 'orders'::regclass ORDER BY 1;

-- 2) DEFAULT 파티션에 쌓인 행이 있는가 (0이어야 정상)
SELECT count(*) FROM orders_default;

-- 3) 어느 파티션에 행이 몇 개 있는가
SELECT tableoid::regclass AS partition, count(*)
FROM orders GROUP BY 1 ORDER BY 1;

-- 4) 쿼리가 몇 개 파티션을 읽는가 (Append 아래 항목 수 확인)
EXPLAIN SELECT count(*) FROM orders
WHERE ordered_at >= '2026-12-01+09' AND ordered_at < '2026-12-08+09';
```

`tableoid::regclass`는 행이 실제로 저장된 파티션 이름을 알려 주는 편리한 숨은 열입니다. 위 3번 쿼리는 이 글의 실험에서 파티션별 행 수를 보는 데 실제로 쓴 것입니다. 운영 테이블에서는 행 수가 크면 `count(*)`가 오래 걸릴 수 있으므로, 대형 파티션에는 `reltuples` 추정치나 샘플링을 우선 고려하십시오.

## 적용 전 점검 체크리스트

1. 대부분의 주요 쿼리가 파티션 키에 범위 또는 등호 조건을 거는가?
2. 보관·삭제 단위와 파티션 단위가 일치하는가?
3. 유일성 제약에 파티션 키를 넣어도 업무가 성립하는가? 외래키 참조 구조는 확인했는가?
4. 파티션 생성 자동화와 "다음 달 파티션 존재" 감시가 준비되었는가?
5. DEFAULT 파티션의 유무와 감시 방법을 정했는가?
6. 파티션 개수가 수백 개를 넘지 않는지, 넘는다면 계획 시간을 측정했는가?
7. `DETACH`의 락 영향을 운영 시간대와 맞춰 검토했는가? `CONCURRENTLY` 제약을 확인했는가?
8. 대상 PostgreSQL 버전의 공식 문서에서 기능 차이(예: 외래키, CONCURRENTLY 지원 버전)를 확인했는가?

## 한계와 적용 기준 Q&A

### Q. 이미 큰 일반 테이블을 파티션 테이블로 바꿀 수 있나요?

A. 일반 테이블에 `PARTITION BY`를 직접 붙이는 변환은 지원되지 않습니다. 새 파티션 테이블을 만들고 데이터를 옮기거나, 기존 테이블을 첫 파티션으로 `ATTACH`하는 방식을 씁니다. 대용량이면 락, 다운타임, 이중 쓰기 기간이 필요하므로 마이그레이션 계획을 별도로 세워야 합니다. 이 글에서는 이 변환을 직접 수행해 보지 않았으므로 절차를 제시하지 않습니다.

### Q. 파티션을 많이 만들면 항상 더 빠른가요?

A. 아닙니다. 파티션이 많을수록 프루닝이 줄여 주는 읽기 범위는 작아질 수 있지만 계획 시간과 관리 비용은 늘어납니다. 파티션 크기를 데이터 보관 정책과 조회 패턴에 맞는 적당한 수준으로 유지하는 것이 목표입니다. 정확한 균형점은 환경마다 달라서 일반 규칙으로 정하기 어렵고 직접 측정해야 합니다.

### Q. 인덱스만 잘 걸면 파티셔닝이 필요 없지 않나요?

A. 조회 성능 측면에서는 그럴 때가 많습니다. 잘 설계된 인덱스만으로 충분한 테이블에 파티셔닝을 추가하면 복잡도만 늘 수 있습니다. 파티셔닝이 확실히 이득인 것은 **대량 삭제·보관**과 **유지보수 단위 분할**입니다. 조회 최적화가 목적이라면 먼저 인덱스와 쿼리 개선을 시도하고, 그래도 부족하며 키 조건이 일관될 때 파티셔닝을 검토하십시오.

### Q. 파티션 키 값을 UPDATE하면 어떻게 되나요?

A. 키 값이 바뀌어 새 값이 다른 파티션의 범위에 속하면 PostgreSQL 11부터 행이 자동으로 이동합니다. 다만 내부적으로는 한 파티션에서 삭제하고 다른 파티션에 삽입하는 것과 같은 비용이 듭니다. 이 글에서 이동 동작을 직접 실행해 확인하지는 않았습니다. 설계 관점에서는 주문 일시처럼 한번 정해지면 바뀌지 않는 열을 키로 고르는 것이 안전합니다.

### Q. 해시·리스트 파티션은 이 글의 방식과 어떻게 다른가요?

A. 파티션 프루닝, 유일성 제약, ATTACH/DETACH의 기본 원리는 같습니다. 다만 해시는 보관 주기 관리에 쓸 수 없고 리스트는 값 목록 관리가 필요합니다. 이 글의 실행 예시는 모두 범위 파티션이며 해시·리스트는 실행해 보지 않았으므로, 해당 방식을 쓸 때는 공식 문서의 문법과 제약을 확인해야 합니다.

### Q. 이 글의 수치로 운영 성능을 판단해도 되나요?

A. 안 됩니다. 이 글의 비용(cost)과 크기는 가상의 13만 건 데이터와 단일 임시 인스턴스에서 나온 숫자입니다. 프루닝의 "개념적 효과"(읽는 파티션 수가 줄어든다)는 일반적이지만 절대 속도는 환경에 따라 완전히 다릅니다. 도입 전에 실제 데이터 규모와 쿼리로 `EXPLAIN (ANALYZE, BUFFERS)`를 측정하십시오.

<h3 class="references-heading">참고 자료</h3>

- [PostgreSQL 공식 문서: Table Partitioning](https://www.postgresql.org/docs/current/ddl-partitioning.html)
- [PostgreSQL 공식 문서: ALTER TABLE (ATTACH PARTITION / DETACH PARTITION)](https://www.postgresql.org/docs/current/sql-altertable.html)
- [PostgreSQL 공식 문서: CREATE TABLE (PARTITION BY, PARTITION OF)](https://www.postgresql.org/docs/current/sql-createtable.html)
- [PostgreSQL 공식 문서: Partition Pruning 관련 설정 enable_partition_pruning](https://www.postgresql.org/docs/current/runtime-config-query.html#GUC-ENABLE-PARTITION-PRUNING)
- [PostgreSQL 공식 문서: Using EXPLAIN](https://www.postgresql.org/docs/current/using-explain.html)
- [PostgreSQL 공식 문서: System Information Functions (pg_partition_tree)](https://www.postgresql.org/docs/current/functions-info.html)
- [PostgreSQL 공식 문서: Routine Vacuuming](https://www.postgresql.org/docs/current/routine-vacuuming.html)
