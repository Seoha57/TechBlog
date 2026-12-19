---
layout: post
title: "SQL NULL과 3값 논리: NOT IN이 빈 결과를 돌려주고 평균이 달라지는 이유를 직접 실행해 확인하는 법"
categories: [DBA]
tags: [dba, sql, null, three-valued-logic, not-in, not-exists, aggregate, unique-constraint, postgresql, oracle, mysql]
description: "NULL이 '값 없음'이 아니라 '알 수 없음'이라는 사실에서 3값 논리(TRUE·FALSE·UNKNOWN)를 도출하고, 비교·NOT IN·집계·정렬·조인·UNIQUE·CHECK에서 생기는 함정을 PostgreSQL 16에서 직접 실행한 결과로 확인합니다. IS DISTINCT FROM·COALESCE·NULLIF 같은 안전한 도구와 NULL 허용 컬럼 설계 기준, 진단 쿼리를 정리합니다."
---

## 먼저 답하기

### Q. NULL은 무엇이고, 왜 이렇게 자주 사고를 내나요?

**NULL**은 SQL에서 "값이 없다" 또는 "아직 모른다"를 나타내는 특별한 표시입니다. 숫자 0도 아니고 빈 문자열도 아닙니다. 0은 "수량이 0개"라는 분명한 값이고, 빈 문자열은 "길이가 0인 문자열"이라는 분명한 값이지만, NULL은 "그 칸에 무엇이 들어가야 하는지 알 수 없음"이라는 뜻입니다. 이 차이 때문에 SQL의 비교 연산은 참(TRUE)과 거짓(FALSE) 말고 **알 수 없음(UNKNOWN)**이라는 세 번째 결과를 가집니다. 이것을 **3값 논리(three-valued logic)**라고 부릅니다.

사고가 잦은 이유는 개발자의 머릿속에는 "참이 아니면 거짓"이라는 2값 논리가 박혀 있기 때문입니다. `grade <> 'GOLD'`라고 쓰면 등급이 GOLD가 아닌 모든 고객이 나올 것 같지만, 등급이 NULL인 고객은 "GOLD인지 아닌지 모른다"가 되어 결과에서 조용히 빠집니다. 오류 메시지도 나오지 않습니다. 쿼리는 정상적으로 끝나고, 틀린 결과만 남습니다.

### Q. 이 글을 읽으면 무엇을 할 수 있나요?

다음 네 가지를 할 수 있게 하는 것이 목표입니다. 첫째, NULL이 낀 `WHERE`·`JOIN`·`NOT IN`·집계의 결과를 손으로 예측합니다. 둘째, 같은 의도를 NULL에 안전한 형태(`IS DISTINCT FROM`, `NOT EXISTS`, `COALESCE`, `NULLIF`)로 바꿔 씁니다. 셋째, 컬럼을 `NULL` 허용으로 만들지 `NOT NULL`로 만들지 판단하는 기준을 세웁니다. 넷째, 운영 중인 테이블에서 NULL 때문에 생길 수 있는 위험을 진단 쿼리로 찾아냅니다.

### Q. 이 글의 실행 결과는 직접 돌려 본 것인가요?

글에 나오는 SQL 결과는 이 글을 쓰는 중에 PostgreSQL 16.15에서 실제로 실행해 얻은 출력을 옮긴 것입니다. 예제 테이블은 설명을 위해 만든 아주 작은 가상 데이터이며 실제 서비스의 데이터가 아닙니다. 반면 Oracle·MySQL·MariaDB·Tibero에서의 동작 차이는 이 글에서 직접 실행하지 않았습니다. 해당 제품에 관한 문장은 공식 문서에 근거해 "확인이 필요하다"는 형태로 적었고, 운영 환경에서 얼마나 자주 사고가 나는지 같은 통계는 직접 측정한 적이 없으므로 쓰지 않았습니다.

## 먼저 알아둘 기반 기술

이 글은 "모르는 값이 끼면 SQL이 어떻게 계산하는가"를 다룹니다. 그러려면 먼저 표(테이블)가 어떻게 행과 컬럼으로 이루어지는지, 비교 연산이 어떤 결과를 내는지, 쿼리의 각 절이 그 결과를 어떻게 사용하는지, 그리고 집계가 여러 행을 어떻게 한 값으로 줄이는지를 알아야 합니다. 가장 밑바닥 개념에서 시작해 NULL 직전까지 순서대로 쌓겠습니다. 마지막의 연결 지도 표에서 각 개념이 본문 어느 절로 이어지는지 정리합니다.

### 테이블·행·컬럼과 "칸이 비어 있다"는 상황

**관계형 데이터베이스(Relational Database)**는 데이터를 표 형태로 저장합니다. 표 하나가 **테이블(table)**, 가로 한 줄이 **행(row)**, 세로 한 줄이 **컬럼(column)**입니다. 고객 명부를 떠올리면 쉽습니다. 이름·전화번호·등급이 컬럼이고, 고객 한 명이 행 하나입니다. 그런데 현실의 데이터에는 빈칸이 생깁니다. 가입할 때 전화번호를 받지 않았을 수도 있고, 등급이 아직 부여되지 않았을 수도 있습니다. 이 빈칸을 데이터베이스가 어떻게 표현하느냐가 이 글의 출발점입니다.

빈칸을 표현하는 방법은 여러 가지가 있습니다. 전화번호 칸에 빈 문자열 `''`을 넣을 수도 있고, `'없음'`이나 `'N/A'` 같은 약속된 문자열을 넣을 수도 있고, 날짜 칸에 `9999-12-31` 같은 가짜 값을 넣을 수도 있습니다. 하지만 이런 임시 값은 "진짜 값과 구별되지 않는다"는 약점이 있습니다. SQL 표준은 이 문제를 위해 **NULL**이라는 전용 표시를 정의했습니다. 이 개념은 아래 「NULL은 값이 아니라 '알 수 없음' 표시다」 절에서 NULL과 빈 문자열이 어떻게 다른지 직접 확인할 때 쓰입니다.

### 비교 연산자와 불리언: 질문하고 참·거짓으로 대답받기

`grade = 'GOLD'`, `amount > 600`, `phone = ''` 같은 식을 **비교 식(comparison)**이라고 합니다. 비교 식은 두 값을 견주어 "그렇다"(**TRUE**) 또는 "아니다"(**FALSE**)로 답하는 질문입니다. 참·거짓 두 값만 가지는 값을 **불리언(boolean)**이라 부르고, 이 불리언을 `AND`, `OR`, `NOT`으로 엮어 복잡한 조건을 만듭니다. 프로그래밍 언어에서 `if (a > 0 && b > 0)`라고 쓰는 것과 같은 일을 SQL의 `WHERE a > 0 AND b > 0`이 합니다.

프로그래밍 언어에서는 불리언이 정확히 두 값뿐이라서 "참이 아니면 거짓"이 항상 성립합니다. 이 성질이 곧 "조건을 `NOT`으로 뒤집으면 나머지 전체가 나온다"는 직관의 근거입니다. SQL에서는 이 직관이 NULL 앞에서 무너집니다. 그래서 이 개념을 정확히 알고 있어야, 무엇이 달라지는지가 보입니다. 이 개념은 아래 「3값 논리: AND·OR·NOT이 UNKNOWN을 다루는 방법」 절에서 진리표를 확장하는 출발점이 됩니다.

