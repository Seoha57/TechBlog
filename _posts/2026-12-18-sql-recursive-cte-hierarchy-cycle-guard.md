---
layout: post
title: "SQL 재귀 CTE로 계층 데이터 펼치기: 조직도·카테고리 트리를 한 쿼리로 조회하고 순환과 무한 반복을 막는 법"
categories: [DBA]
tags: [dba, sql, recursive-cte, with-recursive, hierarchy, tree, cycle-detection, postgresql, mysql, oracle]
description: "자기 자신을 참조하는 테이블(조직도·카테고리)을 WITH RECURSIVE로 펼치는 원리를 앵커와 재귀 멤버, 작업 테이블 관점에서 설명하고, 순환 데이터 방어와 PostgreSQL·MySQL·MariaDB·Oracle 문법 차이, 성능 점검 쿼리를 정리합니다."
---

## 먼저 답하기

### Q. 재귀 CTE는 무엇이고 언제 쓰나요?

**CTE(Common Table Expression, 공통 테이블 식)**는 `WITH 이름 AS (...)`로 쿼리 안에 이름을 붙여 둔 임시 결과 집합입니다. 그중 **재귀 CTE(recursive CTE)**는 자기 자신을 다시 참조하는 CTE로, 몇 단계 깊이인지 미리 알 수 없는 계층 구조를 한 번의 쿼리로 따라 내려가거나 올라갈 수 있게 해 줍니다. 직원-상사 관계로 이루어진 조직도, 상위-하위 카테고리, 부품 명세서(BOM, Bill of Materials)처럼 "부모를 가리키는 컬럼 하나"로 표현되는 트리가 대표적인 사용처입니다. 일반 `JOIN`은 단계 수만큼 직접 이어 붙여야 하지만, 재귀 CTE는 깊이와 무관하게 같은 쿼리 하나로 처리합니다.

### Q. 가장 조심할 점은 무엇인가요?

**순환(cycle)**입니다. A의 상사가 B이고 B의 상사가 다시 A인 잘못된 데이터가 하나라도 있으면, 재귀가 끝나지 않고 계속 새 행을 만들어 냅니다. 제품마다 반복 횟수 상한이 있거나 없거나 하므로, 데이터를 믿고 가드 없이 쓰면 장애가 될 수 있습니다. 이 글에서는 경로를 기록해 이미 지나온 노드를 막는 방법, `UNION`으로 중복을 제거하는 방법, 깊이를 제한하는 방법, 제품이 제공하는 `CYCLE` 절을 비교합니다.

### Q. 이 글의 쿼리 결과는 직접 실행한 것인가요?

조직도 조회, 순환 방어, 상위 조상 찾기, 날짜 생성 예제는 이 글을 쓰는 중에 Python 표준 라이브러리의 SQLite(버전 3.53.1)에서 실제로 실행한 결과를 옮겼습니다. SQLite는 재귀 CTE 표준 문법을 지원하므로 원리를 확인하기에 적합합니다. 반면 PostgreSQL, MySQL, MariaDB, Oracle의 제품별 문법과 설정은 이 글을 쓰던 환경에서 서버를 띄워 실행하지 못했으므로 공식 문서 기준으로 작성했습니다. 실행 계획 출력 예시는 형태를 설명하는 가상의 값이며, 성능 수치는 직접 측정한 것이 없으므로 싣지 않았습니다. 사용 중인 제품과 버전의 문서를 함께 확인하세요.

## 먼저 알아둘 기반 기술

재귀 CTE는 "표 하나가 자기 자신을 가리키는 구조", "여러 결과 집합을 합치는 연산", "이름 붙은 임시 결과", "반복 계산이 멈추는 조건"이 한꺼번에 얽혀 있습니다. 아래에서 위로 한 층씩 쌓아 설명하고, 마지막 연결 지도에서 각 개념이 본문의 어느 절에서 쓰이는지 정리합니다.

### 계층 데이터와 인접 리스트: 부모를 가리키는 컬럼 하나

조직도나 카테고리처럼 "위에서 아래로 가지가 뻗는" 데이터를 **트리(tree)**라고 합니다. 관계형 데이터베이스에서 트리를 저장하는 가장 흔한 방법이 **인접 리스트(adjacency list)**입니다. 각 행이 자기 부모를 가리키는 컬럼(예: `mgr_id`)을 하나 갖고, 최상위 행은 그 값이 `NULL`입니다. 가족 관계에서 모든 사람이 "내 부모의 이름"만 적어 두면 가계도를 복원할 수 있는 것과 같습니다. 구조가 단순하고 삽입·이동이 쉽다는 장점이 있습니다.

문제는 조회입니다. "개발총괄 아래의 모든 사람"을 구하려면 부하 → 부하의 부하 → … 로 몇 단계를 내려갈지 알 수 없습니다. 일반 `JOIN`은 단계 수를 쿼리에 고정해야 하므로 깊이가 바뀌면 쿼리를 다시 써야 합니다. 이 한계가 재귀 CTE가 필요한 이유입니다. 이 글의 모든 예제는 아래 「실습 1: 조직도를 한 번에 펼치기」 절에서 이 표 모양을 사용합니다.

```sql
CREATE TABLE emp (
  id     INT PRIMARY KEY,
  name   TEXT,
  mgr_id INT            -- 상사의 id, 최상위는 NULL
);
INSERT INTO emp VALUES
 (1,'대표',NULL),(2,'개발총괄',1),(3,'영업총괄',1),
 (4,'백엔드팀장',2),(5,'프론트팀장',2),
 (6,'백엔드A',4),(7,'백엔드B',4),(8,'영업팀장',3);
```

