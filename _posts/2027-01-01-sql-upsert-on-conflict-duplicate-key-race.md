---
layout: post
title: "duplicate key 오류와 중복 INSERT 막기: UPSERT 입문, ON CONFLICT·MERGE·ON DUPLICATE KEY UPDATE의 차이"
categories: [DBA]
tags: [dba, sql, upsert, postgresql, mysql, on-conflict, merge, on-duplicate-key-update, replace-into, error-23505, error-1062, unique-constraint, race-condition, deadlock]
description: "먼저 조회하고 없을 때만 INSERT했는데도 duplicate key value violates unique constraint(23505)나 Duplicate entry(1062)가 나는 이유와 해결법을 정리합니다. PostgreSQL 19의 ON CONFLICT와 MERGE, MySQL 8.4의 ON DUPLICATE KEY UPDATE와 REPLACE를 동시 접속으로 실행해 결과를 비교하고, 번호 건너뜀·WAL·교착 상태 같은 운영 비용과 중복이 쌓인 테이블을 고치는 절차까지 다룹니다."
---

## 먼저 답하기

### Q. 있는지 먼저 조회하고 없을 때만 INSERT했는데 왜 `duplicate key` 오류가 나나요?

조회와 INSERT 사이에 다른 세션이 같은 값을 넣었기 때문입니다. 두 세션이 동시에 조회하면 둘 다 "없다"는 답을 받고, 둘 다 INSERT합니다. 코드를 꼼꼼히 짜는 것으로는 이 틈이 사라지지 않습니다. **유니크 제약을 두고, 확인과 저장을 한 문장으로 처리하는 UPSERT**를 쓰세요. PostgreSQL은 `INSERT ... ON CONFLICT`, MySQL은 `INSERT ... ON DUPLICATE KEY UPDATE`입니다.

### Q. 표준 SQL인 `MERGE`를 쓰면 되지 않나요?

PostgreSQL에서는 동시 INSERT 문제가 그대로 남습니다. 이 글의 실습에서 같은 키를 동시에 넣자 `MERGE`는 23505 오류로 실패했고 `ON CONFLICT`는 성공했습니다. `MERGE`는 여러 행을 한꺼번에 맞추는 동기화 작업에 어울립니다.

### Q. MySQL의 `REPLACE INTO`가 더 짧은데 써도 되나요?

기존 행을 **지우고** 새로 넣는 문장이라 위험합니다. 적지 않은 컬럼은 기본값으로 돌아갑니다. 실습에서는 외래 키로 연결된 주문까지 함께 삭제되었습니다. 갱신이 목적이라면 `ON DUPLICATE KEY UPDATE`를 쓰세요.

### Q. 실행 결과는 직접 돌려 본 것인가요?

PostgreSQL과 MySQL 결과는 직접 실행한 것입니다. Ubuntu 24.04 샌드박스(CPU 4개)에서 Docker 공식 이미지 PostgreSQL 19.0과 MySQL 8.4.13을 기본 설정으로 띄웠고, 버전 차이는 PostgreSQL 18 이미지로 확인했습니다. 동시 실행은 Python 드라이버로 여러 연결을 열어 만들었습니다. 서버와 클라이언트가 한 기계에 있으므로 시간 수치는 운영 성능의 근거가 아닙니다. Oracle과 Tibero 부분은 공식 문서 기반이며 직접 실행하지 않았습니다.

## 먼저 알아둘 기반 기술

UPSERT(업서트)는 UPDATE와 INSERT를 합친 말로, 있으면 고치고 없으면 넣는 동작입니다. 문법은 짧지만 "누가 중복을 판정하는가"와 "동시에 오면 누가 기다리는가"를 알아야 결과를 예측할 수 있습니다. 가장 아래 개념부터 쌓아 보겠습니다.

### 유니크 제약과 유니크 인덱스

유니크 제약(unique constraint)은 지정한 컬럼 조합에 같은 값이 두 번 들어오지 못하게 하는 약속입니다. 데이터베이스는 이 약속을 유니크 인덱스(unique index), 즉 값을 정렬해 둔 찾아보기 구조로 지킵니다. 극장의 좌석표와 같습니다. 직원끼리 "아까 그 자리 비었던데"라고 말로 확인하면 이중 판매가 생기지만, 좌석표 한 장에 표시하게 하면 두 번째 표시는 거부됩니다.

이 글에서는 하루 단위로 상품 조회수를 모으는 테이블을 씁니다. `(view_date, product_id)` 조합이 중복 판정 기준입니다.

```sql
CREATE TABLE daily_view (
  id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  view_date  date   NOT NULL,
  product_id int    NOT NULL,
  views      int    NOT NULL DEFAULT 0,
  CONSTRAINT daily_view_uq UNIQUE (view_date, product_id)
);
```

UPSERT는 스스로 중복을 찾지 않고 이 유니크 인덱스에 판정을 맡깁니다. 이 개념은 아래 「조회하고 넣으면 왜 중복이 생길까」 절에서 제약이 있을 때와 없을 때의 차이로, 「ON CONFLICT에서 자주 만나는 오류」 절에서 충돌 대상을 고르는 기준으로 쓰입니다.

### 트랜잭션과 아직 커밋되지 않은 행

트랜잭션(transaction)은 전부 반영되거나 전부 취소되는 작업 묶음입니다. 커밋(commit)은 확정, 롤백(rollback)은 취소입니다. 커밋 전의 행은 다른 세션의 조회에 보이지 않습니다. 하지만 유니크 인덱스는 그 행이 "들어오는 중"이라는 사실을 압니다.

좌석표로 치면 누군가 결제 창을 띄워 둔 좌석입니다. 뒤에 온 사람은 결제가 끝날지 취소될지 기다려야 합니다. PostgreSQL 공식 문서도 충돌하는 행이 아직 커밋되지 않았다면 뒤에 온 쪽이 그 트랜잭션의 결과를 기다린다고 설명합니다. 이 개념은 「조회하고 넣으면 왜 중복이 생길까」 절과 「ON CONFLICT로 한 문장에 끝내기」 절에서 두 번째 세션이 멈추는 이유로 쓰입니다.

### 스냅샷과 격리 수준

스냅샷(snapshot)은 "이 시점까지 커밋된 것만 본다"고 정한 기준 사진입니다. 격리 수준(isolation level)은 그 사진을 언제 찍을지 정합니다. PostgreSQL의 기본값인 Read Committed는 문장마다 새로 찍습니다. MySQL InnoDB(기본 저장 엔진)의 기본값인 Repeatable Read는 트랜잭션의 첫 조회 때 찍은 사진을 계속 씁니다.

그래서 유니크 인덱스는 "있다"고 하는데 조회는 "없다"고 하는 순간이 생깁니다. 사진을 찍은 뒤에 들어온 행이기 때문입니다. 이 어긋남을 모르면 뒤에 나올 "INSERT는 충돌이라는데 SELECT는 0행"이라는 결과가 버그처럼 보입니다. 이 개념은 「MERGE가 ON CONFLICT를 대신하지 못하는 이유」 절과 「이미 있는 행의 번호를 돌려받기」 절에서 쓰입니다.