### 쿼리의 필터링 절: WHERE·ON·HAVING과 CHECK는 결과를 어떻게 쓰는가

비교 식의 결과는 쿼리의 여러 위치에서 "이 행을 남길 것인가"를 결정하는 데 쓰입니다. **`WHERE`**는 테이블에서 읽어 온 행 중 조건에 맞는 행만 남깁니다. **`ON`**은 `JOIN`에서 두 테이블의 어떤 행끼리 짝을 지을지 정합니다. **`HAVING`**은 그룹으로 묶은 뒤 그룹 단위로 걸러 냅니다. 그리고 테이블 정의에 붙이는 **`CHECK` 제약(constraint)**은 새로 들어오는 행이 규칙을 지키는지 검사합니다.

중요한 점은 이 절들이 비교 결과를 해석하는 방식이 서로 다르다는 것입니다. `WHERE`·`ON`·`HAVING`은 "결과가 TRUE인 행만 남긴다"는 규칙을 쓰고, `CHECK`는 "결과가 FALSE인 행만 거부한다"는 규칙을 씁니다. 이 미묘한 차이가 같은 NULL을 만났을 때 한쪽에서는 행이 사라지고 다른 쪽에서는 통과하는 현상을 만듭니다. 이 개념은 아래 「함정 3: 조인에서 ON과 WHERE의 위치」 절과 「함정 4: UNIQUE·CHECK·인덱스」 절에서 직접 쓰입니다.

### 집계와 그룹: 여러 행을 한 값으로 줄이는 함수

**집계 함수(aggregate function)**는 여러 행을 입력받아 하나의 값으로 줄입니다. `COUNT`는 개수를, `SUM`은 합계를, `AVG`는 평균을, `MIN`·`MAX`는 최솟값·최댓값을 구합니다. `GROUP BY`는 같은 값을 가진 행끼리 묶어 그룹마다 집계를 계산하게 합니다. 월별 매출 합계나 등급별 고객 수를 구하는 쿼리가 대표적인 예입니다.

집계는 "각 행의 값을 하나씩 꺼내 계산한다"는 동작을 합니다. 그렇다면 꺼낸 값이 NULL일 때 어떻게 할지 규칙이 필요합니다. 계산에 넣을 것인가, 건너뛸 것인가, 결과를 NULL로 만들 것인가에 따라 평균이 달라지고 합계가 달라집니다. 이 개념은 아래 「함정 2: 집계·정렬·그룹에서 NULL은 어떻게 취급되나」 절에서 `COUNT(*)`와 `COUNT(컬럼)`이 다른 값을 내는 이유를 설명할 때 쓰입니다.

### 기반 개념 연결 지도

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
|---|---|---|
| 테이블·행·컬럼과 빈칸 | NULL은 값이 아니라 '알 수 없음' 표시다 | NULL과 빈 문자열·0·임시 값의 차이를 비교하는 기준 |
| 비교 연산자와 불리언 | 3값 논리: AND·OR·NOT이 UNKNOWN을 다루는 방법 | 2값 진리표를 3값으로 확장하는 출발점 |
| 필터링 절(WHERE·ON·HAVING·CHECK) | 함정 1: `<>`와 NOT IN, 함정 3: 조인에서 ON과 WHERE의 위치, 함정 4: UNIQUE·CHECK·인덱스 | TRUE만 통과/FALSE만 거부하는 규칙의 차이를 설명 |
| 집계와 그룹 | 함정 2: 집계·정렬·그룹에서 NULL은 어떻게 취급되나 | COUNT·AVG가 NULL을 건너뛰는 규칙을 이해하는 바탕 |
| 위 개념의 종합 | 안전하게 다루는 도구: IS DISTINCT FROM·COALESCE·NULLIF, NULL 허용 컬럼을 설계하는 기준 | 해결 도구와 설계 판단의 근거 |

## 실습 환경과 예제 데이터

이 글의 모든 결과를 같은 데이터로 재현할 수 있도록, 고객 5명과 차단 목록 2건, 주문 3건이 든 작은 예제를 먼저 만듭니다. 데이터에는 일부러 NULL을 여러 위치에 넣었습니다. 1번 고객은 등급이 NULL, 2번은 전화번호가 NULL, 4번은 전화번호가 빈 문자열이고 등급이 NULL, 5번은 추천인과 전화번호가 모두 NULL입니다. PostgreSQL이 아니어도 대부분의 문법은 그대로 동작하지만, 예외는 해당 위치에서 따로 짚겠습니다.

```sql
-- 결과의 NULL 표시를 눈에 띄게 하는 psql 설정 (PostgreSQL 클라이언트 전용)
\pset null '(null)'

CREATE TABLE customers(
  id          int  PRIMARY KEY,
  name        text NOT NULL,
  referrer_id int,
  phone       text,
  grade       text
);
INSERT INTO customers VALUES
  (1,'김하늘',NULL,'010-1111',NULL),
  (2,'이도윤',1,   NULL,      'GOLD'),
  (3,'박서연',1,   '010-3333','SILVER'),
  (4,'최민준',2,   '',        NULL),
  (5,'정유진',NULL,NULL,      'GOLD');

CREATE TABLE blocked(customer_id int);
INSERT INTO blocked VALUES (3),(NULL);

CREATE TABLE orders(id int, customer_id int, amount int);
INSERT INTO orders VALUES (1,2,1000),(2,2,500),(3,3,700);
```

`blocked` 테이블의 두 번째 행이 핵심 장치입니다. "차단 목록에 3번 고객이 있고, 또 하나는 누구인지 모르는 행이 있다"는 상황은 연동 시스템에서 흔히 만들어지는 데이터입니다. 이 한 행이 뒤에서 `NOT IN`을 통째로 무력화합니다. 실습은 모두 격리된 임시 데이터베이스에서 하고, 운영 데이터베이스에서 먼저 돌려 보지 않기를 권합니다.

## NULL은 값이 아니라 '알 수 없음' 표시다

앞서 기반 기술에서 본 "빈칸을 표현하는 여러 방법" 가운데 NULL만이 데이터베이스가 특별히 인식하는 표시입니다. 가장 먼저 확인할 것은 NULL을 같은지 비교할 수 있는가입니다. 직관적으로는 `NULL = NULL`이 참일 것 같지만, "알 수 없는 값"과 "알 수 없는 값"이 같은지는 역시 알 수 없습니다. 두 사람의 전화번호가 모두 비어 있다고 해서 두 번호가 같다고 말할 수는 없는 것과 같습니다.

<figure class="article-figure"><img src="{{ '/assets/images/sql-null-three-valued-logic.svg' | relative_url }}" alt="TRUE·FALSE·UNKNOWN 세 값에 대한 AND와 OR 진리표와 WHERE가 TRUE만 통과시킨다는 규칙"><figcaption>그림. SQL의 3값 논리에서 AND·OR 진리표와 필터링 절의 통과 규칙. 이미지 출처: 직접 제작</figcaption></figure>

```sql
SELECT NULL = NULL                 AS eq,
       NULL IS NULL                AS is_null,
       (NULL = NULL) IS NULL       AS eq_is_null,
       NULL IS DISTINCT FROM NULL  AS idf;
```

```text
   eq   | is_null | eq_is_null | idf
--------+---------+------------+-----
 (null) | t       | t          | f
```