### 집합 연산 UNION과 UNION ALL: 결과를 이어 붙이는 두 방법

SQL에서 두 쿼리의 결과 행을 하나로 합치는 연산이 `UNION`과 `UNION ALL`입니다. `UNION ALL`은 단순히 이어 붙이고, `UNION`은 이어 붙인 뒤 완전히 같은 행을 하나만 남깁니다(중복 제거). 장부 두 권을 합쳐 한 권으로 만들 때, 그냥 붙이면 `UNION ALL`이고 같은 거래를 한 줄로 정리하면 `UNION`입니다. 중복 제거에는 정렬이나 해시 비용이 들기 때문에 보통 `UNION ALL`이 더 빠릅니다.

재귀 CTE는 반드시 앵커 쿼리와 재귀 쿼리를 이 두 연산 중 하나로 연결합니다. 어느 쪽을 쓰는지가 순환 방어와 성능 모두에 영향을 줍니다. 이 차이는 아래 「순환 데이터와 무한 반복 막기」 절에서 `UNION`이 순환을 끊는 장면으로 다시 나옵니다.

### CTE(WITH 절): 쿼리에 이름 붙인 임시 결과

**CTE**는 `WITH` 절로 서브쿼리에 이름을 붙여 뒤의 쿼리에서 테이블처럼 쓰게 해 줍니다. 복잡한 쿼리를 단계별로 나눠 읽기 쉽게 만드는 데 주로 쓰이고, 쿼리가 끝나면 사라지므로 영구 객체를 만들지 않습니다. 같은 서브쿼리를 여러 번 쓸 때도 한 번만 정의하면 됩니다. 뷰(view)와 달리 쿼리 안에서만 살아 있는 이름이라는 점이 다릅니다.

일반 CTE는 자기 자신을 참조할 수 없지만, `RECURSIVE` 형태는 정의 안에서 자기 이름을 다시 쓸 수 있습니다. 즉 "이름 붙은 임시 결과"가 "자기 결과를 입력으로 받는" 구조가 됩니다. 이 확장이 곧 아래 「재귀 CTE의 구조: 앵커와 재귀 멤버」 절의 주제입니다.

### 반복 계산과 종료 조건: 언제 멈추는가

재귀는 "같은 계산을 입력만 바꿔 반복하되, 더 이상 새로운 결과가 없으면 멈춘다"는 구조입니다. 작은 예로 1부터 5까지 만들려면 "처음엔 1, 그다음엔 직전 값에 1을 더하되 5 미만일 때만"이라는 규칙을 쓰면 됩니다. 종료 조건(`WHERE i < 5`)이 없다면 영원히 이어집니다. 데이터베이스는 반복의 단계마다 "이번에 새로 생긴 행"을 모아 다음 단계의 입력으로 넘깁니다.

이 개념을 모르면 재귀 CTE가 왜 끝나는지, 왜 순환 데이터에서는 끝나지 않는지 설명할 수 없습니다. 계층 데이터에서는 "더 이상 부하가 없는 행에 도달"하는 것이 자연스러운 종료 조건이고, 순환이 있으면 이 종료 조건이 성립하지 않습니다. 이 내용은 아래 「실행 방식: 작업 테이블이 빌 때까지」와 「순환 데이터와 무한 반복 막기」 절로 이어집니다.

### 기반 개념 연결 지도

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
|---|---|---|
| 계층 데이터·인접 리스트 | 실습 1: 조직도를 한 번에 펼치기 / 거꾸로 올라가기와 집계 / 업무 예시: 카테고리를 옮기기 전에 순환부터 검사하기 / 재귀 CTE 말고 다른 저장 방식은 언제 고려하나 | 예제 테이블과 부모를 따라가는 JOIN 조건 |
| UNION·UNION ALL | 재귀 CTE의 구조: 앵커와 재귀 멤버 / 순환 데이터와 무한 반복 막기 | 앵커와 재귀 멤버의 연결, 중복 제거로 순환 차단 |
| CTE(WITH 절) | 재귀 CTE의 구조: 앵커와 재귀 멤버 / 제품별 문법 차이 | 이름 붙은 임시 결과와 RECURSIVE 키워드 |
| 반복 계산·종료 조건 | 실행 방식: 작업 테이블이 빌 때까지 / 순환 데이터와 무한 반복 막기 / 깊이 우선과 너비 우선: 결과를 읽기 좋은 순서로 / 성능 점검: 인덱스와 실행 계획 읽기 | 종료 원리, 종료가 깨지는 경우 |

## 재귀 CTE의 구조: 앵커와 재귀 멤버

재귀 CTE는 정확히 두 부분으로 나뉩니다. 앞부분은 **앵커 멤버(anchor member)**로 자기 이름을 참조하지 않는 일반 `SELECT`이며, 반복의 출발점이 되는 행을 만듭니다. 뒷부분은 **재귀 멤버(recursive member)**로 CTE 자신의 이름을 `FROM`에서 참조해, 직전 단계의 행을 입력으로 다음 단계의 행을 만듭니다. 둘은 `UNION ALL`(또는 `UNION`)로 연결됩니다. 조직도를 예로 들어 뼈대를 쓰면 다음과 같습니다.

```sql
WITH RECURSIVE org(id, name, mgr_id, depth, path) AS (
  -- 앵커: 최상위(상사가 없는) 행에서 출발
  SELECT id, name, mgr_id, 0, name
  FROM   emp
  WHERE  mgr_id IS NULL
  UNION ALL
  -- 재귀 멤버: 직전 단계의 행(org)을 상사로 둔 직원을 찾는다
  SELECT e.id, e.name, e.mgr_id, o.depth + 1, o.path || ' > ' || e.name
  FROM   emp e
  JOIN   org o ON e.mgr_id = o.id
)
SELECT depth, path FROM org ORDER BY path;
```