### 행 잠금과 교착 상태

행 잠금(row lock)은 한 트랜잭션이 고치는 행을 다른 트랜잭션이 동시에 고치지 못하게 하는 장치입니다. 커밋이나 롤백 때까지 유지됩니다. 교착 상태(deadlock)는 두 트랜잭션이 서로가 쥔 잠금을 기다려 영원히 멈추는 상황입니다. A가 1번을 쥐고 2번을, B가 2번을 쥐고 1번을 기다리는 식입니다.

데이터베이스는 교착을 발견하면 한쪽을 오류로 끝냅니다. PostgreSQL은 40P01, MySQL은 1213입니다. 한 행만 다루는 UPSERT 한 번으로는 드물지만, 수백 행을 한 문장으로 처리하면 잠금도 수백 개가 됩니다. 이 개념은 「MySQL에서 조심할 네 가지」 절과 「업무 예시: 조회수를 모아 한꺼번에 반영하기」 절에서 쓰입니다.

### 시퀀스와 자동 증가 번호

시퀀스(sequence)는 새 번호를 하나씩 나눠 주는 객체입니다. PostgreSQL의 `IDENTITY` 컬럼이 내부에서 사용하고, MySQL에는 비슷한 역할의 `AUTO_INCREMENT`가 있습니다. 은행의 번호표 기계처럼, 뽑은 번호표는 볼일을 보지 않고 나가도 기계로 돌아가지 않습니다.

여러 세션이 서로 기다리지 않고 번호를 받게 하려는 설계입니다. 그 대가로 번호에 빈칸이 생깁니다. UPSERT는 충돌을 알기 전에 번호부터 뽑을 수 있어 빈칸이 특히 많습니다. 이 개념은 「UPSERT가 남기는 운영 비용」 절에서 번호가 빨리 소진되는 이유로 쓰입니다.

### WAL과 죽은 행

WAL(Write-Ahead Logging, 미리 쓰기 로그)은 PostgreSQL이 변경 내용을 데이터 파일보다 먼저 적는 기록입니다. 장애 복구와 복제에 쓰이므로, WAL이 늘면 디스크 쓰기와 복제 전송량도 늘어납니다. 또 PostgreSQL의 UPDATE는 원래 자리를 덮지 않고 새 버전의 행을 만듭니다. 남은 옛 버전을 죽은 행(dead tuple)이라 하고, 나중에 VACUUM이 치웁니다.

장부의 숫자를 고칠 때 지우개를 쓰지 않고 새 줄을 적는 방식입니다. 그래서 값이 똑같아도 UPDATE를 실행하면 줄이 하나 늘어납니다. 이 개념은 「UPSERT가 남기는 운영 비용」 절에서 바뀐 것이 없는 동기화가 비싼 이유로 쓰입니다.

### 기반 개념 연결 지도

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
|---|---|---|
| 유니크 제약과 유니크 인덱스 | 조회하고 넣으면 왜 중복이 생길까 | 오류로 막힐지 조용히 중복될지 결정 |
| 트랜잭션과 아직 커밋되지 않은 행 | ON CONFLICT로 한 문장에 끝내기 | 뒤에 온 세션이 기다리는 이유 |
| 유니크 제약과 유니크 인덱스 | ON CONFLICT에서 자주 만나는 오류 | 충돌 대상을 찾는 기준 |
| 스냅샷과 격리 수준 | MERGE가 ON CONFLICT를 대신하지 못하는 이유 | 매칭 판정과 실제 충돌의 어긋남 |
| 스냅샷과 격리 수준 | 이미 있는 행의 번호를 돌려받기 | 충돌한 행이 조회되지 않는 이유 |
| 행 잠금과 교착 상태 | MySQL에서 조심할 네 가지 | UPSERT끼리 교착이 나는 이유 |
| 시퀀스와 자동 증가 번호 | UPSERT가 남기는 운영 비용 | 번호 건너뜀과 소진 |
| WAL과 죽은 행 | UPSERT가 남기는 운영 비용 | 무변경 갱신의 비용 |
| 행 잠금과 교착 상태 | 업무 예시: 조회수를 모아 한꺼번에 반영하기 | 키를 정렬하는 이유 |
| 유니크 제약과 유니크 인덱스 | 이미 중복이 쌓인 테이블에 제약 넣기 | 제약 생성이 실패하는 이유 |
| 유니크 제약과 유니크 인덱스 | 목적과 제품에 따른 선택 기준 | 모든 방식의 공통 전제 |
| 트랜잭션과 아직 커밋되지 않은 행 | 한계와 적용 기준 Q&A | 오류 뒤 트랜잭션 처리 |

## 조회하고 넣으면 왜 중복이 생길까

많은 코드가 "조회해서 있으면 UPDATE, 없으면 INSERT"로 짜여 있습니다. 혼자 테스트하면 항상 맞습니다. 8개 연결이 상품 5개의 조회수를 1씩, 모두 2,400번 올리게 해 봤습니다. 각 시도는 별도 트랜잭션이고 실패한 시도는 재시도하지 않았습니다.

```python
# 문제가 있는 방식 (트랜잭션 하나의 내용)
r = conn.execute("SELECT views FROM daily_view WHERE view_date=%s AND product_id=%s", (d, k)).fetchone()
if r is None:
    conn.execute("INSERT INTO daily_view(view_date, product_id, views) VALUES (%s, %s, 1)", (d, k))
else:
    conn.execute("UPDATE daily_view SET views=%s WHERE view_date=%s AND product_id=%s", (r[0] + 1, d, k))
```

세 번 반복한 결과입니다.

| 방식 | 기대 합계 | 실제 합계 (3회) | 23505 오류 (3회) |
|---|---|---|---|
| 조회 후 INSERT/UPDATE | 2,400 | 1,454 / 1,422 / 1,432 | 2 / 3 / 4건 |
| `MERGE` | 2,400 | 2,398 / 2,398 / 2,398 | 2 / 2 / 2건 |
| `ON CONFLICT DO UPDATE` | 2,400 | 2,400 / 2,400 / 2,400 | 0건 |

첫 줄에서 더 무서운 것은 몇 건의 오류가 아니라 **오류 없이 사라진 약 950건**입니다. 두 세션이 같은 값 10을 읽고 각각 11을 써서 한 번이 묻혔습니다. 이를 갱신 손실(lost update)이라고 합니다. 오류 로그만 보고 "가끔 두세 건 실패하네"라고 판단하면 큰 문제를 놓칩니다.

### 한 문장으로 합쳐도 WHERE NOT EXISTS로는 부족하다

조회와 INSERT를 한 문장에 넣으면 괜찮을 것 같지만 그렇지 않습니다.