`NULL = NULL`의 결과는 TRUE도 FALSE도 아닌 NULL(UNKNOWN)입니다. NULL인지 확인하려면 전용 연산자 **`IS NULL`**을 써야 하고, 이 연산자만이 NULL을 보고 TRUE를 돌려줍니다. 네 번째 열의 `IS DISTINCT FROM`은 "NULL끼리는 같은 것으로 보고 비교하는" 연산자로, 두 NULL에 대해 "다르지 않다"(FALSE)를 돌려줍니다. 뒤에서 이 연산자를 안전한 도구로 다시 쓰겠습니다.

NULL과 다른 "빈칸 표현"의 차이도 직접 보겠습니다. 4번 고객의 전화번호는 빈 문자열이고, 2번과 5번 고객은 NULL입니다.

```sql
SELECT id, phone,
       phone IS NULL AS is_null,
       phone = ''    AS is_empty
FROM customers ORDER BY id;
```

```text
 id |  phone   | is_null | is_empty
----+----------+---------+----------
  1 | 010-1111 | f       | f
  2 | (null)   | t       | (null)
  3 | 010-3333 | f       | f
  4 |          | f       | t
  5 | (null)   | t       | (null)
```

4번 고객은 "전화번호가 없다고 확실히 기록된" 행이고(빈 문자열), 2번과 5번 고객은 "전화번호를 모른다"고 기록된 행입니다. 이 구별은 데이터의 의미를 보존합니다. 대신 `phone = ''`을 NULL 행에 적용하면 FALSE가 아니라 UNKNOWN이 나온다는 점에 유의해야 합니다. 이 표 하나만 봐도, 같은 "비어 있음"을 두 가지로 섞어 저장하면 이후의 모든 조건식이 두 갈래로 갈라져야 한다는 사실이 드러납니다.

| 표현 방식 | 의미 | 비교 결과 | 주의점 |
|---|---|---|---|
| NULL | 값을 모르거나 해당 없음 | `= 'x'`는 UNKNOWN | `IS NULL`로만 확인 가능 |
| 빈 문자열 `''` | 길이 0인 문자열이라는 확실한 값 | `= ''`는 TRUE/FALSE | 제품에 따라 NULL과 같게 취급될 수 있음(아래 제품별 차이 참고) |
| 숫자 0 | 수량·금액이 0이라는 확실한 값 | `= 0`은 TRUE/FALSE | 평균·합계 계산에 그대로 들어감 |
| 가짜 값(`9999-12-31`, `'N/A'`) | 약속된 임시 표시 | 일반 값처럼 비교됨 | 진짜 값과 구별되지 않아 계산·정렬을 오염 |

## 3값 논리: AND·OR·NOT이 UNKNOWN을 다루는 방법

기반 기술에서 불리언이 참·거짓 두 값만 가진다고 했습니다. 3값 논리는 여기에 UNKNOWN을 더하되, "모르는 값이 결과에 영향을 주는가"를 기준으로 계산합니다. 규칙을 외우기보다 **"UNKNOWN을 TRUE로 바꿔도 FALSE로 바꿔도 결과가 같으면 그 결과가 답이고, 달라지면 UNKNOWN"** 이라는 원리를 이해하면 쉽습니다.

`FALSE AND UNKNOWN`을 보겠습니다. UNKNOWN이 TRUE였다면 `FALSE AND TRUE = FALSE`이고, FALSE였다면 `FALSE AND FALSE = FALSE`입니다. 어느 쪽이든 FALSE이므로 답은 FALSE입니다. 반면 `TRUE AND UNKNOWN`은 UNKNOWN이 TRUE면 TRUE, FALSE면 FALSE가 되어 결과가 갈리므로 UNKNOWN입니다. `OR`도 같은 원리라서 `TRUE OR UNKNOWN`은 TRUE, `FALSE OR UNKNOWN`은 UNKNOWN입니다. 위 그림의 진리표가 이 원리로 채워진 것입니다. 직접 확인해 봅니다.

```sql
SELECT (true  AND NULL)         AS t_and_n,
       (false AND NULL)         AS f_and_n,
       (true  OR  NULL)         AS t_or_n,
       (false OR  NULL)         AS f_or_n,
       (NOT NULL::boolean)      AS not_n;
```

```text
 t_and_n | f_and_n | t_or_n | f_or_n | not_n
---------+---------+--------+--------+--------
 (null)  | f       | t      | (null) | (null)
```

마지막 열이 가장 중요합니다. `NOT UNKNOWN`은 UNKNOWN입니다. "모르는 것의 반대도 모른다"는 이 성질 때문에, 조건을 `NOT`으로 뒤집어도 NULL인 행은 돌아오지 않습니다. 2값 논리에서 `WHERE 조건`과 `WHERE NOT 조건`이 전체 행을 정확히 둘로 나눈다는 직관이 3값 논리에서는 성립하지 않습니다. 두 결과를 합쳐도 NULL 행이 빠진 채로 남습니다.

그렇다면 UNKNOWN은 최종적으로 어떻게 처리될까요? 기반 기술에서 본 대로 `WHERE`·`ON`·`HAVING`은 TRUE인 행만 통과시킵니다. UNKNOWN은 FALSE와 똑같이 버려집니다. 그래서 필터를 거치고 나면 사용자의 눈에는 UNKNOWN과 FALSE의 차이가 보이지 않고, "조건에 맞지 않는 행"과 "조건에 맞는지 알 수 없는 행"이 구분 없이 사라진 결과만 남습니다. 이것이 NULL로 인한 버그가 조용한 이유입니다.

## 함정 1: `<>`와 NOT IN이 NULL을 만날 때

### 부정 비교는 NULL 행을 놓친다

"GOLD 등급이 아닌 고객을 모두 찾아라"라는 요구가 있다고 하겠습니다. 가장 자연스러운 쿼리는 `grade <> 'GOLD'`입니다. 결과를 보겠습니다.

```sql
SELECT id, name, grade FROM customers WHERE grade <> 'GOLD';
```

```text
 id |  name  | grade
----+--------+--------
  3 | 박서연 | SILVER
(1 row)
```

5명 중 GOLD가 2명(2번·5번)이므로 아닌 사람은 3명이어야 할 것 같은데 1명만 나왔습니다. 1번과 4번은 등급이 NULL이라 `NULL <> 'GOLD'`가 UNKNOWN이 되어 걸러졌습니다. 요구사항이 "등급이 GOLD가 아닌 사람"이라면 등급 미부여자도 포함하는 것이 보통의 의도입니다. 의도에 맞게 고치는 방법은 두 가지입니다.

```sql
-- 방법 A: NULL을 명시적으로 포함
SELECT id, name, grade FROM customers
WHERE grade <> 'GOLD' OR grade IS NULL;

-- 방법 B: NULL을 같은 값처럼 비교하는 연산자
SELECT id, name, grade FROM customers
WHERE grade IS DISTINCT FROM 'GOLD';
```

두 쿼리 모두 1번·3번·4번 고객 3명을 돌려줍니다. `IS DISTINCT FROM`은 PostgreSQL을 포함한 SQL 표준 계열의 연산자이고, MySQL에서는 같은 의미의 `NOT (grade <=> 'GOLD')`를 쓸 수 있습니다. Oracle에는 이 연산자가 없었던 시기가 있었으므로 사용 중인 버전의 문서를 확인하고, 없다면 방법 A를 쓰는 것이 안전합니다.

### NOT IN은 목록에 NULL이 하나만 있어도 빈 결과가 된다