앵커는 "대표" 한 행을 `depth=0`으로 만들고, 재귀 멤버는 `org`의 행마다 `emp`에서 `mgr_id`가 그 행의 `id`와 같은 직원을 찾아 `depth`를 1 늘립니다. 컬럼 목록 `org(id, name, ...)`은 CTE가 내놓을 컬럼 이름과 순서를 정하며, 앵커와 재귀 멤버의 컬럼 개수와 타입이 서로 맞아야 합니다. 앞서 기반 기술에서 본 `||`는 문자열 연결 연산자로, 제품에 따라 `CONCAT` 함수를 써야 하는 경우도 있습니다.

<figure class="article-figure"><img src="{{ '/assets/images/sql-recursive-cte-working-table.svg' | relative_url }}" alt="앵커 멤버가 대표 한 행을 만들고 반복마다 직전 행만 재귀 멤버에 넣어 다음 깊이의 행을 만들며 새 행이 없으면 종료하는 흐름"><figcaption>그림. 앵커가 첫 행을 만들고, 반복마다 직전에 만들어진 행만 재귀 멤버에 넣어 다음 층을 만든다. 새 행이 없으면 종료한다. 이미지 출처: 직접 제작</figcaption></figure>

## 실습 1: 조직도를 한 번에 펼치기

위 쿼리를 SQLite에서 실제로 실행한 결과입니다. 정렬 기준을 `path`로 주면 부모 바로 아래에 자식이 오는 트리 모양이 됩니다.

```text
(0, '대표')
(1, '대표 > 개발총괄')
(2, '대표 > 개발총괄 > 백엔드팀장')
(3, '대표 > 개발총괄 > 백엔드팀장 > 백엔드A')
(3, '대표 > 개발총괄 > 백엔드팀장 > 백엔드B')
(2, '대표 > 개발총괄 > 프론트팀장')
(1, '대표 > 영업총괄')
(2, '대표 > 영업총괄 > 영업팀장')
```

여기서 `path`는 두 가지 일을 합니다. 사람이 읽기 쉬운 계층 표시와, 뒤에서 볼 순환 방어에 쓸 "이미 지나온 노드 목록"입니다. 실무에서는 문자열 대신 `id`를 구분자로 이어 붙인 경로(예: `,1,2,4,`)나 배열 타입(PostgreSQL)을 쓰기도 합니다. 이름은 중복될 수 있어 방어용 경로에는 `id`가 더 안전합니다.

같은 구조로 특정 직원의 서브트리만 뽑으려면 앵커의 조건만 바꾸면 됩니다. 앵커의 `WHERE mgr_id IS NULL`을 `WHERE id = 2`로 바꾸면 개발총괄과 그 아래 모든 직원이 나옵니다. 깊이가 몇 단계든 쿼리는 그대로입니다. 이것이 일반 `JOIN`을 단계 수만큼 겹쳐 쓰는 방식과의 가장 큰 차이입니다.

| 구분 | 고정 JOIN 겹치기 | 재귀 CTE |
|---|---|---|
| 깊이가 바뀌면 | 쿼리를 다시 작성 | 그대로 동작 |
| 최대 깊이 | 쿼리에 쓴 JOIN 개수 | 데이터에 따라 결정 |
| 경로·깊이 컬럼 | 직접 조합해야 함 | 반복마다 누적 가능 |
| 순환 데이터 | 단계가 정해져 있어 끝남 | 가드가 없으면 끝나지 않을 수 있음 |
| 가독성 | 깊을수록 나빠짐 | 앵커·재귀 두 부분으로 일정 |

## 실행 방식: 작업 테이블이 빌 때까지

엔진이 재귀 CTE를 실행하는 방식을 개념적으로 정리하면 다음과 같습니다. SQL 표준과 PostgreSQL 문서는 이를 "작업 테이블(working table)"을 사용하는 반복으로 설명합니다.

1. 앵커 멤버를 한 번 실행해 결과를 **결과 집합**과 **작업 테이블**에 넣는다.
2. 작업 테이블의 행을 입력으로 재귀 멤버를 실행한다. 이때 재귀 멤버가 보는 CTE 이름은 "전체 결과"가 아니라 "직전 반복에서 새로 나온 행"이다.
3. 이번에 나온 행을 결과 집합에 더하고, 작업 테이블을 이번 행으로 교체한다.
4. 작업 테이블이 비면 멈추고, 아니면 2번으로 돌아간다.
5. 마지막으로 결과 집합 전체를 바깥 `SELECT`에 넘긴다.

그림에서 본 것처럼 앞서 기반 기술에서 말한 "새로 생긴 행만 다음 단계 입력으로 넘기는" 방식입니다. 이 설명에서 두 가지 성질이 따라옵니다. 첫째, 재귀 멤버는 매 반복에서 "직전 층"만 보므로 `org` 전체와 `JOIN`하는 것이 아니라 한 층과 `JOIN`합니다. 둘째, 계층에 순환이 있으면 매 반복마다 새 행이 계속 생겨 작업 테이블이 영영 비지 않습니다.

여기서 한 가지 주의할 점은 재귀 멤버에 쓸 수 있는 문법에 제약이 있다는 것입니다. 많은 제품에서 재귀 멤버 안에서는 집계 함수, 윈도우 함수, `DISTINCT`, 서브쿼리 안의 자기 참조 등을 쓰지 못하거나 제한됩니다. 이런 제약은 제품마다 다르므로 아래 「제품별 문법 차이」 절의 표와 각 제품 문서를 확인해야 합니다.

## 거꾸로 올라가기와 집계