```sql
INSERT INTO daily_view (view_date, product_id, views)
SELECT DATE '2027-01-01', 7, 1
WHERE NOT EXISTS (
  SELECT 1 FROM daily_view
  WHERE view_date = DATE '2027-01-01' AND product_id = 7
);
```

세션 A가 이 문장을 실행하고 커밋하지 않은 동안 세션 B도 실행했습니다. 기반 기술에서 본 유니크 제약이 있느냐에 따라 결과가 갈렸습니다.

```text
[유니크 제약 있음] B는 A를 기다림 -> A가 커밋 -> B: 23505 duplicate key value violates unique constraint
[유니크 제약 없음] B는 기다리지 않고 성공   -> 테이블: (id=1, 상품 7, 1), (id=2, 상품 7, 1)
```

제약이 없으면 오류도 대기도 없이 중복 행이 생깁니다. 즉 **23505 오류는 문제의 원인이 아니라 중복을 막아 준 결과**입니다. 오류가 귀찮다고 제약을 없애면 안 됩니다.

## ON CONFLICT로 한 문장에 끝내기

PostgreSQL은 9.5부터 `INSERT ... ON CONFLICT`를 제공합니다. 충돌 기준이 되는 컬럼과, 충돌했을 때 할 일을 함께 적습니다.

```sql
INSERT INTO daily_view AS d (view_date, product_id, views)
VALUES (DATE '2027-01-01', 7, 1)
ON CONFLICT (view_date, product_id)
DO UPDATE SET views = d.views + excluded.views
RETURNING id, views, old.views AS old_views, (old.id IS NULL) AS inserted;
```

- `d`는 이미 저장되어 있는 행입니다.
- `excluded`는 넣으려다 충돌한 새 행을 가리키는 특별한 이름입니다.
- `old`는 갱신 전 값입니다. PostgreSQL 18부터 `RETURNING`에 쓸 수 있고, 새로 넣은 행이면 NULL입니다.

이미 조회수 1이 있는 7번 상품과 처음 나온 8번 상품으로 실행한 결과입니다.

```text
 id | views | old_views | inserted
----+-------+-----------+----------
  1 |     2 |         1 | f          <- 7번: 갱신
  4 |     1 |           | t          <- 8번: 새로 삽입 (번호가 2가 아닌 이유는 뒤에서)
```

공식 문서는 `DO UPDATE`가 독립적인 다른 오류가 없는 한 동시성이 높아도 INSERT나 UPDATE 중 하나를 보장한다고 적고 있습니다. 앞의 표에서 합계가 정확히 2,400이었던 이유입니다.

### 상대가 커밋하지 않았을 때

기반 기술에서 본 "아직 커밋되지 않은 행"이 있으면 어떻게 되는지 두 세션으로 확인했습니다.

<figure class="article-figure"><img src="{{ '/assets/images/sql-upsert-concurrent-insert-timeline.svg' | relative_url }}" alt="세션 A가 커밋하지 않은 키를 세션 B가 넣으려다 대기하고, A가 커밋한 뒤 조회 후 INSERT와 MERGE는 23505 오류, DO UPDATE는 갱신, DO NOTHING은 0행, DO SELECT는 기존 행 반환으로 갈리는 흐름"><figcaption>같은 키를 동시에 넣을 때 문장별로 달라지는 결과. 이미지 출처: 직접 제작</figcaption></figure>

B가 멈춰 있는 동안 `pg_stat_activity`를 보면 이유가 나옵니다.

```sql
SELECT pid, wait_event_type, wait_event, pg_blocking_pids(pid) AS blocked_by, query
FROM pg_stat_activity
WHERE wait_event_type = 'Lock';
```

실습에서 B의 대기 이벤트는 `Lock / transactionid`였습니다. A가 커밋하자 B는 A의 행을 갱신해 조회수가 2가 되었고, A가 롤백하자 B가 새 행을 넣었습니다. **UPSERT도 기다립니다.** UPSERT 뒤에 외부 API 호출을 넣고 커밋을 미루면, 같은 키를 쓰는 다른 요청이 그 시간만큼 멈춥니다. UPSERT는 트랜잭션의 뒤쪽에 두고 바로 커밋하세요.

### 늦게 도착한 옛 데이터가 새 값을 덮지 않게 하기

메시지는 순서가 바뀌어 도착할 수 있습니다. 10시 5분 가격이 저장된 뒤 10시 0분 가격이 늦게 오면, 무조건 덮어쓰는 UPSERT는 값을 되돌려 버립니다. `WHERE`로 막습니다.

```sql
CREATE TABLE price (product_id int PRIMARY KEY, price int, src_at timestamptz);
INSERT INTO price VALUES (1, 900, '2027-01-01 10:05+09');

INSERT INTO price AS p VALUES (1, 1000, '2027-01-01 10:00+09')
ON CONFLICT (product_id)
DO UPDATE SET price = excluded.price, src_at = excluded.src_at
WHERE p.src_at < excluded.src_at
RETURNING *;
```

```text
 product_id | price | src_at
------------+-------+--------
(0 rows)

INSERT 0 0
```

가격은 900으로 남았습니다. 여기서 `INSERT 0 0`은 실패가 아니라 조건에 맞지 않아 건너뛰었다는 뜻입니다. 애플리케이션이 0행을 오류로 처리하지 않게 하세요.

MySQL의 `ON DUPLICATE KEY UPDATE`에는 이런 `WHERE`가 없어서 값마다 조건을 넣습니다. `src_at`이 `DATETIME`인 같은 표로 실행했습니다. 이때 **적는 순서**가 결과를 바꿉니다.

```sql
-- 올바른 순서: 비교에 쓰는 src_at을 마지막에 바꾼다
INSERT INTO price VALUES (1, 1100, '2027-01-01 10:10') AS n
ON DUPLICATE KEY UPDATE
  price  = IF(n.src_at > price.src_at, n.price, price.price),
  src_at = GREATEST(n.src_at, price.src_at);
```

이 순서로는 10시 10분의 1,100이 제대로 반영되었습니다. 두 줄을 바꿔 `src_at`을 먼저 적고 10시 20분의 1,200을 넣자, 시각만 10시 20분이 되고 가격은 1,100에 머물렀습니다. 앞에서 이미 바뀐 `src_at`을 뒤의 `IF`가 읽었기 때문입니다. MySQL 문서도 `UPDATE`의 대입은 대체로 왼쪽부터 처리되고, 뒤의 식은 이미 바뀐 값을 본다고 설명하며 이 점이 표준 SQL과 다르다고 밝힙니다.

## ON CONFLICT에서 자주 만나는 오류

### 42P10: 일치하는 유니크 제약이 없다

```sql
INSERT INTO daily_view (view_date, product_id, views) VALUES (DATE '2027-01-01', 7, 1)
ON CONFLICT (product_id) DO UPDATE SET views = excluded.views;
-- ERROR:  there is no unique or exclusion constraint matching the ON CONFLICT specification
```