더 위험한 함정은 `NOT IN`입니다. "차단 목록에 없는 고객"을 찾는 가장 흔한 쿼리를 실행해 보겠습니다.

```sql
SELECT id, name FROM customers
WHERE id NOT IN (SELECT customer_id FROM blocked);
```

```text
 id | name
----+------
(0 rows)
```

차단 목록에는 3번 고객 한 명뿐이므로 4명이 나와야 하는데 **한 행도 나오지 않았습니다.** 오류도 없이 빈 결과가 나옵니다. 이유는 3값 논리로 풀 수 있습니다. `id NOT IN (3, NULL)`은 `NOT (id IN (3, NULL))`이고, `id IN (3, NULL)`은 `id = 3 OR id = NULL`로 풀립니다. 예를 들어 `id = 1`이라면 `FALSE OR UNKNOWN`이므로 UNKNOWN이고, 거기에 `NOT`을 붙여도 UNKNOWN입니다. 목록에 NULL이 하나라도 있으면, 목록에 "정말 없다"는 사실을 단정할 수 없으므로 어떤 행도 TRUE를 얻지 못합니다. 3번 고객만 `FALSE`가 되어 빠질 뿐, 나머지는 모두 UNKNOWN으로 버려집니다.

같은 사실을 값 비교로 한 번 더 확인할 수 있습니다.

```sql
SELECT 1 IN (1,NULL)     AS a,
       2 IN (1,NULL)     AS b,
       2 NOT IN (1,NULL) AS c;
```

```text
 a |   b    |   c
---+--------+--------
 t | (null) | (null)
```

`IN`은 목록에서 하나라도 찾으면 TRUE가 되므로 NULL이 섞여도 동작합니다. 하지만 `NOT IN`은 "목록의 모든 원소와 다르다"를 증명해야 하므로, NULL 원소를 만나는 순간 증명이 불가능해집니다. 해결 방법은 세 가지입니다.

```sql
-- 방법 1: NOT EXISTS (NULL에 안전, 권장)
SELECT id, name FROM customers c
WHERE NOT EXISTS (SELECT 1 FROM blocked b WHERE b.customer_id = c.id);

-- 방법 2: 서브쿼리에서 NULL을 제거
SELECT id, name FROM customers
WHERE id NOT IN (SELECT customer_id FROM blocked WHERE customer_id IS NOT NULL);

-- 방법 3: 컬럼에 NOT NULL 제약을 걸어 애초에 NULL이 못 들어오게 함
ALTER TABLE blocked ALTER COLUMN customer_id SET NOT NULL;  -- 기존 NULL이 있으면 실패하므로 먼저 정리
```

방법 1과 2는 모두 1·2·4·5번 고객 4명을 돌려줍니다. `NOT EXISTS`는 NULL을 비교하지 않고 "조건에 맞는 행이 존재하는가"만 보기 때문에 NULL에 영향을 받지 않습니다. 그래서 서브쿼리를 쓰는 부정 조건에는 `NOT EXISTS`를 기본으로 삼는 것이 좋습니다. 방법 3은 근본 해결입니다. 이후 새 NULL이 들어오는 길 자체를 막기 때문에, 외래 키처럼 NULL이 의미 없는 컬럼이라면 가장 먼저 검토할 대상입니다.

| 방법 | NULL이 있어도 올바른가 | 장점 | 주의점 |
|---|---|---|---|
| `NOT IN (서브쿼리)` | 아니오(빈 결과) | 읽기 쉬움 | 서브쿼리 컬럼이 NULL 허용이면 위험 |
| `NOT IN` + `IS NOT NULL` 필터 | 예 | 수정이 작음 | 필터를 빠뜨리기 쉬움 |
| `NOT EXISTS` | 예 | NULL에 영향받지 않음 | 상관 서브쿼리 문법에 익숙해야 함 |
| `LEFT JOIN ... WHERE b.키 IS NULL` | 예(조인 키가 NOT NULL일 때) | 실행 계획이 안정적인 경우가 많음 | 중복 매칭이 있으면 행이 늘 수 있음 |

## 함정 2: 집계·정렬·그룹에서 NULL은 어떻게 취급되나

### COUNT(*)와 COUNT(컬럼)은 다른 값이다

기반 기술에서 집계는 값을 하나씩 꺼내 계산한다고 했습니다. 표준 SQL의 규칙은 "집계 함수는 입력 값이 NULL인 행을 건너뛴다"입니다. 단, `COUNT(*)`는 특정 컬럼이 아니라 행 자체를 세므로 NULL의 영향을 받지 않습니다.

```sql
SELECT count(*)                           AS cnt_all,
       count(grade)                       AS cnt_grade,
       count(DISTINCT grade)              AS cnt_distinct,
       count(*) FILTER (WHERE grade IS NULL) AS cnt_null
FROM customers;
```

```text
 cnt_all | cnt_grade | cnt_distinct | cnt_null
---------+-----------+--------------+----------
       5 |         3 |            2 |        2
```

전체 5행 가운데 등급이 있는 행은 3개이고(`count(grade)`), 서로 다른 등급은 GOLD와 SILVER 2개이며(`count(DISTINCT grade)`), NULL인 행은 2개입니다. "등급 입력률"을 구하고 싶다면 `count(grade) / count(*)`로 계산해야 합니다. `count(grade)`를 분모로 쓰면 항상 100%가 나오는 흔한 실수를 하게 됩니다.

### 평균과 합계는 NULL을 건너뛰고, 전부 NULL이면 NULL이 된다

```sql
SELECT sum(referrer_id), avg(referrer_id), avg(COALESCE(referrer_id,0))
FROM customers;

SELECT sum(referrer_id) FROM customers WHERE false;
```

```text
 sum |        avg         |          avg
-----+--------------------+------------------------
   4 | 1.3333333333333333 | 0.80000000000000000000
(1 row)

  sum
--------
 (null)
```

추천인 ID는 5명 중 3명(1, 1, 2)만 있으므로 합계는 4이고, `avg(referrer_id)`는 4를 NULL이 아닌 3개로 나눈 1.33입니다. NULL을 0으로 바꿔서 평균을 내면 4를 5로 나눈 0.8이 됩니다. 어느 쪽이 맞는지는 **업무 의미**로 정해야 합니다. "응답한 사람들의 평균 점수"라면 NULL을 건너뛴 평균이 맞고, "전 직원 평균 성과급(미지급 0원)"이라면 0으로 바꾼 평균이 맞습니다. 두 번째 쿼리처럼 조건에 맞는 행이 하나도 없을 때 `SUM`은 0이 아니라 NULL을 돌려줍니다. 화면이나 후속 계산에서 `NULL + 100`이 NULL이 되어 번지는 일이 흔하므로, 합계를 쓰는 곳에서는 `COALESCE(sum(...), 0)`으로 마무리하는 습관이 필요합니다.

### GROUP BY·DISTINCT는 NULL끼리 한 묶음으로 본다

비교에서는 `NULL = NULL`이 UNKNOWN이었지만, 그룹을 나누거나 중복을 제거할 때는 NULL들을 **같은 그룹**으로 취급합니다. 표준이 이 두 경우에만 NULL을 서로 "구별되지 않는 값(not distinct)"으로 정했기 때문입니다.