계층은 위에서 아래로만 읽지 않습니다. 특정 직원에서 출발해 상사를 거슬러 올라가면 결재선이 됩니다. 앵커를 "자기 자신", 재귀 멤버의 조건을 "내 상사의 id가 곧 다음 행의 id"로 뒤집기만 하면 됩니다. 백엔드B(id=7)의 결재선을 구하는 쿼리와 SQLite 실행 결과입니다.

```sql
WITH RECURSIVE up(id, name, mgr_id, lvl) AS (
  SELECT id, name, mgr_id, 0 FROM emp WHERE id = 7
  UNION ALL
  SELECT e.id, e.name, e.mgr_id, u.lvl + 1
  FROM   emp e JOIN up u ON e.id = u.mgr_id      -- 조건 방향이 반대
)
SELECT lvl, name FROM up ORDER BY lvl;
```

```text
(0, '백엔드B')
(1, '백엔드팀장')
(2, '개발총괄')
(3, '대표')
```

한 단계 더 나아가면 "사람마다 부하(하위 전체)의 수"를 집계할 수 있습니다. 모든 행을 앵커로 삼아 각자의 서브트리를 펼친 뒤 루트별로 센 것입니다. 재귀 멤버 안에서는 집계를 쓰지 않고, 바깥 쿼리에서 `GROUP BY`로 센다는 점이 핵심입니다.

```sql
WITH RECURSIVE t(root, id) AS (
  SELECT id, id FROM emp                          -- 모든 직원이 자기 서브트리의 루트
  UNION ALL
  SELECT t.root, e.id FROM emp e JOIN t ON e.mgr_id = t.id
)
SELECT e.name, COUNT(*) - 1 AS 하위_인원      -- 자기 자신 1을 뺀다
FROM   t JOIN emp e ON e.id = t.root
GROUP  BY e.id, e.name ORDER BY e.id;
```

```text
('대표', 7)  ('개발총괄', 4)  ('영업총괄', 1)  ('백엔드팀장', 2)
('프론트팀장', 0)  ('백엔드A', 0)  ('백엔드B', 0)  ('영업팀장', 0)
```

이 쿼리는 모든 행에서 서브트리를 펼치므로 행 수가 "각 직원의 하위 인원 합"만큼 늘어납니다. 데이터가 크면 비용이 급격히 커질 수 있어, 아래 「성능 점검」 절에서 보는 것처럼 필요한 루트만 앵커에 두거나 미리 계산된 구조를 고려해야 합니다.

재귀 CTE는 계층 데이터가 아니어도 "연속된 값을 만드는 데" 쓰입니다. 달력 테이블 없이 날짜 목록을 만들어 매출이 없는 날을 채우는 식입니다.

```sql
WITH RECURSIVE d(day) AS (
  SELECT date('2026-12-28')
  UNION ALL
  SELECT date(day, '+1 day') FROM d WHERE day < '2027-01-02'
)
SELECT day FROM d;      -- 2026-12-28 … 2027-01-02, 6행 (SQLite 실행 결과)
```

## 순환 데이터와 무한 반복 막기

이제 가장 중요한 주제입니다. 위 조직도에서 대표(id=1)의 상사를 백엔드A(id=6)로 잘못 입력했다고 해 봅시다. 대표 → 개발총괄 → 백엔드팀장 → 백엔드A → 대표로 이어지는 고리가 생깁니다. 이 상태에서 가드 없는 재귀 CTE는 끝나지 않습니다. 이 글에서는 SQLite에서 이 잘못된 데이터를 만들어 네 가지 방어를 직접 실행해 보았습니다. (가드 없는 쿼리를 무제한으로 돌리면 장애가 되므로, 실제로는 깊이 제한이 걸린 쿼리로만 확인했습니다.)

```sql
UPDATE emp SET mgr_id = 6 WHERE id = 1;   -- 대표의 상사가 백엔드A: 순환 발생
```

### 방법 1: 지나온 경로를 기록하고 다시 방문하지 않기

가장 이식성이 좋은 방법은 `path` 컬럼에 방문한 `id`를 쌓고, 재귀 멤버의 `WHERE`에서 "이미 경로에 있는 노드는 제외"하는 것입니다. 구분자를 양쪽에 붙여(`,1,2,`) 부분 일치 오류(예: id 1과 11)를 막습니다.

```sql
WITH RECURSIVE org(id, depth, path) AS (
  SELECT id, 0, ',' || id || ',' FROM emp WHERE id = 1
  UNION ALL
  SELECT e.id, o.depth + 1, o.path || e.id || ','
  FROM   emp e JOIN org o ON e.mgr_id = o.id
  WHERE  instr(o.path, ',' || e.id || ',') = 0     -- 이미 지나온 노드는 제외
)
SELECT depth, path FROM org;
```

```text
(0, ',1,')
(1, ',1,2,')   (1, ',1,3,')
(2, ',1,2,4,') (2, ',1,2,5,') (2, ',1,3,8,')
(3, ',1,2,4,6,') (3, ',1,2,4,7,')
```

결과는 8행으로 정상 종료했습니다. 백엔드A(6)에서 다시 대표(1)로 올라가려는 행이 `path`에 이미 1이 있어 걸러진 것입니다. 이 방법의 장점은 순환이 있어도 정확한 경로를 얻는다는 점이고, 단점은 경로 문자열이 깊이만큼 길어져 메모리와 비교 비용이 늘어난다는 점입니다.

### 방법 2: UNION으로 이미 나온 행 제거하기