괄호 안 컬럼은 유니크 인덱스의 컬럼 구성과 정확히 맞아야 합니다. 순서는 상관없지만 일부만 적으면 안 됩니다. 조건이 붙은 부분 유니크 인덱스(partial unique index)는 조건까지 적어야 찾습니다. "회원당 활성 쿠폰 하나"를 지키는 인덱스로 확인했습니다.

```sql
CREATE TABLE coupon (id int GENERATED ALWAYS AS IDENTITY, member_id int, active bool, memo text);
CREATE UNIQUE INDEX coupon_one_active ON coupon (member_id) WHERE active;
INSERT INTO coupon (member_id, active, memo) VALUES (1, true, 'x');

-- 실패(42P10): ON CONFLICT (member_id)
-- 성공: 인덱스의 조건을 함께 적는다
INSERT INTO coupon (member_id, active, memo) VALUES (1, true, 'y')
ON CONFLICT (member_id) WHERE active
DO UPDATE SET memo = excluded.memo;
```

### 21000: 한 문장 안에서 같은 행을 두 번 고칠 수 없다

입력 묶음 자체에 같은 키가 두 번 들어 있으면 나는 오류입니다.

```text
ERROR:  ON CONFLICT DO UPDATE command cannot affect row a second time
HINT:  Ensure that no rows proposed for insertion within the same command have duplicate constrained values.
```

입력을 먼저 합치면 됩니다. 더하는 값이면 `GROUP BY`와 `sum()`을, 마지막 값만 필요하면 `DISTINCT ON (키) ... ORDER BY 키, 시각 DESC`를 씁니다.

```sql
INSERT INTO daily_view AS d (view_date, product_id, views)
SELECT view_date, product_id, sum(views)
FROM (VALUES (DATE '2027-01-02', 7, 1), (DATE '2027-01-02', 7, 2)) s(view_date, product_id, views)
GROUP BY view_date, product_id
ON CONFLICT (view_date, product_id) DO UPDATE SET views = d.views + excluded.views;
-- 저장된 조회수: 3
```

### 23505: ON CONFLICT를 썼는데도 중복 오류가 난다

테이블에 유니크 제약이 둘 이상이면, 지정하지 않은 쪽의 충돌은 그대로 오류가 됩니다. `email`과 `phone`이 각각 유니크한 회원 테이블에서 `ON CONFLICT (email)`만 적고 전화번호가 겹치는 행을 넣은 결과입니다.

```text
ERROR:  duplicate key value violates unique constraint "member_phone_key"
DETAIL:  Key (phone)=(010-2) already exists.
```

이것은 대개 막아야 할 오류입니다. 이메일이 다른데 전화번호가 같은 회원을 자동으로 합치면 남의 계정을 고칠 수 있기 때문입니다. 대상 없이 `ON CONFLICT DO NOTHING`이라고 쓰면 모든 유니크 충돌을 조용히 무시하므로, 어떤 중복을 허용하는지 컬럼으로 밝혀 적는 편이 안전합니다.

### 오류 없이 중복이 쌓인다: NULL

유니크 제약은 기본적으로 NULL끼리 서로 다르다고 봅니다. 그래서 `email`이 NULL인 행을 `ON CONFLICT (email)`로 두 번 넣으면 두 행이 모두 들어갑니다. PostgreSQL 15부터는 `UNIQUE NULLS NOT DISTINCT`로 NULL도 하나만 허용할 수 있고, 이 설정에서는 두 번째 INSERT가 의도대로 UPDATE가 되었습니다. 중복 기준 컬럼은 가능하면 `NOT NULL`로 두는 것이 가장 단순합니다.

## MERGE가 ON CONFLICT를 대신하지 못하는 이유

`MERGE`는 원본과 대상을 조인해 맞으면 고치고 없으면 넣는 SQL 표준 문장입니다. PostgreSQL은 15부터 지원합니다. 같은 조회수 증가를 `MERGE`로 쓰면 이렇습니다.

```sql
MERGE INTO daily_view d
USING (VALUES (DATE '2027-01-01', 7)) s(view_date, product_id)
   ON d.view_date = s.view_date AND d.product_id = s.product_id
WHEN MATCHED THEN UPDATE SET views = d.views + 1
WHEN NOT MATCHED THEN INSERT (view_date, product_id, views)
                      VALUES (s.view_date, s.product_id, 1);
```

읽기는 좋지만, A가 커밋하지 않은 상태에서 B가 실행하고 A가 커밋하자 B는 23505로 실패했습니다. 기반 기술에서 본 스냅샷 때문입니다. `MERGE`는 자기 스냅샷으로 조인해 "없다"고 판정한 다음 INSERT로 갑니다. 그 사이에 행이 생겨도 판정을 다시 하지 않습니다. 공식 문서도 `MERGE`는 INSERT나 UPDATE 중 하나를 보장하지 않으며, 동시에 들어온 중복은 유니크 위반 오류가 된다고 밝힙니다. 앞의 부하 실습에서 `MERGE`의 오류가 각각 2건뿐이었던 것도, 행이 아직 없는 맨 처음에만 위험하기 때문입니다. 드문 만큼 테스트에서 놓치기 쉽습니다.

| 비교 | `INSERT ... ON CONFLICT` | `MERGE` |
|---|---|---|
| 판정 기준 | 유니크 인덱스 | `ON`에 적은 조인 조건 |
| 유니크 제약이 없으면 | 충돌 컬럼을 적었다면 42P10 오류로 알려 줌 | 실행되지만 동시 실행 시 중복 가능 |
| 동시에 같은 새 키가 오면 | 기다렸다가 갱신 | 23505 오류, 재시도 필요 |
| 할 수 있는 일 | INSERT, UPDATE, 건너뛰기, 반환(19) | INSERT, UPDATE, DELETE, 건너뛰기 |
| 원본에 없는 대상 행 처리 | 불가 | `WHEN NOT MATCHED BY SOURCE` (17부터) |
| 어울리는 일 | 여러 요청이 동시에 쓰는 키 | 한 작업만 실행하는 테이블 동기화 |

### 격리 수준을 올리면 ON CONFLICT도 실패한다

Repeatable Read로 바꾸고, B가 스냅샷을 찍은 뒤 A가 같은 키를 커밋하게 했습니다. 이번에는 `ON CONFLICT DO UPDATE`도 실패했습니다.

```text
40001 could not serialize access due to concurrent update
```

B의 사진에 없는 행을 고치면 "트랜잭션 내내 같은 사진을 본다"는 약속이 깨지므로 거부한 것입니다. 앞에서 말한 보장은 Read Committed 기준입니다. 그보다 높은 격리 수준을 쓴다면 40001이 났을 때 **트랜잭션 전체를 처음부터 재시도**하는 코드가 함께 있어야 합니다.

## 이미 있는 행의 번호를 돌려받기

"태그가 없으면 만들고, 있으면 기존 번호를 달라"는 요구도 흔합니다. 가장 먼저 떠오르는 방법은 기대와 다르게 동작합니다.