```sql
SELECT grade, count(*) FROM customers GROUP BY grade ORDER BY grade;
SELECT grade FROM customers ORDER BY grade;
SELECT grade FROM customers ORDER BY grade NULLS FIRST;
```

```text
 grade  | count
--------+-------
 GOLD   |     2
 SILVER |     1
 (null) |     2

 grade
--------
 GOLD
 GOLD
 SILVER
 (null)
 (null)

 grade
--------
 (null)
 (null)
 GOLD
 GOLD
 SILVER
```

NULL 2건이 한 그룹으로 묶여 count가 2가 되었습니다. 정렬에서 NULL이 앞에 오는지 뒤에 오는지는 제품마다 다릅니다. PostgreSQL은 오름차순에서 NULL을 맨 뒤에 두고, 이 동작은 `NULLS FIRST`·`NULLS LAST`로 바꿀 수 있습니다. Oracle도 기본은 NULL이 가장 큰 값처럼 뒤에 오며, MySQL은 반대로 NULL을 가장 작은 값으로 보아 오름차순에서 앞에 놓습니다. 이 글에서는 PostgreSQL만 직접 실행했으므로 다른 제품은 공식 문서로 확인하세요. 페이지 이동(keyset pagination)처럼 정렬 순서에 의존하는 로직에서는 NULL 위치가 제품에 따라 달라지면 결과가 어긋날 수 있어서, `NULLS FIRST/LAST`를 명시하거나 정렬 컬럼을 `NOT NULL`로 두는 것이 안전합니다.

`INTERSECT`·`UNION`·`DISTINCT` 같은 집합 연산도 NULL끼리를 같은 값으로 취급합니다. 예를 들어 `SELECT DISTINCT grade`는 GOLD, SILVER, NULL 3행을 돌려줍니다. 비교 연산자에서는 다르고 집합 연산에서는 같다는 이중 규칙은 외워 둘 수밖에 없는 부분입니다.

## 함정 3: 조인에서 ON과 WHERE의 위치

### 조인 조건의 NULL은 짝을 짓지 못한다

`JOIN`은 `ON` 조건이 TRUE인 행끼리만 짝을 짓습니다. 따라서 조인 키가 NULL인 행은 어떤 행과도 짝이 되지 못합니다. 추천인 이름을 붙이는 자기 조인(self join)에서 확인해 보겠습니다.

```sql
SELECT c.name, r.name AS referrer
FROM customers c JOIN customers r ON r.id = c.referrer_id
ORDER BY c.id;
```

```text
  name  | referrer
--------+----------
 이도윤 | 김하늘
 박서연 | 김하늘
 최민준 | 이도윤
(3 rows)
```

추천인이 없는 1번·5번 고객은 `referrer_id`가 NULL이라 결과에서 사라졌습니다. 의도가 "모든 고객과 추천인(있다면)"이었다면 `LEFT JOIN`으로 바꿔야 합니다. `LEFT JOIN`은 왼쪽 행을 모두 남기고, 짝이 없으면 오른쪽 컬럼을 NULL로 채우는 조인입니다.

### LEFT JOIN 뒤의 WHERE는 INNER JOIN으로 바꿔 버린다

`LEFT JOIN`으로 모든 고객을 남기려 했는데 결과가 줄어드는 사고가 있습니다. 주문 금액 조건을 `WHERE`에 두었을 때입니다.

```sql
-- (1) LEFT JOIN만: 고객 모두와 그 주문
SELECT c.name, o.amount
FROM customers c LEFT JOIN orders o ON o.customer_id = c.id
ORDER BY c.id, o.id;

-- (2) 금액 조건을 WHERE에 둠
SELECT c.name, o.amount
FROM customers c LEFT JOIN orders o ON o.customer_id = c.id
WHERE o.amount > 600
ORDER BY c.id;

-- (3) 금액 조건을 ON에 둠
SELECT c.name, o.amount
FROM customers c LEFT JOIN orders o ON o.customer_id = c.id AND o.amount > 600
ORDER BY c.id;
```

```text
(1)  name  | amount          (2)  name  | amount          (3)  name  | amount
    --------+--------            --------+--------            --------+--------
     김하늘 | (null)             이도윤 |   1000             김하늘 | (null)
     이도윤 |   1000             박서연 |    700             이도윤 |   1000
     이도윤 |    500             (2 rows)                     박서연 |    700
     박서연 |    700                                          최민준 | (null)
     최민준 | (null)                                          정유진 | (null)
     정유진 | (null)                                          (5 rows)
     (6 rows)
```

(1)은 6행입니다. 주문이 없는 고객도 amount가 NULL인 채로 남았습니다. (2)는 `WHERE o.amount > 600`이 NULL 행에서 UNKNOWN이 되어 주문이 없는 고객을 모두 지웠고, 결과는 `INNER JOIN`과 같아졌습니다. (3)은 같은 조건을 `ON` 안에 넣어, 조건에 맞는 주문만 짝을 짓고 나머지 고객은 NULL로 남겼습니다. 이 차이가 기반 기술에서 말한 "`ON`은 짝짓기, `WHERE`는 짝지은 뒤의 필터"라는 위치의 의미입니다. 외부 조인의 오른쪽 테이블 조건은 `ON`에 두는 것이 기본이며, 오른쪽 행이 없는 경우를 찾는 `WHERE o.id IS NULL`처럼 NULL 자체가 목적인 조건만 `WHERE`에 둡니다.

## 함정 4: UNIQUE·CHECK·인덱스

### UNIQUE는 NULL을 여러 번 허용하는 것이 표준이다

`UNIQUE` 제약은 "같은 값이 두 번 들어올 수 없다"를 보장합니다. 그런데 NULL끼리는 "같다"고 할 수 없으니(`NULL = NULL`이 UNKNOWN), 표준 동작은 NULL이 여러 번 들어와도 중복 위반이 아니라는 것입니다. 복합 UNIQUE에서 일부 컬럼만 NULL인 경우도 마찬가지입니다.

```sql
CREATE TABLE coupon(code text, owner_id int, UNIQUE(code, owner_id));
INSERT INTO coupon VALUES ('A',NULL),('A',NULL);
SELECT * FROM coupon;
```

```text
 code | owner_id
------+----------
 A    |   (null)
 A    |   (null)
```

`('A', NULL)`이 두 번 들어갔습니다. "쿠폰 코드 한 개당 소유자는 한 번만"이라는 규칙을 기대했다면 깨진 것입니다. PostgreSQL 15부터는 `UNIQUE NULLS NOT DISTINCT`로 NULL을 같은 값으로 취급하게 만들 수 있습니다.

```sql
CREATE TABLE coupon2(code text, owner_id int,
  UNIQUE NULLS NOT DISTINCT (code, owner_id));
INSERT INTO coupon2 VALUES ('A',NULL);
INSERT INTO coupon2 VALUES ('A',NULL);
```

```text
ERROR:  duplicate key value violates unique constraint "coupon2_code_owner_id_key"
DETAIL:  Key (code, owner_id)=(A, null) already exists.
```

두 번째 삽입이 거부되었습니다. 이 옵션이 없는 제품이나 버전에서는 `NOT NULL` 제약을 걸거나, NULL 대신 센티널 값을 쓰거나, 표현식 인덱스(`COALESCE(owner_id, 0)`)로 우회해야 합니다. UNIQUE와 NULL의 관계는 제품마다 달라 이관 때 사고가 나기 쉬우므로, 이 글에서 실행하지 않은 제품은 반드시 공식 문서와 테스트로 확인하세요.