앞서 기반 기술에서 본 `UNION`은 중복 행을 제거합니다. 재귀 CTE를 `UNION ALL` 대신 `UNION`으로 연결하면, 이미 결과에 있는 행과 완전히 같은 행은 다시 추가되지 않아 순환이 끊깁니다. 단 컬럼에 `depth`나 `path`처럼 매번 달라지는 값이 있으면 행이 서로 달라져 중복으로 판정되지 않으므로, `id`만 내는 쿼리에서만 효과가 있습니다.

```sql
WITH RECURSIVE org(id) AS (
  SELECT 1
  UNION                                           -- UNION ALL이 아님
  SELECT e.id FROM emp e JOIN org o ON e.mgr_id = o.id
)
SELECT COUNT(*) FROM org;      -- SQLite 실행 결과: 8
```

이 방법은 코드가 가장 짧지만 깊이나 경로를 함께 구하지 못하고, 매 반복에서 중복 비교 비용이 든다는 한계가 있습니다. "순환이 있어도 도달 가능한 노드의 집합만 필요하다"는 질문에 적합합니다.

### 방법 3: 깊이 상한을 두어 최후의 안전망으로 쓰기

데이터가 어떻게 되어 있든 N단계 이상은 내려가지 않겠다는 조건을 `WHERE o.depth < 5`처럼 넣는 방법입니다. 순환 자체를 감지하지는 못하지만 폭주를 막아 줍니다. 순환 데이터에서 깊이 5로 제한해 돌리면 같은 노드가 여러 번 나와 총 11행(최대 깊이 5)이 반환되었습니다. 정상 데이터는 8행이므로 중복된 3행은 잘못된 결과입니다. 즉 깊이 제한은 "멈추게 하는 장치"이지 "정확한 결과를 보장하는 장치"가 아닙니다.

### 방법 4: 제품이 제공하는 상한과 CYCLE 절

제품마다 폭주를 막는 내장 장치가 있습니다. 아래는 공식 문서에서 확인한 내용이며, 이 글에서 서버를 띄워 실행해 보지는 못했습니다.

| 제품 | 반복 상한·순환 감지 수단 | 비고 |
|---|---|---|
| PostgreSQL 14 이상 | `CYCLE 컬럼 SET 표시컬럼 USING 경로컬럼` 절 | 순환을 감지하면 해당 행에서 반복을 멈추고 표시 컬럼을 켠다 |
| MySQL 8.0 이상 | 시스템 변수 `cte_max_recursion_depth`(기본 1000) | 초과하면 오류로 중단 |
| MariaDB | 시스템 변수 `max_recursive_iterations` | 설정 값은 버전별로 문서 확인 |
| Oracle 11gR2 이상 | `CYCLE 컬럼 SET 표시 TO 값 DEFAULT 값` 절 | 전통 방식은 `CONNECT BY NOCYCLE` |
| SQL Server | 힌트 `OPTION (MAXRECURSION n)`(기본 100) | RECURSIVE 키워드 없이 WITH 사용 |

PostgreSQL의 `CYCLE` 절을 쓴 예는 다음과 같습니다. 경로를 직접 관리하지 않아도 엔진이 대신 방문 기록을 유지합니다.

```sql
WITH RECURSIVE org(id, name, mgr_id, depth) AS (
  SELECT id, name, mgr_id, 0 FROM emp WHERE id = 1
  UNION ALL
  SELECT e.id, e.name, e.mgr_id, o.depth + 1
  FROM   emp e JOIN org o ON e.mgr_id = o.id
)
CYCLE id SET is_cycle USING path
SELECT * FROM org WHERE NOT is_cycle;
```

MySQL에서는 같은 순환이 발생하면 `cte_max_recursion_depth`에 도달해 오류로 끝나므로, "조용히 틀린 결과"보다는 "시끄럽게 실패"하는 쪽으로 동작합니다. 이 변수를 무작정 키워 오류를 없애는 것은 근본 해결이 아닙니다. 원인이 순환 데이터인지 정말 깊은 계층인지부터 확인하세요.

```sql
-- MySQL 8.0 이상: 현재 세션의 반복 상한 확인과 조정
SHOW VARIABLES LIKE 'cte_max_recursion_depth';
SET SESSION cte_max_recursion_depth = 2000;   -- 정상적으로 깊은 계층일 때만 신중히
```

## 깊이 우선과 너비 우선: 결과를 읽기 좋은 순서로

재귀 CTE의 출력 순서는 `ORDER BY` 없이는 보장되지 않습니다. 트리를 사람이 읽기 좋게 보이려면 두 가지 정렬이 주로 쓰입니다. **깊이 우선(depth-first)**은 부모 바로 아래에 그 자식의 서브트리를 모두 보여 주는 순서로, 위에서 본 `path` 기준 정렬이 그 예입니다. **너비 우선(breadth-first)**은 같은 깊이의 행을 먼저 모두 보여 주는 순서입니다. 같은 데이터를 `ORDER BY depth, id`로 정렬한 SQLite 결과는 다음과 같습니다.

```text
(0, '대표')
(1, '개발총괄') (1, '영업총괄')
(2, '백엔드팀장') (2, '프론트팀장') (2, '영업팀장')
(3, '백엔드A') (3, '백엔드B')
```

PostgreSQL과 Oracle은 이 정렬을 위한 전용 절 `SEARCH DEPTH FIRST BY ... SET ...`와 `SEARCH BREADTH FIRST BY ... SET ...`을 제공합니다(PostgreSQL은 14 이상). 이 절은 엔진이 순서용 컬럼을 대신 만들어 주므로 `path` 문자열을 직접 쌓을 필요가 줄어듭니다. 지원하지 않는 제품에서는 위처럼 경로나 깊이 컬럼을 직접 만들어 `ORDER BY`에 씁니다.