```sql
INSERT INTO daily_view (view_date, product_id) VALUES (DATE '2027-01-01', 7)
ON CONFLICT DO NOTHING RETURNING id;
-- (0 rows)   충돌한 행은 반환되지 않는다
```

그래서 INSERT 결과와 SELECT를 `UNION ALL`로 잇는 방법이 널리 쓰입니다.

```sql
WITH ins AS (
  INSERT INTO daily_view (view_date, product_id, views)
  VALUES (DATE '2027-01-01', 7, 1)
  ON CONFLICT DO NOTHING RETURNING id
)
SELECT id FROM ins
UNION ALL
SELECT id FROM daily_view WHERE view_date = DATE '2027-01-01' AND product_id = 7;
```

평소에는 맞지만, A가 커밋하기 전에 B가 시작한 경우 B의 결과는 **0행**이었습니다. INSERT는 A를 기다렸다가 충돌을 확인했지만, 같은 문장의 SELECT는 A가 커밋하기 전에 찍은 스냅샷을 보기 때문입니다. 애플리케이션은 "넣지도 않았고 있지도 않다"는 답을 받습니다.

### PostgreSQL 19의 DO SELECT

2026년 11월에 나온 PostgreSQL 19는 이 용도의 문법을 추가했습니다.

```sql
INSERT INTO daily_view (view_date, product_id) VALUES (DATE '2027-01-01', 7)
ON CONFLICT (view_date, product_id) DO SELECT
RETURNING id, views;
```

```text
 id | views
----+-------
  1 |     2
```

같은 동시 상황에서도 B는 기다린 뒤 A가 만든 번호를 정확히 받았습니다. `RETURNING`은 필수입니다. PostgreSQL 18에서 실행하면 `syntax error at or near "select"`가 납니다. 18 이하에서는 0행일 때 **새 문장으로** SELECT를 한 번 더 실행하세요. Read Committed라면 새 문장은 새 스냅샷을 찍으므로 A의 행이 보입니다. 그 사이에 행이 삭제될 수도 있으니 여러 번 시도하는 짧은 반복문으로 감쌉니다.

값이 바뀌지 않는 `DO UPDATE SET views = d.views`로 번호를 받는 요령도 있습니다. 동작은 하지만 매번 진짜 UPDATE가 일어나 죽은 행과 WAL이 생깁니다.

### MySQL에서 번호 받기

MySQL은 `LAST_INSERT_ID()`에 기존 번호를 넣어 돌려받습니다.

```sql
INSERT INTO daily_view (view_date, product_id) VALUES ('2027-01-01', 8)
ON DUPLICATE KEY UPDATE id = LAST_INSERT_ID(id);
SELECT LAST_INSERT_ID();   -- 4 (이미 있던 8번 상품의 id)
```

`INSERT IGNORE` 뒤에 평범한 SELECT를 붙이는 방법은 기본 격리 수준에서 함정이 있습니다. 트랜잭션 안에서 먼저 조회한 뒤 다른 세션이 같은 키를 커밋한 상황입니다.

```text
INSERT IGNORE ...            -> 0행 (중복이라서 건너뜀)
SELECT * FROM t1             -> 없음 (트랜잭션 첫 조회 때의 스냅샷)
SELECT * FROM t1 FOR UPDATE  -> (1, 1) (잠금 읽기는 최신 커밋을 봄)
```

## MySQL에서 조심할 네 가지

기본 형태는 비슷합니다. 새 행에 별칭(`AS n`)을 붙여 참조합니다.

```sql
INSERT INTO daily_view (view_date, product_id, views)
VALUES ('2027-01-01', 7, 1) AS n
ON DUPLICATE KEY UPDATE views = daily_view.views + n.views;
```

8개 연결로 2,400번 올리는 실습에서 이 문장도 합계 2,400에 오류 0건이었습니다. 예전 자료에 많은 `VALUES(views)` 함수 표기는 8.4에서 1287 경고가 나옵니다. 앞으로 제거될 예정이니 새 코드에는 별칭을 쓰세요.

### 1. 영향받은 행 수의 뜻이 다르다

한 행을 처리했을 때 새로 넣으면 1, 기존 행을 고치면 **2**, 값이 그대로면 0입니다. 실습에서도 같은 값이 나왔습니다. "2행이 바뀌었으니 버그"가 아닙니다. 접속할 때 `CLIENT_FOUND_ROWS` 옵션을 켠 드라이버에서는 그대로인 경우가 1로 나오므로, 1이면 무조건 신규라고 판단하는 코드는 드라이버 설정까지 확인해야 합니다.

### 2. 어느 유니크 키에서 충돌했는지 고를 수 없다

PostgreSQL과 달리 충돌 기준을 적는 자리가 없습니다. 1번 회원이 `a@ex.com`과 `010-1`, 2번 회원이 `b@ex.com`과 `010-2`를 가진 상태에서, 두 사람에게 하나씩 걸치는 행을 넣었습니다.

```sql
INSERT INTO member (id, email, phone, name)
VALUES (3, 'a@ex.com', '010-2', 'BOTH') AS n
ON DUPLICATE KEY UPDATE name = n.name;
```

오류 없이 1번 회원의 이름만 `BOTH`로 바뀌었습니다. 이메일이 전혀 다르고 전화번호만 2번과 겹치는 행을 넣었을 때는 2번 회원이 바뀌었습니다. PostgreSQL이라면 오류로 멈췄을 상황입니다. 공식 문서도 유니크 인덱스가 여러 개인 테이블에서는 이 문장을 피하라고 권합니다.

### 3. REPLACE와 INSERT IGNORE는 겉보기보다 거칠다

등급이 `VIP`인 1번 회원의 이름만 바꾸려고 `REPLACE`를 썼습니다. 주문 테이블은 `ON DELETE CASCADE`(부모가 지워지면 자식도 삭제) 외래 키로 연결되어 있습니다.

```sql
REPLACE INTO member (id, email, phone, name) VALUES (1, 'a@ex.com', '010-1', 'A2');
```

```text
            실행 전                    실행 후
member 1    name=BOTH, grade=VIP       name=A2, grade=BASIC   <- 안 적은 컬럼이 기본값으로
orders      100, 101 (1번 회원)        둘 다 삭제됨
            102 (2번 회원)             102
```

`INSERT IGNORE`는 중복만 무시하는 것이 아닙니다. 기본 엄격 모드에서 거부되던 값도 고쳐서 넣습니다. `TINYINT NOT NULL`인 `qty`와 `VARCHAR(3)`인 `name`으로 확인했습니다.

```text
입력 (1, 999, 'abcdef')  -> 저장 (1, 127, 'abc')   경고 1264, 1265
입력 (2, NULL, 'y')      -> 저장 (2, 0, 'y')       경고 1048
```

중복만 건너뛰고 싶다면 새 행 별칭 없이 `ON DUPLICATE KEY UPDATE id = id`처럼 아무것도 바꾸지 않는 갱신이 안전합니다. 중복이 아닌 잘못된 값은 여전히 오류로 걸립니다.