### CHECK 제약은 FALSE만 거부한다

기반 기술에서 본 대로 `CHECK`는 결과가 FALSE일 때만 행을 거부합니다. UNKNOWN은 통과입니다.

```sql
CREATE TABLE emp(id int, salary int CHECK (salary > 0));
INSERT INTO emp VALUES (1, NULL);
SELECT * FROM emp;
```

```text
 id | salary
----+--------
  1 | (null)
```

`salary > 0`을 어기는 NULL이 그대로 들어갔습니다. 급여가 반드시 있어야 한다면 `CHECK`가 아니라 `NOT NULL`을 함께 걸어야 합니다. 이처럼 `WHERE`는 TRUE만 통과, `CHECK`는 FALSE만 거부라는 반대 규칙이 있다는 것을 알면 "규칙을 만들었는데 왜 막지 못하는지"가 설명됩니다.

### NULL과 인덱스: 조회가 가능한지와 쓸 만한지는 다른 문제다

PostgreSQL의 B-tree 인덱스는 NULL도 저장하므로 `IS NULL` 조건에도 인덱스를 쓸 수 있습니다. 다만 쓰느냐는 비용이 정합니다. 실습으로, 같은 테이블에 2만 건을 더 넣어 등급이 NULL인 행이 압도적으로 많은 상황을 만들고 실행 계획을 봅니다.

```sql
CREATE INDEX idx_grade ON customers(grade);
INSERT INTO customers
  SELECT g, 'u'||g, NULL, NULL, CASE WHEN g%100=0 THEN 'GOLD' END
  FROM generate_series(100,20099) g;
ANALYZE customers;

EXPLAIN (COSTS OFF) SELECT * FROM customers WHERE grade IS NULL;
EXPLAIN (COSTS OFF) SELECT * FROM customers WHERE grade = 'GOLD';
```

```text
        QUERY PLAN
---------------------------
 Seq Scan on customers
   Filter: (grade IS NULL)

               QUERY PLAN
-----------------------------------------
 Index Scan using idx_grade on customers
   Index Cond: (grade = 'GOLD'::text)
```

`grade IS NULL`은 전체 20,005행 중 19,802행에 해당하므로 인덱스를 거치는 것보다 테이블 전체를 읽는 것이 싸서 순차 스캔이 선택되었습니다. 반대로 드문 값인 `GOLD`는 인덱스를 사용했습니다. 이것은 "NULL은 인덱스를 못 쓴다"는 오해가 사실이 아님을 보여 줍니다(PostgreSQL 기준). 인덱스를 쓸지 여부는 NULL 여부가 아니라 **선택도**(조건에 맞는 행의 비율)가 결정합니다. 다만 제품에 따라 NULL을 인덱스에 저장하지 않는 경우도 있어서, Oracle의 단일 컬럼 B-tree 인덱스는 전부 NULL인 키를 저장하지 않는다는 점이 공식 문서에 설명되어 있습니다. 이관하거나 다른 제품에서 `IS NULL` 쿼리를 튜닝할 때는 이 차이를 먼저 의심해야 합니다.

## 안전하게 다루는 도구: IS DISTINCT FROM·COALESCE·NULLIF

지금까지의 함정을 피하는 도구를 정리합니다. 먼저 NULL을 기본값으로 바꾸는 `COALESCE`와, 특정 값을 NULL로 바꾸는 `NULLIF`입니다.

```sql
-- COALESCE: 왼쪽부터 처음 NULL이 아닌 값을 반환
-- NULLIF: 두 값이 같으면 NULL, 다르면 첫 번째 값을 반환
SELECT id, COALESCE(NULLIF(phone,''), '미등록') AS phone_label
FROM customers ORDER BY id;

SELECT 10 / NULLIF(0,0) AS safe_div;
SELECT 'a' || NULL AS concat_op, concat('a',NULL,'b') AS concat_fn;
```

```text
 id | phone_label
----+-------------
  1 | 010-1111
  2 | 미등록
  3 | 010-3333
  4 | 미등록
  5 | 미등록

 safe_div
----------
   (null)

 concat_op | concat_fn
-----------+-----------
 (null)    | ab
```

첫 쿼리는 빈 문자열과 NULL을 한꺼번에 "미등록"으로 통일합니다. `NULLIF(phone, '')`가 빈 문자열을 NULL로 바꾸고, 그 NULL을 `COALESCE`가 "미등록"으로 바꾸는 조합입니다. 둘째 쿼리의 `10 / NULLIF(0,0)`은 0으로 나누면 오류가 나는 대신 NULL을 돌려주는 관용구입니다. 셋째 쿼리는 문자열 이어 붙이기에서 `||` 연산자는 NULL이 하나라도 끼면 전체가 NULL이 되고, `concat()` 함수는 NULL을 빈 문자열처럼 건너뛴다는 차이를 보여 줍니다. 이 동작도 제품마다 다르니 주의가 필요합니다.

| 도구 | 하는 일 | 대표 사용처 | 주의점 |
|---|---|---|---|
| `IS NULL` / `IS NOT NULL` | NULL 여부 확인 | 미입력 행 찾기 | `= NULL`은 항상 UNKNOWN |
| `IS DISTINCT FROM` | NULL을 같은 값으로 보고 비교 | 변경 감지, 부정 비교 | 제품별 지원 확인(MySQL은 `<=>`) |
| `COALESCE(a, b, ...)` | 첫 번째 NULL 아닌 값 | 기본값 표시, 합계 마무리 | 인자 타입이 서로 호환되어야 함 |
| `NULLIF(a, b)` | 같으면 NULL | 0·빈 문자열 → NULL, 0 나눗셈 방지 | 의미를 바꾸므로 의도를 주석으로 남김 |
| `NOT EXISTS` | 존재 여부로 부정 조건 | 서브쿼리 부정 조건 | 상관 서브쿼리 인덱스 확인 |
| `NOT NULL` 제약 | NULL 입력 자체를 차단 | 필수 값, 외래 키 | 기존 NULL 정리 후 적용 |

## NULL 허용 컬럼을 설계하는 기준

도구를 아는 것만큼 중요한 것은 **애초에 NULL이 필요한 컬럼인가**를 정하는 설계 판단입니다. NULL이 허용되면 이 글에서 본 모든 함정이 그 컬럼에 대해 열립니다. 반대로 모든 컬럼을 `NOT NULL`로 만들고 가짜 값으로 채우면, 이번에는 가짜 값이 평균과 정렬을 오염시킵니다. 기준은 "빈칸의 의미가 도메인에서 실제로 존재하는가"입니다.

첫째, 업무 규칙상 반드시 있어야 하는 값(주문 번호, 생성 시각, 외래 키의 필수 관계)은 `NOT NULL`로 둡니다. 데이터베이스가 대신 지켜 주는 규칙이므로 애플리케이션 코드를 단순하게 만듭니다. 둘째, "아직 정해지지 않았다"가 정상적인 상태인 값(탈퇴 일시, 선택 입력 항목, 아직 부여되지 않은 등급)은 NULL을 허용합니다. 이때는 쿼리에 NULL 처리를 의식적으로 넣고, 테이블 정의에 "NULL이면 무엇을 뜻하는지"를 주석으로 남깁니다. 셋째, 하나의 NULL이 둘 이상의 의미를 가지는 경우(예: "모름"과 "해당 없음"이 모두 NULL)는 상태 컬럼을 분리하거나 별도 테이블로 나누는 것을 고려합니다. 넷째, 선택 속성이 많아 컬럼 대부분이 NULL인 테이블은 속성을 별도 테이블로 분리하면 NULL 자체가 사라집니다.