두 순서 중 무엇을 고르는가는 용도에 따라 다릅니다. 화면에 들여쓴 트리를 그릴 때는 깊이 우선이 편하고, "가까운 상위 조직부터 처리"하는 배치에는 너비 우선이 자연스럽습니다. 어느 쪽이든 정렬을 보장하려면 반드시 바깥 쿼리에서 명시적으로 `ORDER BY`를 줘야 합니다.

## 제품별 문법 차이

같은 개념이라도 제품마다 키워드와 제약이 다릅니다. 이식이 필요한 쿼리를 쓸 때 가장 자주 부딪히는 차이를 정리합니다. 아래 내용은 각 제품 공식 문서를 기준으로 했으며 직접 실행해 확인한 것은 아닙니다.

| 항목 | PostgreSQL | MySQL·MariaDB | Oracle | SQL Server |
|---|---|---|---|---|
| 재귀 키워드 | `WITH RECURSIVE` | `WITH RECURSIVE` | `WITH`만 사용(컬럼 목록 필수) | `WITH`만 사용 |
| 문자열 연결 | `||` 또는 `concat` | `CONCAT()`(`||`는 설정에 따라 OR) | `||` | `+` 또는 `CONCAT()` |
| 전용 순서·순환 절 | `SEARCH`, `CYCLE`(14+) | 없음(상한 변수) | `SEARCH`, `CYCLE` | 없음(`MAXRECURSION`) |
| 계층 전용 대안 문법 | 없음(확장 `ltree`) | 없음 | `CONNECT BY`, `LEVEL` | 없음(`hierarchyid` 타입) |
| 재귀 멤버 제약 | 집계·윈도우 함수 등 제한 | 집계·윈도우·LIMIT 등 제한 | 제품 문서 확인 | 집계·TOP 등 제한 |

MySQL에서 `||`는 기본 설정에서 논리 OR이므로, 이 글의 `path` 예제를 그대로 옮기면 오류나 엉뚱한 결과가 나옵니다. MySQL과 MariaDB에서는 `CONCAT(o.path, ' > ', e.name)`처럼 함수를 쓰세요. 또 재귀 멤버의 열 타입은 앵커의 타입을 따르므로, 문자열 경로가 앵커의 길이보다 길어져 잘리는 일이 없도록 앵커에서 충분한 길이로 `CAST`하는 것이 안전합니다. 이 부분은 MySQL 공식 문서의 재귀 CTE 절에 주의 사항으로 나와 있습니다.

Oracle에는 재귀 CTE보다 오래된 계층 쿼리 문법 `CONNECT BY`가 있습니다. 순환 처리용 `NOCYCLE`과 순환 여부를 알려 주는 의사 컬럼 `CONNECT_BY_ISCYCLE`, 깊이를 알려 주는 `LEVEL`, 경로를 만들어 주는 `SYS_CONNECT_BY_PATH` 함수가 함께 제공됩니다. Oracle 전용 환경이라면 더 짧게 쓸 수 있지만, 다른 제품으로 옮길 계획이 있으면 표준에 가까운 재귀 CTE가 유리합니다. Tibero처럼 Oracle과 호환성을 내세우는 제품의 지원 범위는 이 글에서 확인하지 못했으므로 사용 중인 버전의 매뉴얼을 확인하세요.

```sql
-- Oracle: 전통 계층 쿼리 (조직도 펼치기)
SELECT LEVEL AS depth, LPAD(' ', 2*(LEVEL-1)) || name AS tree
FROM   emp
START  WITH mgr_id IS NULL
CONNECT BY NOCYCLE PRIOR id = mgr_id
ORDER SIBLINGS BY id;
```

## 성능 점검: 인덱스와 실행 계획 읽기

재귀 CTE의 비용은 "반복 횟수 × 반복당 `JOIN` 비용"으로 결정됩니다. 반복당 `JOIN`은 `emp e JOIN org o ON e.mgr_id = o.id`이므로 `mgr_id`에 인덱스가 없으면 반복마다 `emp` 전체를 훑습니다. 그래서 부모 컬럼의 인덱스가 사실상 필수입니다. PostgreSQL에서 인덱스를 만들고 실행 계획을 확인하는 예입니다.

```sql
CREATE INDEX emp_mgr_id_idx ON emp (mgr_id);

EXPLAIN (ANALYZE, BUFFERS)
WITH RECURSIVE org AS (
  SELECT id, mgr_id, 0 AS depth FROM emp WHERE id = 2
  UNION ALL
  SELECT e.id, e.mgr_id, o.depth + 1 FROM emp e JOIN org o ON e.mgr_id = o.id
)
SELECT count(*) FROM org;
```

```text
-- 형태를 설명하기 위한 가상의 출력 (실제 측정값 아님)
Aggregate
  CTE org
    ->  Recursive Union
          ->  Index Scan using emp_pkey on emp
          ->  Nested Loop
                ->  WorkTable Scan on org o
                ->  Index Scan using emp_mgr_id_idx on emp e
```

계획에서 `Recursive Union`이 앵커와 재귀 멤버를 합치는 노드이고, `WorkTable Scan`이 앞서 설명한 직전 반복의 행을 읽는 노드입니다. 그 아래 `Index Scan using emp_mgr_id_idx`가 보이면 반복마다 인덱스로 자식을 찾는다는 뜻입니다. 같은 자리에 `Seq Scan on emp`가 보이면 인덱스가 없거나 쓰이지 않는 상태이므로 반복마다 전체 스캔이 일어난다고 의심해야 합니다. 실제 `loops` 값과 소요 시간은 본인 환경에서 직접 확인해야 합니다.