### 4. UPSERT끼리도 교착이 난다

기반 기술에서 본 교착이 한 행만으로도 생길 수 있습니다. A가 `INSERT`를 하고 커밋하지 않은 동안 B와 C가 같은 키로 UPSERT를 실행해 기다리게 한 뒤, A를 롤백했습니다. 다섯 번 모두 B와 C 중 하나가 실패했습니다.

```text
(1213, 'Deadlock found when trying to get lock; try restarting transaction')
```

공식 문서는 일반 INSERT에 대해, 기다리던 두 세션이 함께 공유 잠금을 얻은 뒤 서로 배타 잠금을 요구해 교착이 되는 같은 순서의 예를 싣고 있습니다. UPSERT는 공유 잠금 대신 배타 잠금을 쓴다고 설명하지만, 실습처럼 앞선 INSERT가 롤백된 경우에는 교착을 피하지 못했습니다. MySQL에서 UPSERT를 쓴다면 1213 재시도는 기본으로 넣어 두세요.

## UPSERT가 남기는 운영 비용

### 행은 하나도 안 늘었는데 번호가 소진된다

기반 기술의 번호표 비유가 여기서 현실이 됩니다. 이미 있는 키를 1,000번 `DO NOTHING`으로 넣은 뒤 새 상품을 넣어 봤습니다.

```sql
INSERT INTO daily_view (view_date, product_id)
SELECT DATE '2027-01-01', 7 FROM generate_series(1, 1000)
ON CONFLICT DO NOTHING;                       -- INSERT 0 0
INSERT INTO daily_view (view_date, product_id)
VALUES (DATE '2027-01-01', 9) RETURNING id;   -- 1010
```

테이블에는 4행뿐인데 앞선 실습에서 쓴 번호까지 더해져 다음 번호가 1010입니다. 앞에서 8번 상품이 2가 아닌 4를 받은 것도 같은 이유입니다. 23505로 실패한 일반 INSERT가 2번을, 갱신으로 끝난 UPSERT가 3번을 써 버렸습니다. PostgreSQL 문서는 `ON CONFLICT`가 충돌을 확인하기 전에 넣을 행을 먼저 계산하면서 번호도 뽑는다고 설명합니다. MySQL에서도 UPSERT로 갱신될 때 번호가 건너뛰었습니다.

`id`가 `int`(최대 약 21억)라면 장애로 이어질 수 있습니다. 시퀀스를 최댓값에 맞춘 뒤 이미 있는 값을 두 번 넣자, 두 번째에서 이렇게 멈췄습니다.

```text
ERROR:  2200H: nextval: reached maximum value of sequence "small_id_id_seq" (2147483647)
```

충돌하면 건너뛸 행인데도 번호를 뽑지 못해 실패한 것입니다. UPSERT가 잦은 테이블은 `bigint`를 쓰거나, 자동 번호 없이 `(view_date, product_id)`를 기본 키로 삼으세요. 현재 사용량은 이렇게 봅니다.

```sql
SELECT schemaname, sequencename, last_value, max_value,
       round(100.0 * last_value / max_value, 2) AS used_pct
FROM pg_sequences
WHERE last_value IS NOT NULL
ORDER BY used_pct DESC;
```

### 바뀐 것이 없어도 쓰기가 일어난다

외부 시스템의 10만 행을 매시간 통째로 UPSERT하는 동기화를 생각해 봅시다. 대부분은 값이 그대로입니다. 완전히 같은 10만 행을 다시 넣으면서 세 방식을 비교했습니다.

```sql
INSERT INTO sync_t AS t (id, name, qty)
SELECT g, 'item ' || g, g % 100 FROM generate_series(1, 100000) g
ON CONFLICT (id) DO UPDATE SET name = excluded.name, qty = excluded.qty
WHERE (t.name, t.qty) IS DISTINCT FROM (excluded.name, excluded.qty);
```

| 방식 (값이 모두 같은 10만 행) | 테이블 크기 | WAL |
|---|---|---|
| 무조건 `DO UPDATE` | 5.2MB → 10.4MB | 약 35.8MB |
| `DO UPDATE ... WHERE ... IS DISTINCT FROM` | 5.2MB 유지 | 약 10.9MB |
| `MERGE ... WHEN MATCHED AND ... IS DISTINCT FROM` | 5.2MB 유지 | 약 8KB |

각각 체크포인트 직후에 쟀으므로 WAL에는 페이지 전체를 기록하는 몫이 섞여 있습니다. `IS DISTINCT FROM`은 NULL도 값처럼 비교하는 연산자입니다. `<>`를 쓰면 NULL이 낀 변경을 놓칩니다.

눈여겨볼 것은 둘째 줄입니다. 한 행도 고치지 않았는데 WAL이 10MB 넘게 나왔습니다. `EXPLAIN (ANALYZE, WAL)`로 보면 이유가 보입니다.

```text
 Conflict Filter: ((t.name IS DISTINCT FROM excluded.name) OR (t.qty IS DISTINCT FROM excluded.qty))
 Rows Removed by Conflict Filter: 100000
 Conflicting Tuples: 100000
 WAL: records=100000 fpi=637 bytes=10617681 ...
```

공식 문서대로 `DO UPDATE`는 `WHERE`에서 걸러질 행까지 **모두 잠급니다.** 그 잠금 기록이 행마다 하나씩, 10만 건 남은 것입니다. `MERGE`는 조인으로 먼저 비교해 바뀐 행만 건드렸습니다. 한 작업만 실행하는 대량 동기화에서는 `MERGE`가 더 나은 선택입니다.

## 업무 예시: 조회수를 모아 한꺼번에 반영하기

조회가 있을 때마다 UPSERT하면 인기 상품 한 행에 잠금이 몰립니다. 그래서 여러 서버가 메모리에 조회수를 모았다가 주기적으로 한 문장으로 반영한다고 해 봅시다. 이제 한 문장이 수백 행을 잠급니다.

```python
import random, time
import psycopg

UPSERT = """
INSERT INTO daily_view AS d (view_date, product_id, views)
SELECT DATE '2027-01-01', * FROM unnest(%s::int[], %s::int[])
ON CONFLICT (view_date, product_id)
DO UPDATE SET views = d.views + excluded.views
"""

def flush(conn, counts, retry=5):
    items = sorted(counts.items())               # 핵심: 항상 같은 순서로 잠근다
    ids, nums = [k for k, _ in items], [v for _, v in items]
    for n in range(retry):
        try:
            with conn.transaction():
                conn.execute(UPSERT, (ids, nums))
            return
        except (psycopg.errors.DeadlockDetected,
                psycopg.errors.SerializationFailure):
            time.sleep(random.uniform(0, 0.05 * 2 ** n))
    raise RuntimeError("retry exhausted")
```

연결 4개가 상품 200개짜리 묶음을 2번씩, 모두 8번 반영하게 했습니다. 정렬한 경우와 순서를 섞은 경우를 한 번씩 비교했습니다.