```sql
-- 컬럼 단위 NULL 허용 여부 확인 (표준 information_schema, 제품별 뷰 이름은 다를 수 있음)
SELECT column_name, is_nullable
FROM information_schema.columns
WHERE table_name = 'customers'
ORDER BY ordinal_position;
```

```text
 column_name | is_nullable
-------------+-------------
 id          | NO
 name        | NO
 referrer_id | YES
 phone       | YES
 grade       | YES
```

운영 테이블에서 NULL 비율을 가늠하는 데에는 통계 뷰도 쓸 수 있습니다. PostgreSQL의 `pg_stats.null_frac`은 최근 `ANALYZE` 시점의 추정 NULL 비율입니다(0~1).

```sql
SELECT attname, null_frac
FROM pg_stats
WHERE tablename = 'customers'
ORDER BY attname;
```

```text
   attname   | null_frac
-------------+------------
 grade       | 0.98985255
 id          |          0
 name        |          0
 phone       | 0.99985003
 referrer_id | 0.99985003
```

`null_frac`이 거의 1인 컬럼은 "사실상 쓰이지 않는 컬럼"이거나 "선택 속성이라 분리를 고려할 컬럼"일 수 있고, 거의 0인데 NULL 허용으로 남아 있는 컬럼은 `NOT NULL` 제약 후보입니다. 단, 이 수치는 통계 샘플에 근거한 추정이므로 확정 판단에는 `COUNT(*) FILTER (WHERE ... IS NULL)`로 실제 건수를 확인하세요.

## 제품별로 달라지는 지점

SQL 표준은 NULL의 기본 규칙을 정하지만 세부는 제품마다 다릅니다. 아래 표는 이 글을 쓰며 **직접 실행한 것은 PostgreSQL뿐**이고, 나머지는 공식 문서의 서술에 근거한 점검 목록입니다. 이관이나 이중 운영을 앞두었다면 각 항목을 대상 버전에서 직접 시험해야 합니다.

| 항목 | PostgreSQL(실행 확인) | Oracle(공식 문서 근거) | MySQL/MariaDB | 확인 방법 |
|---|---|---|---|---|
| 빈 문자열과 NULL | 서로 다른 값 | `VARCHAR2`에서 빈 문자열을 NULL로 취급 | 서로 다른 값 | `SELECT CASE WHEN '' IS NULL ...` |
| 오름차순 정렬의 NULL 위치 | 기본 뒤, `NULLS FIRST/LAST` 지원 | 기본 뒤, `NULLS FIRST/LAST` 지원 | NULL을 가장 작은 값으로 취급해 앞 | `ORDER BY`로 직접 확인 |
| UNIQUE의 NULL 중복 | 허용, 15부터 `NULLS NOT DISTINCT` 옵션 | 단일 컬럼 UNIQUE는 NULL 여러 개 허용, 복합 키 규칙은 문서 확인 | InnoDB는 NULL 여러 개 허용 | 중복 `INSERT` 실험 |
| NULL 안전 비교 | `IS DISTINCT FROM` | 버전에 따라 `DECODE`·`LNNVL` 등 | `<=>` | 사용 버전 문서 |
| 문자열 이어 붙이기 | `||`는 NULL 전파, `concat()`은 무시 | `||`는 NULL을 빈 문자열처럼 취급 | `CONCAT`은 NULL 전파 | 단위 쿼리로 확인 |

Oracle에서 빈 문자열이 NULL로 취급되는 점은 특히 이관 시 사고 원인이 됩니다. PostgreSQL에서 `phone = ''`으로 "미입력"을 찾던 쿼리를 Oracle로 옮기면 빈 문자열 비교는 항상 UNKNOWN이 되어 아무 행도 나오지 않습니다. 반대 방향도 마찬가지로 이관 전에 NULL·빈 문자열을 포함한 경계 데이터 테스트를 반드시 포함해야 합니다. Tibero는 Oracle과 높은 호환성을 지향하지만, 이 글에서는 직접 확인하지 않았으므로 해당 버전의 공식 문서와 테스트로 검증하시기 바랍니다.

## 업무 예시: 쿠폰 발송 대상 쿼리의 NULL 점검

마케팅팀이 "차단 목록에 없고, 등급이 GOLD가 아니며, 전화번호가 등록된 고객"에게 쿠폰 문자를 보내는 대상을 뽑아 달라고 요청했다고 가정하겠습니다(가상의 사례입니다). 처음 작성한 쿼리는 다음과 같습니다.

```sql
-- 초안: 결과가 비어 있다
SELECT id, name, phone
FROM customers
WHERE id NOT IN (SELECT customer_id FROM blocked)
  AND grade <> 'GOLD'
  AND phone <> '';
```

이 쿼리는 세 군데에서 NULL에 걸립니다. `blocked.customer_id`에 NULL이 있으면 첫 조건이 전체를 UNKNOWN으로 만들어 결과가 비고, 설령 그 문제가 없더라도 `grade <> 'GOLD'`는 등급 미부여자를 빼고, `phone <> ''`는 전화번호가 NULL인 사람을 뺍니다. 요구사항을 문장으로 다시 읽어 NULL의 의도를 결정합니다. 등급이 NULL이면 GOLD가 아니므로 포함하고, 전화번호는 NULL이나 빈 문자열이면 제외해야 하므로 다음과 같이 고칩니다.

```sql
SELECT c.id, c.name, c.phone
FROM customers c
WHERE NOT EXISTS (SELECT 1 FROM blocked b WHERE b.customer_id = c.id)
  AND c.grade IS DISTINCT FROM 'GOLD'
  AND NULLIF(c.phone, '') IS NOT NULL
ORDER BY c.id;
```

예제 데이터에서 이 쿼리는 1번(김하늘, 010-1111)만 돌려줍니다. 3번은 차단 목록에 있고, 2번·5번은 GOLD이거나 전화번호가 없고, 4번은 전화번호가 빈 문자열이라 제외됩니다. 쿼리를 배포하기 전에는 "NULL이 포함된 경계 행"을 테스트 데이터로 만들어 기대 결과를 손으로 계산해 두고 실행 결과와 대조하는 것이 가장 확실한 검증입니다. 진단 용도로는 현재 테이블에 이 글의 함정이 숨어 있는지 찾는 쿼리를 아래처럼 몇 개 돌려 볼 수 있습니다.

```sql
-- 1) NOT IN 서브쿼리가 참조하는 컬럼에 NULL이 이미 있는가?
SELECT count(*) AS null_rows FROM blocked WHERE customer_id IS NULL;

-- 2) 빈 문자열과 NULL이 섞여 있는가? (둘 다 0보다 크면 표현이 이중화된 것)
SELECT count(*) FILTER (WHERE phone IS NULL) AS null_cnt,
       count(*) FILTER (WHERE phone = '')    AS empty_cnt
FROM customers;

-- 3) 조인 키에 NULL이 있어 INNER JOIN에서 사라지는 행은 몇 개인가?
SELECT count(*) FROM customers WHERE referrer_id IS NULL;
```