데이터 품질도 성능과 정확성에 직결됩니다. 순환, 자기 자신을 상사로 둔 행, 존재하지 않는 상사를 가리키는 행은 재귀 CTE를 돌리기 전에 점검 쿼리로 찾아낼 수 있습니다.

```sql
-- 1) 자기 자신을 부모로 둔 행
SELECT id FROM emp WHERE id = mgr_id;

-- 2) 존재하지 않는 부모를 가리키는 고아 행
SELECT e.id, e.mgr_id
FROM   emp e LEFT JOIN emp p ON p.id = e.mgr_id
WHERE  e.mgr_id IS NOT NULL AND p.id IS NULL;

-- 3) 루트가 정확히 하나인지 (조직도라면 보통 1)
SELECT COUNT(*) FROM emp WHERE mgr_id IS NULL;
```

```sql
-- 근본 방어: 자기 참조 외래 키와 자기 부모 금지 제약 (PostgreSQL 문법 예)
ALTER TABLE emp
  ADD CONSTRAINT emp_mgr_fk FOREIGN KEY (mgr_id) REFERENCES emp (id),
  ADD CONSTRAINT emp_no_self_mgr CHECK (id <> mgr_id);
```

외래 키와 `CHECK` 제약은 고아 행과 자기 부모를 입력 시점에 막아 줍니다. 그러나 A→B→A처럼 둘 이상이 이루는 고리는 이런 제약으로 막을 수 없으므로, 부모를 변경하는 애플리케이션 로직이나 트리거에서 "새 부모의 조상 중에 내가 있는가"를 같은 재귀 쿼리로 검사해야 합니다. 이 검사는 위 「거꾸로 올라가기와 집계」 절의 상위 조상 쿼리를 그대로 활용할 수 있습니다.

## 재귀 CTE 말고 다른 저장 방식은 언제 고려하나

인접 리스트와 재귀 CTE는 쓰기가 단순하지만, 읽기가 매우 잦고 계층이 깊고 큰 서비스에서는 다른 표현 방식을 고려하기도 합니다. 각각 장단점이 뚜렷합니다.

| 방식 | 저장하는 것 | 읽기(서브트리) | 쓰기(이동·삽입) | 주의 |
|---|---|---|---|---|
| 인접 리스트 + 재귀 CTE | 부모 id | 재귀 필요, 인덱스 중요 | 가장 단순 | 순환 방어 필요 |
| 경로 열거(materialized path) | `/1/2/4/` 같은 경로 문자열 | `LIKE '/1/2/%'`로 빠름 | 서브트리 경로 갱신 필요 | 경로 길이 제한 |
| 클로저 테이블(closure table) | (조상, 후손, 거리) 모든 쌍 | 단순 JOIN | 행이 많이 늘고 이동이 복잡 | 저장 공간 증가 |
| 중첩 집합(nested set) | 좌·우 번호 | 범위 조건으로 빠름 | 삽입 시 번호 대량 갱신 | 쓰기 많은 곳에 부적합 |
| 전용 타입(ltree, hierarchyid 등) | 제품 고유 경로 타입 | 전용 연산자·인덱스 | 제품 기능에 의존 | 이식성 낮음 |

선택 기준은 "읽기와 쓰기의 비율, 계층의 깊이, 이식성"입니다. 부서 몇백 개 규모의 조직도라면 재귀 CTE로도 충분한 경우가 많습니다. 반면 수십만 개 카테고리를 실시간 서브트리 조회로 쓰는 서비스는 경로 열거나 클로저 테이블이 유리할 수 있습니다. 어느 방식이 맞는지는 실제 데이터로 측정해 정해야 하며, 이 글에서는 이 방식들의 성능을 직접 비교 측정하지 않았습니다.

## 업무 예시: 카테고리를 옮기기 전에 순환부터 검사하기

쇼핑몰 관리자 화면에서 운영자가 "의류" 카테고리를 "여성의류" 아래로 옮기려 한다고 가정해 봅시다. 여성의류는 이미 의류의 하위입니다. 이 이동을 그대로 저장하면 의류 → 여성의류 → 의류로 고리가 생기고, 이후 모든 카테고리 트리 조회가 끝나지 않거나 상한 오류로 끝납니다. 이동을 저장하기 전에 "새 부모의 조상 중에 내가 있는가"를 확인하면 이 사고를 막을 수 있습니다. 앞 절의 조상 찾기 쿼리를 그대로 응용합니다.

```sql
-- :moving_id = 옮길 카테고리, :new_parent_id = 새 부모 (PostgreSQL 문법 예)
WITH RECURSIVE ancestors(id, parent_id, hop) AS (
  SELECT id, parent_id, 0 FROM category WHERE id = :new_parent_id
  UNION ALL
  SELECT c.id, c.parent_id, a.hop + 1
  FROM   category c JOIN ancestors a ON c.id = a.parent_id
  WHERE  a.hop < 100                      -- 이미 깨진 데이터에 대한 안전망
)
SELECT EXISTS (SELECT 1 FROM ancestors WHERE id = :moving_id) AS would_create_cycle;
```

결과가 `true`이면 저장을 거부하고 사용자에게 "하위 카테고리 아래로는 옮길 수 없습니다"라고 안내합니다. 이 검사와 `UPDATE`는 같은 트랜잭션 안에서 처리하는 것이 좋습니다. 두 운영자가 동시에 서로 반대 방향으로 이동을 저장하면 각자의 검사는 통과하고도 합쳐서 순환이 생길 수 있기 때문입니다. 동시성 문제는 `SELECT ... FOR UPDATE`로 관련 행을 잠그거나, 이동 작업을 직렬화하는 방법을 고려할 수 있습니다. 이 시나리오는 설명을 위한 가상의 업무이며, 위 쿼리를 실제 서비스에서 실행해 검증한 것은 아닙니다.