| 입력 순서 | 기대 합계 | 실제 합계 | 교착(40P01) | 재시도 5회 모두 실패 | 걸린 시간 |
|---|---|---|---|---|---|
| 상품 번호로 정렬 | 1,600 | 1,600 | 0건 | 0묶음 | 0.1초 미만 |
| 무작위 | 1,600 | 800 | 23건 | 4묶음 | 20.7초 |

재시도 코드가 있는데도 무작위 순서에서는 절반을 잃었습니다. PostgreSQL이 기본 설정에서 1초를 기다린 뒤 교착을 검사하므로 시간도 크게 늘었습니다. **재시도는 보험이고, 정렬이 해결책입니다.** 공식 문서도 모든 프로그램이 같은 순서로 잠그는 것을 교착의 가장 좋은 예방책으로 꼽습니다. 위 코드는 `unnest`가 배열 순서대로 행을 내보내는 단순한 형태라 정렬이 유지됩니다. 임시 테이블에서 읽어 넣는다면 `INSERT ... SELECT ... ORDER BY product_id`처럼 순서를 명시하세요.

한 가지가 더 남습니다. `views + 1`은 같은 묶음을 두 번 보내면 두 번 더해집니다. 커밋은 됐는데 응답을 받지 못해 다시 보내는 경우입니다. 두 번 보내도 안전해야 한다면 묶음마다 고유 번호를 붙이고, 처리한 번호를 저장하는 테이블에 **같은 트랜잭션에서** `ON CONFLICT DO NOTHING`으로 먼저 넣으세요. 1행이 들어가면 집계를 반영하고, 0행이면 이미 처리한 묶음이므로 건너뜁니다.

## 이미 중복이 쌓인 테이블에 제약 넣기

UPSERT로 바꾸려는데 유니크 제약이 없었고 중복도 있다면, 기반 기술에서 본 유니크 인덱스를 만드는 단계부터 실패합니다. 서비스 중 쓰기를 막지 않는 `CONCURRENTLY` 방식으로 시도한 결과입니다.

```sql
CREATE UNIQUE INDEX CONCURRENTLY dv_old_uq ON dv_old (view_date, product_id);
-- ERROR:  could not create unique index "dv_old_uq"
-- DETAIL:  Key (view_date, product_id)=(2027-01-01, 7) is duplicated.

SELECT indexrelid::regclass, indisvalid FROM pg_index WHERE indrelid = 'dv_old'::regclass;
--  dv_old_uq | f     <- 실패한 인덱스가 남아 있다
```

실패한 인덱스는 조회에는 쓰이지 않으면서 쓰기 부담은 계속 줍니다. 먼저 지우고, 중복을 합친 다음 제약을 겁니다. 아래 절차는 실제로 실행해 7번 상품의 3과 2가 5로 합쳐지는 것을 확인했습니다.

```sql
DROP INDEX CONCURRENTLY dv_old_uq;

BEGIN;
LOCK TABLE dv_old IN SHARE ROW EXCLUSIVE MODE;   -- 조회는 되고 쓰기는 기다린다

CREATE TEMP TABLE dup ON COMMIT DROP AS
SELECT view_date, product_id, sum(views) AS total, min(id) AS keep_id
FROM dv_old GROUP BY view_date, product_id HAVING count(*) > 1;

DELETE FROM dv_old d USING dup
WHERE (d.view_date, d.product_id) = (dup.view_date, dup.product_id) AND d.id <> dup.keep_id;

UPDATE dv_old d SET views = dup.total FROM dup WHERE d.id = dup.keep_id;

ALTER TABLE dv_old ADD CONSTRAINT dv_old_uq UNIQUE (view_date, product_id);
COMMIT;
```

정리와 제약 추가를 한 트랜잭션에 묶어야 그 사이에 새 중복이 끼어들지 않습니다. 대신 끝날 때까지 쓰기가 멈추고, 마지막 `ALTER TABLE` 단계에서는 조회도 기다립니다. 큰 테이블이라면 복제본이나 복원한 백업에서 시간을 먼저 재세요. 지우기 전에는 `dup`에 해당하는 원본 행을 별도 테이블에 보관하고, 삭제될 `id`를 참조하는 다른 테이블이 없는지 확인해야 합니다. 합계를 낼지 최신 값을 남길지는 업무 규칙이 정할 문제입니다.

## 목적과 제품에 따른 선택 기준

<figure class="article-figure"><img src="{{ '/assets/images/sql-upsert-statement-choice.svg' | relative_url }}" alt="덮어쓰기, 건너뛰기, 기존 행 반환, 최신 값만 반영, 원본에 없는 행 정리라는 다섯 목적별로 PostgreSQL과 MySQL 문장을 짝지은 선택표"><figcaption>충돌했을 때 원하는 결과로 문장을 고르는 표. 이미지 출처: 직접 제작</figcaption></figure>

어떤 문장을 고르든 공통 전제는 유니크 제약입니다. 제품별 차이는 다음과 같습니다.

| 제품 | 주로 쓰는 문장 | 중복 키 오류 | 꼭 확인할 점 |
|---|---|---|---|
| PostgreSQL | `INSERT ... ON CONFLICT` | 23505 | 충돌 대상 컬럼과 유니크 인덱스의 일치 |
| MySQL | `INSERT ... ON DUPLICATE KEY UPDATE` | 1062 | 유니크 키가 둘 이상인지 |
| Oracle | `MERGE` | ORA-00001 | 동시 실행 시 재시도, 원본의 중복 |
| Tibero | `MERGE` | 제품 오류 설명서로 확인 | Oracle과 같은 항목을 시험 환경에서 확인 |

### Oracle과 Tibero에서 MERGE를 쓸 때

다음은 공식 문서 기반 예시이며 직접 실행하지 않았습니다.

```sql
MERGE INTO daily_view d
USING (SELECT DATE '2027-01-01' AS view_date, 7 AS product_id FROM dual) s
   ON (d.view_date = s.view_date AND d.product_id = s.product_id)
WHEN MATCHED THEN UPDATE SET d.views = d.views + 1
WHEN NOT MATCHED THEN INSERT (view_date, product_id, views)
                      VALUES (s.view_date, s.product_id, 1);
```

두 제품의 문서에는 같은 제한이 있습니다. `ON` 절에 쓴 컬럼은 갱신할 수 없고, 한 문장에서 같은 행을 여러 번 갱신할 수도 없습니다. Oracle에서 원본의 두 행이 대상 한 행에 맞으면 ORA-30926이 납니다. PostgreSQL의 21000과 같은 성격이므로 원본을 먼저 합치면 됩니다.