세 쿼리 모두 읽기 전용이라 운영 데이터베이스에서도 부담이 적은 편이지만, 대형 테이블에서는 전체 스캔이 일어날 수 있으므로 읽기 복제본이나 점검 시간대에 실행하시기를 권합니다. 결과가 0이 아니라면 해당 컬럼에 `NOT NULL` 제약을 걸 수 있는지, 아니면 쿼리를 NULL 안전한 형태로 바꿔야 하는지를 정하는 것이 다음 단계입니다.

## 한계와 적용 기준 Q&A

### Q. 모든 컬럼을 NOT NULL로 하고 기본값을 채우면 되지 않나요?

모든 컬럼에 적용하는 것은 권하지 않습니다. 필수 값에는 `NOT NULL`이 훌륭한 안전장치지만, "탈퇴 일시"처럼 값이 없는 상태가 정상인 컬럼에 `9999-12-31` 같은 가짜 값을 채우면 평균·기간 계산·정렬이 조용히 오염됩니다. 가짜 값은 진짜 값과 구별되지 않으므로, 의미가 NULL인 곳은 NULL로 두고 쿼리에서 다루는 편이 낫습니다. 판단 기준은 "이 칸이 비어 있는 상태가 도메인에 실제로 존재하는가"입니다.

### Q. `IN`은 NULL이 있어도 괜찮은데 `NOT IN`만 위험한 이유는 무엇인가요?

`IN`은 "목록의 어느 한 원소와 같다"를 찾는 논리합(OR)이므로 하나라도 TRUE면 나머지 UNKNOWN은 영향을 주지 못합니다(`TRUE OR UNKNOWN = TRUE`). `NOT IN`은 "목록의 모든 원소와 다르다"를 증명하는 논리곱(AND)이 되어, NULL 원소가 하나라도 UNKNOWN을 만들면 전체가 UNKNOWN이 됩니다(`TRUE AND UNKNOWN = UNKNOWN`). 앞서 본 진리표의 비대칭이 그대로 나타난 것입니다.

### Q. NULL을 건너뛰는 집계 결과가 업무 의미와 다르면 어떻게 하나요?

집계 직전에 NULL을 어떻게 볼지 쿼리에 명시하세요. 응답자 평균이라면 그대로 `AVG`를, 미응답을 0으로 볼 업무라면 `AVG(COALESCE(x,0))`를 씁니다. 중요한 점은 어느 쪽이든 **선택을 코드에 드러내는 것**입니다. 리포트의 정의 문서에도 분모가 무엇인지 적어 두면, 나중에 "평균이 왜 다르냐"는 문의가 줄어듭니다.

### Q. `WHERE col = NULL`을 `WHERE col IS NULL`로 모두 바꾸면 끝인가요?

그 오류는 가장 먼저 고쳐야 하지만 끝은 아닙니다. 위에서 본 `<>`, `NOT IN`, `LEFT JOIN` 뒤의 `WHERE`, `UNIQUE`, `CHECK`는 `= NULL`을 직접 쓰지 않아도 NULL에 걸립니다. 검토 시에는 "이 컬럼이 NULL일 수 있는가"를 컬럼별로 먼저 확인하고, NULL 가능성이 있으면 모든 비교·조인·집계에서 어떻게 동작할지 따져 보는 체크리스트를 쓰는 것이 좋습니다.

### Q. 이 글의 결과를 Oracle·MySQL·Tibero에도 그대로 적용할 수 있나요?

기본 원리(3값 논리, `WHERE`는 TRUE만 통과, 집계는 NULL을 건너뜀)는 표준이라 대부분 공통입니다. 그러나 빈 문자열의 취급, 정렬에서의 NULL 위치, `UNIQUE`의 세부, 문자열 연결, 인덱스의 NULL 저장은 제품마다 다릅니다. 이 글은 PostgreSQL 16에서만 실행했으므로, 다른 제품에서는 해당 쿼리를 작은 테이블에서 직접 돌려 같은 결과가 나오는지 확인한 뒤 적용하세요.

### Q. 애플리케이션 코드(Java·Python 등)의 null과 SQL의 NULL은 같은가요?

비슷하지만 같지 않습니다. 코드의 `null == null`은 보통 `true`이지만 SQL의 `NULL = NULL`은 UNKNOWN입니다. ORM이 `findByGrade(null)` 같은 호출을 `grade = NULL`로 만들면 아무 행도 나오지 않을 수 있으므로, ORM이 생성한 SQL을 로그로 확인하고 NULL 조건은 `IS NULL`로 변환되는지 검증해야 합니다. 이 글에서는 특정 ORM의 동작을 직접 확인하지 않았습니다.

## 마무리

NULL은 "값이 없다"가 아니라 "알 수 없다"는 뜻이고, 그래서 SQL은 TRUE·FALSE에 UNKNOWN을 더한 3값 논리로 동작합니다. `WHERE`·`ON`·`HAVING`은 TRUE만 통과시키고 `CHECK`는 FALSE만 거부하며, `NOT`으로 뒤집어도 UNKNOWN은 그대로이기 때문에 `<>`와 `NOT IN`, `LEFT JOIN` 뒤의 `WHERE`가 행을 조용히 지웁니다. 집계는 NULL을 건너뛰고, 그룹과 집합 연산은 NULL을 같은 값으로 묶고, `UNIQUE`는 NULL 여러 개를 허용합니다.

실무에서는 다음 순서로 점검하면 좋습니다. 먼저 컬럼이 NULL 허용인지 확인하고, 필수 값에는 `NOT NULL`을 걸어 문제의 범위를 줄입니다. 그다음 부정 조건은 `NOT EXISTS`나 `IS DISTINCT FROM`으로 쓰고, 외부 조인의 조건은 `ON`에 둡니다. 집계에서는 NULL을 건너뛸지 0으로 볼지 업무 의미로 정해 코드에 드러내고, 마지막으로 NULL이 든 경계 행을 테스트 데이터로 만들어 기대 결과를 손으로 계산해 대조합니다. 이 순서를 습관으로 만들면, 오류 메시지 없이 틀리는 가장 흔한 SQL 버그 한 종류를 미리 막을 수 있습니다.

<h3 class="references-heading">참고 자료</h3>

- [PostgreSQL 16 문서: Comparison Functions and Operators (IS NULL, IS DISTINCT FROM)](https://www.postgresql.org/docs/16/functions-comparison.html)
- [PostgreSQL 16 문서: Logical Operators (3값 논리 진리표)](https://www.postgresql.org/docs/16/functions-logical.html)
- [PostgreSQL 16 문서: Conditional Expressions (COALESCE, NULLIF)](https://www.postgresql.org/docs/16/functions-conditional.html)
- [PostgreSQL 16 문서: Unique Constraints (NULLS NOT DISTINCT)](https://www.postgresql.org/docs/16/ddl-constraints.html)
- [PostgreSQL 16 문서: Indexes and ORDER BY / NULLS FIRST·LAST](https://www.postgresql.org/docs/16/indexes-ordering.html)
- [Oracle Database SQL Language Reference 19c: Nulls](https://docs.oracle.com/en/database/oracle/oracle-database/19/sqlrf/Nulls.html)
- [MySQL 8.4 Reference Manual: Working with NULL Values](https://dev.mysql.com/doc/refman/8.4/en/working-with-null.html)
- [MariaDB Documentation: NULL Values](https://mariadb.com/kb/en/null-values/)