이처럼 재귀 CTE는 조회뿐 아니라 쓰기 전의 규칙 검증에도 쓰입니다. 조회용 쿼리를 한 번 제대로 만들어 두면 상위 조직 승인선 확인, 하위 부서 일괄 비활성화 대상 찾기, 삭제 전 영향 범위 점검 같은 운영 작업에 같은 구조를 재사용할 수 있습니다. 반대로 같은 구조를 여러 곳에 복사해 붙이면 순환 방어 조건이 빠진 변형이 생기기 쉬우므로, 뷰나 함수로 한 곳에 모아 두고 리뷰하는 것이 좋습니다.

## 한계와 적용 기준 Q&A

### Q. 재귀 CTE는 항상 일반 JOIN보다 느린가요?

항상 그렇지는 않습니다. 깊이가 고정되어 있고 작다면 일반 `JOIN`이 간단하고 최적화도 쉽습니다. 깊이가 가변이거나 알 수 없을 때 재귀 CTE의 가치가 큽니다. 속도는 반복 횟수, 반복당 처리 행 수, 인덱스 유무에 달려 있어 일반론으로 비교하기 어렵습니다. 본인 데이터로 `EXPLAIN`과 실제 시간을 측정하세요.

### Q. 반복 횟수 상한을 크게 올리면 안전한가요?

아닙니다. 상한은 폭주를 막는 마지막 안전장치이므로 올리면 위험이 커집니다. 상한 오류가 났다면 먼저 순환 데이터인지, 정말로 깊은 계층인지 위 점검 쿼리로 구분하세요. 순환이라면 데이터를 고치고 경로나 `CYCLE` 방어를 넣어야 합니다.

### Q. 재귀 멤버에서 집계나 `LIMIT`를 쓰고 싶습니다.

많은 제품이 재귀 멤버 안에서의 집계·윈도우 함수·`DISTINCT`·`LIMIT` 같은 구문을 제한합니다. 결과를 가공해야 한다면 재귀 CTE로 행을 모두 만든 뒤 바깥 쿼리나 별도 CTE에서 집계하세요. 위 서브트리 인원 수 쿼리가 그 방식입니다.

### Q. 날짜 생성에 재귀 CTE를 써도 되나요?

수십~수백 행 정도의 소규모 생성에는 간단하고 이식성도 좋습니다. 반복 상한(MySQL 기본 1000)이 걸릴 수 있고, 대량 생성은 제품의 전용 함수(예: PostgreSQL의 `generate_series`)가 더 효율적입니다. 달력 테이블을 미리 만들어 두는 방법도 흔합니다.

### Q. 이 글의 예제를 운영에 바로 적용해도 되나요?

그대로는 안 됩니다. SQLite 실행 결과는 원리를 보여 주는 용도이고, 제품별 문법은 공식 문서 기준이며 서버에서 직접 실행하지 못했습니다. 운영 데이터에 쓰기 전에 사용 중인 제품·버전에서 소량 데이터로 결과와 실행 계획을 확인하고, 순환·고아 행 점검 쿼리를 먼저 돌려 보세요.

### Q. 부모가 둘 이상인 구조(다중 상속, 부품 공유)도 재귀 CTE로 되나요?

가능합니다. 부모를 한 컬럼에 두는 대신 (부모, 자식) 쌍을 저장하는 연결 테이블을 만들고, 재귀 멤버의 `JOIN` 조건을 그 테이블로 바꾸면 됩니다. 이런 구조는 트리가 아니라 방향 그래프이므로, 같은 노드에 서로 다른 경로로 여러 번 도달해 결과 행이 중복될 수 있습니다. 중복이 문제라면 바깥 쿼리에서 `DISTINCT`로 줄이고, 순환 방어는 이 글의 경로 검사나 `CYCLE` 절을 그대로 적용하세요. 부품 명세서(BOM)에서 수량을 곱해 내려가는 계산도 같은 방식이지만, 수량 누적 컬럼의 타입과 오버플로를 함께 점검해야 합니다.

## 마무리

재귀 CTE는 "앵커가 출발점을 만들고, 재귀 멤버가 직전 층에서 다음 층을 만드는" 반복 구조입니다. 깊이를 모르는 트리를 한 쿼리로 펼칠 수 있지만, 순환 데이터는 반복을 끝나지 않게 만들 수 있으니 경로 검사, `UNION`, 깊이 제한, 제품의 `CYCLE` 절 중 하나 이상을 반드시 두어야 합니다. 그리고 부모 컬럼의 인덱스와 데이터 점검 쿼리, 외래 키 제약을 함께 갖추면 운영에서 안심하고 쓸 수 있는 도구가 됩니다.

<h3 class="references-heading">참고 자료</h3>

- [PostgreSQL 문서: WITH Queries (Common Table Expressions)](https://www.postgresql.org/docs/current/queries-with.html)
- [MySQL 8.4 Reference Manual: WITH (Common Table Expressions)](https://dev.mysql.com/doc/refman/8.4/en/with.html)
- [MariaDB Documentation: Recursive Common Table Expressions Overview](https://mariadb.com/kb/en/recursive-common-table-expressions-overview/)
- [Oracle Database SQL Language Reference: SELECT (subquery factoring, hierarchical queries)](https://docs.oracle.com/en/database/oracle/oracle-database/19/sqlrf/SELECT.html)
- [SQLite Documentation: WITH clause (recursive common table expressions)](https://www.sqlite.org/lang_with.html)
- [Microsoft Learn: WITH common_table_expression (Transact-SQL)](https://learn.microsoft.com/en-us/sql/t-sql/queries/with-common-table-expression-transact-sql)