확인한 Oracle 19c의 `MERGE` 문서에는 동시에 들어온 INSERT를 어떻게 처리하는지에 대한 보장이 없습니다. 그러니 유니크 제약을 두고, ORA-00001이 나면 `MERGE`를 다시 실행하도록 준비하는 것이 안전합니다. Oracle에는 중복 행만 건너뛰는 `IGNORE_ROW_ON_DUPKEY_INDEX` 힌트도 있습니다. 일반 힌트와 달리 결과를 바꾸는 힌트이고, 철자가 틀리면 조용히 무시되어 ORA-00001이 그대로 납니다.

## 한계와 적용 기준 Q&A

### Q. 23505나 1062가 나면 무엇부터 확인하나요?

오류에 나온 **제약 이름**부터 봅니다. 예상한 중복 키라면 UPSERT 대상입니다. 기본 키 이름인데 번호를 자동으로 받고 있었다면 원인이 다를 수 있습니다. 데이터를 번호까지 직접 넣어 옮긴 뒤 시퀀스를 맞추지 않아, 이미 있는 번호를 다시 뽑는 경우입니다. 이때 UPSERT로 바꾸면 엉뚱한 기존 행을 덮어씁니다. `max(id)`와 시퀀스의 현재 값을 비교해 시퀀스를 고쳐야 합니다.

### Q. INSERT를 먼저 하고 오류가 나면 UPDATE하는 방식은 안 되나요?

가능하지만 PostgreSQL에서는 한 단계가 더 필요합니다. 기반 기술에서 본 트랜잭션 안에서 오류가 나면 그 트랜잭션의 다음 문장은 모두 거부됩니다. 실습에서도 23505 뒤의 SELECT가 `current transaction is aborted`(25P02)로 실패했습니다. `SAVEPOINT`(중간 저장점)를 만들고 거기까지만 되돌려야 이어 갈 수 있습니다. 충돌이 드물지 않다면 `ON CONFLICT`가 더 단순합니다.

### Q. ORM이 제공하는 upsert 함수는 믿어도 되나요?

ORM(Object-Relational Mapping, 객체와 테이블을 연결하는 도구)의 함수 이름만으로는 알 수 없습니다. 내부에서 SELECT 후 INSERT를 하는 함수도 있고 `ON CONFLICT`를 만드는 함수도 있습니다. SQL 로그를 켜서 실제로 나가는 문장을 확인하세요. SELECT가 먼저 보이면 이 글의 첫 실습과 같은 위험이 있습니다.

### Q. UPSERT를 쓰지 말아야 할 때는 언제인가요?

중복이 정상 상황이 아니라 **사고의 신호**일 때입니다. 회원 가입에서 이미 있는 이메일이 들어왔는데 `DO UPDATE`로 덮으면 남의 정보를 바꾸게 됩니다. 결제 승인 번호가 겹쳤다면 멈추고 조사해야 합니다. 이런 곳에서는 일반 INSERT로 오류를 받고, 사용자에게 알맞은 안내를 보여 주세요. 변경 전 값을 보관해야 하는 이력 데이터도 덮어쓰기보다 새 행 추가가 맞습니다.

### Q. 동시성 문제를 배포 전에 어떻게 확인하나요?

부하를 많이 거는 것보다 순서를 고정하는 편이 확실합니다. 연결 두 개를 열어 A에서 INSERT하고 커밋을 미룬 다음, B를 실행하고 A를 커밋해 보세요. 그다음 A를 롤백하는 경우도 확인합니다. 이 글의 `MERGE` 오류는 2,400번 중 2번만 나왔지만, 이 방법으로는 바로 재현되었습니다. 합계 검증도 함께 넣어야 오류 없이 사라지는 갱신 손실을 잡을 수 있습니다.

### Q. 이 글의 수치를 그대로 믿어도 되나요?

어느 문장이 실패하고 성공하는지는 공식 문서의 설명과 맞지만, 오류 건수와 시간은 실행할 때마다 달라집니다. 특히 정렬 비교는 규모가 작은 한 번의 실행입니다. WAL 크기도 행 길이, 인덱스 수, 체크포인트 시점에 따라 바뀝니다. 여러분의 테이블과 격리 수준으로 같은 실험을 해 보고 판단하세요.

<h3 class="references-heading">참고 자료</h3>

- [PostgreSQL Documentation: INSERT (ON CONFLICT Clause)](https://www.postgresql.org/docs/current/sql-insert.html)
- [PostgreSQL Documentation: MERGE](https://www.postgresql.org/docs/current/sql-merge.html)
- [PostgreSQL Documentation: Transaction Isolation](https://www.postgresql.org/docs/current/transaction-iso.html)
- [PostgreSQL Documentation: Index Uniqueness Checks](https://www.postgresql.org/docs/current/index-unique-checks.html)
- [PostgreSQL Documentation: Sequence Manipulation Functions](https://www.postgresql.org/docs/current/functions-sequence.html)
- [PostgreSQL Documentation: Explicit Locking (Deadlocks)](https://www.postgresql.org/docs/current/explicit-locking.html)
- [PostgreSQL Documentation: CREATE INDEX](https://www.postgresql.org/docs/current/sql-createindex.html)
- [PostgreSQL 19 Release Notes](https://www.postgresql.org/docs/19/release-19.html)
- [PostgreSQL 18 Release Notes](https://www.postgresql.org/docs/18/release-18.html)
- [MySQL 8.4 Reference Manual: INSERT ... ON DUPLICATE KEY UPDATE Statement](https://dev.mysql.com/doc/refman/8.4/en/insert-on-duplicate.html)
- [MySQL 8.4 Reference Manual: INSERT Statement (IGNORE)](https://dev.mysql.com/doc/refman/8.4/en/insert.html)
- [MySQL 8.4 Reference Manual: UPDATE Statement](https://dev.mysql.com/doc/refman/8.4/en/update.html)
- [MySQL 8.4 Reference Manual: REPLACE Statement](https://dev.mysql.com/doc/refman/8.4/en/replace.html)
- [MySQL 8.4 Reference Manual: Locks Set by Different SQL Statements in InnoDB](https://dev.mysql.com/doc/refman/8.4/en/innodb-locks-set.html)
- [MySQL 8.4 Reference Manual: AUTO_INCREMENT Handling in InnoDB](https://dev.mysql.com/doc/refman/8.4/en/innodb-auto-increment-handling.html)
- [MySQL 8.4 Reference Manual: Consistent Nonlocking Reads](https://dev.mysql.com/doc/refman/8.4/en/innodb-consistent-read.html)
- [Oracle Database 19c SQL Language Reference: MERGE](https://docs.oracle.com/en/database/oracle/oracle-database/19/sqlrf/MERGE.html)
- [Oracle Database 19c SQL Language Reference: Comments (Hints)](https://docs.oracle.com/en/database/oracle/oracle-database/19/sqlrf/Comments.html)
- [Oracle Database Error Help: ORA-30926](https://docs.oracle.com/en/error-help/db/ora-30926/)
- [Tibero 7.2.6 SQL 참조 안내서: MERGE](https://docs.tibero.com/tibero-manuals/7.2.6.manuals/sql-reference-guide/data-manipulation-language/merge)
