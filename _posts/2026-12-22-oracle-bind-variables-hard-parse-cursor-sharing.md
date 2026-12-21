---
layout: post
title: "Oracle 바인드 변수와 하드 파싱: 라이브러리 캐시가 같은 SQL을 알아보는 방식과 커서 공유 진단 쿼리"
categories: [DBA]
tags: [dba, oracle, bind-variable, hard-parse, soft-parse, cursor-sharing, library-cache, shared-pool, v$sql, adaptive-cursor-sharing]
description: "Oracle이 SQL을 처리할 때 소프트 파싱과 하드 파싱이 갈리는 지점, 라이브러리 캐시가 SQL 텍스트로 커서를 찾는 원리, 리터럴 SQL이 shared pool을 어지럽히는 과정과 바인드 변수 전환 방법을 정리합니다. 바인드 피킹·적응형 커서 공유의 대가, CURSOR_SHARING=FORCE의 쓸 곳과 한계, V$SQL·V$SYSSTAT 기반 진단 쿼리를 제공합니다."
---

## 먼저 답하기

### Q. 바인드 변수는 무엇이고, 왜 Oracle 튜닝 글마다 빠지지 않나요?

바인드 변수(bind variable)는 SQL 문장 안에서 값 자리를 `:id`처럼 이름표로 비워 두고, 실행할 때 값을 따로 넘기는 방식입니다. `WHERE id = 101` 대신 `WHERE id = :id`로 쓰고 값 101을 따로 전달하는 것입니다. 이렇게 하면 값이 바뀌어도 SQL 문장의 글자가 그대로이므로, Oracle이 이전에 만들어 둔 실행 계획을 재사용할 수 있습니다. 글자가 한 자라도 다르면 Oracle은 완전히 새로운 SQL로 보고 계획을 처음부터 다시 만들기 때문에, 값마다 다른 문장을 만드는 코드는 서버의 CPU와 메모리를 빠르게 소모합니다.

### Q. 하드 파싱과 소프트 파싱은 무엇이 다른가요?

파싱(parsing)은 SQL 문장을 읽고 해석해 실행 가능한 형태로 만드는 단계입니다. 하드 파싱(hard parse)은 메모리에서 같은 SQL을 찾지 못해 최적화(옵티마이저가 통계를 보고 접근 경로를 비교해 계획을 만드는 일)부터 모두 새로 하는 경우입니다. 소프트 파싱(soft parse)은 같은 SQL이 이미 메모리에 있어서 문법·권한 검사 정도만 하고 기존 계획을 가져다 쓰는 경우입니다. 하드 파싱이 훨씬 비싸고, 여러 세션이 동시에 하드 파싱을 하면 공유 메모리의 보호 장치(래치·뮤텍스)에서 줄을 서게 됩니다.

### Q. 이 글을 읽으면 무엇을 할 수 있나요?

"우리 DB에 리터럴 SQL이 얼마나 쌓였는지", "하드 파싱 비율이 높은지", "같은 SQL의 자식 커서가 왜 여러 개인지"를 직접 조회해 판단하는 진단 쿼리를 쓸 수 있습니다. 그리고 애플리케이션 코드를 바인드 변수 방식으로 바꾸는 방법, 바꿀 수 없을 때의 `CURSOR_SHARING=FORCE` 선택지, 바인드 변수를 쓰면 오히려 계획이 불안정해지는 경우(데이터 쏠림)의 대응을 이해하게 됩니다.

### Q. 이 글의 실행 결과는 직접 돌려 본 것인가요?

아닙니다. 이 글을 쓴 환경에는 Oracle 데이터베이스가 없어서 아래의 출력은 모두 "형식을 설명하기 위한 가상 예시"이며, 실제 측정값이 아닙니다. 뷰 이름과 컬럼, 파라미터 동작은 Oracle Database 19c 공식 문서를 근거로 썼습니다. 숫자(건수·비율)는 읽는 법을 보여 주려고 임의로 정한 값이므로, 여러분의 환경에서 같은 쿼리를 실행해 실제 값을 확인해야 합니다.

## 먼저 알아둘 기반 기술

이 절은 본문을 읽는 데 필요한 개념을 아래에서 위로 쌓습니다. SQL이 데이터베이스 안에서 어떤 단계를 거쳐 실행되는지, 그 결과물인 실행 계획이 무엇이고 어떻게 정해지는지, 그것을 담아 두는 메모리 구조는 무엇인지, 그리고 여러 세션이 그 메모리를 함께 쓸 때 왜 줄을 서는지 순서로 이어 갑니다.

### SQL 처리 단계: 파싱, 최적화, 실행, 페치

SQL은 "무엇을 원하는가"만 말하는 선언형 언어여서, 데이터베이스가 "어떻게 가져올 것인가"를 스스로 정해야 합니다. 그래서 문장 하나가 실행되기까지 여러 단계를 거칩니다. 먼저 문법이 맞는지, 참조한 테이블과 열이 실제 있는지, 사용자에게 권한이 있는지 검사하고(파싱), 그다음 가장 싸 보이는 방법을 골라 계획을 만들고(최적화), 계획대로 실행하고, 결과 행을 클라이언트에 가져다줍니다(페치). 음식점에 비유하면 주문서 접수와 확인, 조리법 결정, 조리, 서빙에 해당합니다.

이 단계 구분을 알아야 하는 이유는 하드 파싱과 소프트 파싱이 "어느 단계까지 다시 하는가"로 정의되기 때문입니다. 소프트 파싱은 앞쪽 검사만 하고 비싼 최적화를 건너뛰며, 하드 파싱은 전부 다시 합니다. 이 개념은 아래 「하드 파싱과 소프트 파싱: 무엇을 다시 하는가」 절에서 비용 차이를 설명하는 데 쓰입니다.

### 실행 계획과 옵티마이저: 계획을 만드는 일이 왜 비싼가

실행 계획(execution plan)은 데이터를 어떤 순서와 방법으로 읽을지 적은 조리법입니다. 예를 들어 인덱스를 타고 읽을지 테이블 전체를 읽을지, 두 테이블을 어떤 순서로 조인할지가 계획에 담깁니다. 이를 고르는 프로그램이 옵티마이저(optimizer)이며, 테이블 행 수와 열 값의 분포 같은 통계 정보를 보고 각 방법의 예상 비용을 계산해 가장 낮은 것을 고릅니다.

비교해야 할 후보 계획이 많을수록, 통계를 읽어 계산할 것이 많을수록 최적화는 비싸집니다. 그래서 한 번 만든 계획을 버리지 않고 메모리에 보관해 두었다가 같은 SQL이 오면 다시 쓰는 구조가 필요해졌고, 이것이 바인드 변수 논의의 출발점입니다. 한편 계획이 "통계와 값의 분포"에 의존한다는 사실은 아래 「바인드 변수의 대가: 바인드 피킹과 적응형 커서 공유」 절에서 같은 계획을 모든 값에 쓰면 왜 위험할 수 있는지를 설명하는 근거가 됩니다.

### SGA, shared pool, 라이브러리 캐시: 계획이 사는 곳

SGA(System Global Area)는 Oracle 인스턴스가 시작할 때 잡는, 모든 세션이 함께 쓰는 공유 메모리 영역입니다. 그 안의 shared pool은 SQL 문장, 실행 계획, 딕셔너리 정보 등을 담아 두는 구역이고, 다시 그 안에서 파싱된 SQL과 계획을 보관하는 곳이 라이브러리 캐시(library cache)입니다. 각 SQL의 파싱 결과와 계획은 "커서(cursor)"라는 단위의 메모리 구조로 저장됩니다.

라이브러리 캐시가 SQL을 찾는 방법이 핵심입니다. 새 SQL이 오면 문장의 텍스트로 해시 값을 만들고 그 값으로 이미 있는 커서를 찾습니다. 즉 같은 SQL인지는 "의미"가 아니라 "글자"로 판단합니다. 이 사실은 아래 「라이브러리 캐시는 SQL 텍스트로 찾는다」 절에서 공백·대소문자·리터럴 차이가 모두 다른 SQL이 되는 이유로 이어집니다. 또 shared pool의 크기는 유한하므로, 문장이 무한히 늘어나면 메모리 부족과 캐시 밀어내기(aging out)가 생기는데, 이는 아래 「리터럴 SQL이 shared pool에 남기는 흔적」 절의 주제입니다.

### 래치와 뮤텍스: 공유 메모리를 지키는 자물쇠

여러 세션이 같은 공유 메모리 구조를 동시에 읽고 고치면 내용이 깨질 수 있으므로, Oracle은 짧은 시간 동안만 잠그는 가벼운 자물쇠를 씁니다. 래치(latch)와 뮤텍스(mutex, mutual exclusion의 줄임말)가 그것이며, 트랜잭션 잠금(락)보다 훨씬 가볍고 짧게 잡습니다. 은행 창구에 번호표 기계가 하나뿐이라면 아무리 창구 직원이 많아도 번호표를 뽑는 곳에서 줄이 생기는 것과 같은 원리입니다.

하드 파싱은 새 커서를 만들어 라이브러리 캐시에 등록하는 일이라 이 자물쇠를 많이 잡습니다. 동시에 접속한 세션이 많은 시스템에서 하드 파싱이 쏟아지면 CPU는 여유가 있는데도 자물쇠 대기로 처리량이 떨어질 수 있습니다. 이 개념은 아래 「리터럴 SQL이 shared pool에 남기는 흔적」 절의 대기 이벤트 설명과 「진단 쿼리 모음」 절의 해석에서 쓰입니다.

### 기반 개념 연결 지도

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
|---|---|---|
| SQL 처리 단계 | 하드 파싱과 소프트 파싱: 무엇을 다시 하는가 | 두 파싱의 비용 차이를 단계로 설명 |
| 실행 계획과 옵티마이저 | 바인드 변수의 대가: 바인드 피킹과 적응형 커서 공유 | 값 분포에 따라 계획이 달라지는 이유 |
| SGA·shared pool·라이브러리 캐시 | 라이브러리 캐시는 SQL 텍스트로 찾는다 | 커서가 저장되고 조회되는 구조 |
| SGA·shared pool(용량) | 리터럴 SQL이 shared pool에 남기는 흔적 | 커서 폭증과 메모리 압박 |
| 래치·뮤텍스 | 리터럴 SQL이 shared pool에 남기는 흔적 | 하드 파싱 경합의 원인 |
| 래치·뮤텍스 | 진단 쿼리 모음 | 대기 이벤트·파싱 통계 해석 |
| 실행 계획과 옵티마이저 | CURSOR_SHARING=FORCE: 코드를 못 고칠 때 | 리터럴을 바인드로 바꿀 때의 계획 영향 |

## 실습 환경과 읽는 법

이 글의 SQL은 Oracle Database 19c 기준으로 작성했고, 동적 성능 뷰(`V$SQL`, `V$SQLAREA`, `V$SYSSTAT`, `V$SQL_SHARED_CURSOR`)를 조회합니다. 이 뷰들은 일반 사용자에게는 보이지 않을 수 있어서, DBA에게 `SELECT_CATALOG_ROLE` 같은 조회 권한을 받거나 DBA 계정으로 실행해야 합니다. 운영 DB에서 `V$SQL`을 넓게 조회하는 것은 shared pool의 자물쇠를 잠깐씩 잡기 때문에, 처음에는 조건을 좁히고 시간이 한가한 때 실행하는 것이 안전합니다.

실습용 테이블은 주문 테이블 하나로 충분합니다. 고객 번호와 주문 상태 열이 있고, 상태 값이 한쪽으로 극단적으로 쏠려 있다고 가정하겠습니다(뒤의 적응형 커서 공유 절에서 씁니다).

```sql
CREATE TABLE orders (
  order_id    NUMBER PRIMARY KEY,
  customer_id NUMBER NOT NULL,
  status      VARCHAR2(10) NOT NULL,
  amount      NUMBER(12,2) NOT NULL
);
CREATE INDEX ix_orders_cust   ON orders(customer_id);
CREATE INDEX ix_orders_status ON orders(status);
```

## 하드 파싱과 소프트 파싱: 무엇을 다시 하는가

앞서 기반 기술에서 본 SQL 처리 단계를 기준으로, 같은 SQL이 처음 들어올 때와 두 번째 들어올 때를 비교합니다. 세션이 `SELECT amount FROM orders WHERE order_id = :id`를 처음 실행하면 Oracle은 문법·권한 검사 후 라이브러리 캐시에서 같은 텍스트의 커서를 찾습니다. 없으므로 옵티마이저가 통계를 읽고 후보 계획을 비교해 최선을 고르고, 그 결과를 커서로 만들어 라이브러리 캐시에 등록합니다. 이것이 하드 파싱입니다.

같은 문장이 다시 오면 텍스트가 같으므로 기존 커서를 찾아 문법·권한 확인 정도만 하고 곧바로 실행으로 넘어갑니다. 이것이 소프트 파싱이고, 최적화 비용을 통째로 아낍니다. 여기서 더 나아가 세션 단위의 커서 캐시(`SESSION_CACHED_CURSORS`)에 자주 쓰는 커서를 붙잡아 두면 라이브러리 캐시 조회 자체도 줄일 수 있으며, 흔히 "소프트 소프트 파싱"이라고 부르는 경로가 됩니다. 가장 싼 경로는 애플리케이션이 커서를 닫지 않고 재사용하며 파싱 호출 자체를 하지 않는 것입니다.

<figure class="article-figure"><img src="{{ '/assets/images/oracle-cursor-sharing-flow.svg' | relative_url }}" alt="SQL이 도착해 검사를 거친 뒤 라이브러리 캐시에서 같은 텍스트를 찾으면 소프트 파싱, 없으면 하드 파싱을 수행하는 흐름과 리터럴 SQL·바인드 변수 SQL의 대비"><figcaption>그림. SQL 파싱 흐름과 커서 공유. 이미지 출처: 직접 제작</figcaption></figure>

| 구분 | 하드 파싱 | 소프트 파싱 |
|---|---|---|
| 라이브러리 캐시에 같은 SQL | 없음 | 있음 |
| 옵티마이저 실행 | 함 (통계 조회, 계획 비교) | 안 함 (기존 계획 재사용) |
| 새 커서 메모리 할당 | 함 | 안 함 |
| 공유 메모리 자물쇠 사용 | 많음 | 적음 |
| 상대 비용 | 큼 | 작음 |
| 주로 생기는 경우 | 처음 실행, 리터럴 SQL, 캐시에서 밀려난 뒤 | 바인드 변수 SQL의 반복 실행 |

하드 파싱이 "나쁘다"는 뜻은 아닙니다. 처음 보는 SQL은 반드시 한 번은 하드 파싱을 합니다. 문제는 사실상 같은 일을 하는 SQL이 값만 달라서 매번 하드 파싱되는 상황, 곧 하드 파싱이 "반복 비용"이 되는 경우입니다.

## 라이브러리 캐시는 SQL 텍스트로 찾는다

기반 기술에서 본 대로 라이브러리 캐시는 SQL 텍스트로 커서를 찾습니다. 그래서 사람이 보기에 같은 문장도 글자가 다르면 별개의 커서가 됩니다. 아래 네 문장은 모두 같은 일을 하지만, Oracle은 서로 다른 SQL로 취급합니다.

```sql
SELECT amount FROM orders WHERE order_id = 101;
SELECT amount FROM orders WHERE order_id = 102;
select amount from orders where order_id = 101;
SELECT  amount  FROM orders WHERE order_id = 101;
```

첫째와 둘째는 리터럴 값이 다르고, 셋째는 대소문자, 넷째는 공백이 다릅니다. 이 글자 단위 판단 때문에 코드가 SQL을 문자열 연결로 만들면 값의 개수만큼 별개 커서가 생깁니다. 따라서 바인드 변수 전환은 값을 이름표로 바꾸는 것에 더해 "SQL 텍스트를 한 가지로 고정"하는 효과를 냅니다. 공백과 대소문자가 코드 곳곳에서 조금씩 다르게 작성되는 것도 같은 문제이므로, SQL 문장을 상수나 매퍼 파일로 한 곳에 모아 두면 좋습니다.

같은 텍스트라도 항상 한 커서를 공유하지는 않습니다. 텍스트가 같아도 참조하는 오브젝트가 다르거나(다른 스키마의 같은 이름 테이블), 옵티마이저 관련 세션 설정이 다르거나, 바인드 변수의 데이터 타입·길이가 다르면 같은 부모 커서 아래 여러 자식 커서(child cursor)가 생길 수 있습니다. 이 구조를 정리하면 부모 커서는 SQL 텍스트를 대표하고, 자식 커서는 실제 실행 계획과 실행 환경 조건을 담습니다. 자식이 너무 많이 쌓이면 부모를 찾은 뒤 자식 목록을 훑는 비용도 늘어납니다.

```sql
SELECT sql_id, child_number, plan_hash_value, executions, parse_calls
FROM   v$sql
WHERE  sql_text LIKE 'SELECT amount FROM orders WHERE order_id =%'
ORDER  BY sql_id, child_number;
```

아래는 형식을 보여 주는 가상 출력입니다. 값은 실제 측정이 아닙니다.

```text
SQL_ID         CHILD_NUMBER PLAN_HASH_VALUE EXECUTIONS PARSE_CALLS
-------------- ------------ --------------- ---------- -----------
4x9kq2m7t8h1a             0      1234567890      50000           1
7b3nd0c5w6p2e             0      1234567890          1           1
9k1ha8s4z3f7r             0      1234567890          1           1
```

첫 줄은 바인드 변수 SQL로 5만 번 실행됐지만 파싱은 1번이고, 아래 두 줄은 리터럴 SQL로 각각 1번씩만 실행된 흔적입니다. `PLAN_HASH_VALUE`가 모두 같다는 것은 계획이 동일하다는 뜻이며, 같은 계획을 값마다 따로 만들었다는 낭비를 보여 줍니다.

## 리터럴 SQL이 shared pool에 남기는 흔적

리터럴 SQL이 많으면 세 가지 문제가 생깁니다. 첫째는 CPU입니다. 하드 파싱마다 옵티마이저가 돌기 때문에 쿼리 실행보다 파싱에 시간을 더 쓰는 상황이 나올 수 있습니다. 둘째는 메모리입니다. 값마다 커서가 하나씩 shared pool을 차지하므로, 고유 값이 수백만 개인 열을 조건으로 쓰면 비슷한 SQL이 수백만 개 쌓이며 정작 자주 쓰는 중요한 커서가 밀려납니다. 극단적인 경우 shared pool에서 연속 메모리를 확보하지 못해 `ORA-04031` 오류(공유 메모리 할당 실패)가 날 수 있습니다.

셋째는 동시성입니다. 새 커서를 등록하려면 앞서 본 래치·뮤텍스가 필요하고, 동시에 많은 세션이 하드 파싱하면 그 자물쇠에서 줄을 섭니다. 이는 대기 이벤트로 드러납니다. 예를 들어 `library cache: mutex X`나 `cursor: pin S wait on X` 같은 이름의 이벤트가 상위 대기에 올라오면 라이브러리 캐시 경합을 의심합니다. 다만 이 이벤트들은 하드 파싱 외에 다른 원인(커서 무효화, 버전 수 과다 등)으로도 나타나므로, 이벤트 이름만으로 원인을 단정하지 말고 아래 진단 쿼리로 확인해야 합니다. 대기 이벤트 읽는 법은 이 블로그의 Oracle ASH 글에서 자세히 다뤘습니다.

보안 측면의 문제도 있습니다. 값을 문자열로 이어 붙여 SQL을 만드는 코드는 SQL 인젝션(SQL injection), 곧 입력값에 SQL 조각을 섞어 의도하지 않은 쿼리를 실행시키는 공격에 취약합니다. 바인드 변수는 값을 SQL 문법과 분리해 전달하므로 성능뿐 아니라 보안에서도 기본 방어선이 됩니다. 이 글의 중심은 성능이지만, 바인드 전환의 이유가 하나 더 있다는 점은 알아 둘 만합니다.

## 바인드 변수로 바꾸기: 언어별 기본 형태

바꾸는 방법은 코드 언어마다 다르지만 원리는 같습니다. SQL 텍스트에는 자리표시자만 두고 값은 별도 인자로 넘깁니다. 자바 JDBC에서는 `Statement` 대신 `PreparedStatement`를 씁니다. 아래 코드에서 `?`가 자리표시자입니다.

```java
String sql = "SELECT amount FROM orders WHERE order_id = ?";
try (PreparedStatement ps = conn.prepareStatement(sql)) {
    ps.setLong(1, orderId);
    try (ResultSet rs = ps.executeQuery()) {
        // 결과 처리
    }
}
```

반대로 아래처럼 문자열을 이어 붙이면 값마다 다른 SQL이 만들어집니다. 이런 형태가 리터럴 SQL의 전형적인 출처입니다.

```java
// 피해야 할 방식: 값마다 다른 SQL 텍스트가 생긴다
String sql = "SELECT amount FROM orders WHERE order_id = " + orderId;
Statement st = conn.createStatement();
ResultSet rs = st.executeQuery(sql);
```

PL/SQL의 정적 SQL은 변수를 쓰면 자동으로 바인드 변수가 됩니다. 문제는 동적 SQL(`EXECUTE IMMEDIATE`)에서 문자열을 이어 붙일 때입니다. `USING` 절을 쓰면 바인드가 됩니다.

```sql
-- 바인드 변수 방식
EXECUTE IMMEDIATE
  'SELECT amount FROM orders WHERE order_id = :id'
  INTO v_amount
  USING p_order_id;
```

SQL*Plus나 SQL Developer에서 연습할 때도 바인드를 체험해 볼 수 있습니다.

```sql
VARIABLE id NUMBER
EXEC :id := 101
SELECT amount FROM orders WHERE order_id = :id;
```

흔히 마주치는 어려운 사례는 `IN` 목록입니다. `WHERE id IN (1,2,3)`처럼 값 개수가 매번 달라지면 개수별로 다른 SQL이 생기고, 그만큼 커서가 늘어납니다. 모든 호출이 최대 개수(예: 열 개)에 맞춘 자리표시자를 쓰고 남는 칸은 `NULL`이나 중복 값으로 채우는 방식, 또는 컬렉션 타입을 하나의 바인드로 넘기는 방식으로 SQL 텍스트 가짓수를 줄입니다. 이때 `NOT IN`에 NULL이 섞이면 결과가 사라지는 함정이 있으므로, 남는 칸에는 `IN`에서는 안전한 중복 값을 채우는 편이 낫습니다.

또 하나 알아 둘 점은 모든 값을 바인드로 바꾸면 안 된다는 것입니다. 열 값이 극단적으로 쏠려 있고(예: 상태 열의 99%가 한 값), 값에 따라 최선의 계획이 다른 경우에는 값을 리터럴로 남겨 값별로 다른 계획을 쓰게 하는 편이 나을 수 있습니다. 이는 다음 절의 주제입니다.

## 바인드 변수의 대가: 바인드 피킹과 적응형 커서 공유

계획 재사용에는 부작용이 있습니다. 기반 기술에서 보았듯 계획은 값의 분포에 따라 달라지는데, 바인드 변수 SQL은 한 번 만든 계획을 이후 모든 값에 씁니다. 주문 테이블에서 `status`가 `'DONE'`인 행이 99%이고 `'HOLD'`가 0.1%라고 해 봅시다. `WHERE status = 'HOLD'`는 인덱스로 극소수만 읽는 것이 좋고, `WHERE status = 'DONE'`은 어차피 대부분을 읽으니 테이블 전체 스캔이 낫습니다. 같은 계획이 둘 다에 최선일 수는 없습니다.

Oracle은 이 문제에 두 가지 장치를 둡니다. 첫째는 바인드 피킹(bind peeking)으로, 하드 파싱 시점에 바인드 변수의 실제 값을 "엿보고" 그 값 기준으로 계획을 만듭니다. 그래서 처음 들어온 값이 무엇이냐에 따라 계획이 정해집니다. 최초에 드문 값 `'HOLD'`로 파싱되어 인덱스 계획이 만들어지면, 이후 `'DONE'`으로 실행해도 같은 인덱스 계획을 써서 느려질 수 있습니다. 이것이 "어제까진 빨랐는데 재기동 후 느려졌다"는 식의 불안정한 성능의 흔한 원인입니다.

둘째는 적응형 커서 공유(adaptive cursor sharing, 11g 도입)입니다. 바인드 값에 따라 실행 성능이 크게 달라지는 SQL을 감지해서 "바인드 민감(bind-sensitive)"으로 표시하고, 실행 중 얻은 통계로 값 범위별로 다른 자식 커서를 만들어 "바인드 인식(bind-aware)" 상태로 전환합니다. 다만 이 기능은 바인드 민감 SQL이 몇 번 실행되며 성능 차이를 관찰한 뒤에 작동하므로, 처음 몇 번의 실행은 부적합한 계획을 탈 수 있습니다. 대상이 되려면 해당 열에 히스토그램(값 분포 통계)이 있는 등 조건이 필요하고, 모든 SQL에서 마법처럼 해결되는 것은 아닙니다.

상태는 `V$SQL`의 컬럼으로 확인합니다.

```sql
SELECT sql_id, child_number, executions,
       is_bind_sensitive, is_bind_aware, is_shareable, plan_hash_value
FROM   v$sql
WHERE  sql_text LIKE 'SELECT COUNT(*) FROM orders WHERE status = :s%';
```

가상 출력 형식입니다. 실제 값이 아닙니다.

```text
SQL_ID         CHILD IS_BIND_SENSITIVE IS_BIND_AWARE IS_SHAREABLE PLAN_HASH_VALUE
-------------- ----- ----------------- ------------- ------------ ---------------
2c8f1v0r5k3ya      0 Y                 N             N                 1111111111
2c8f1v0r5k3ya      1 Y                 Y             Y                 2222222222
2c8f1v0r5k3ya      2 Y                 Y             Y                 3333333333
```

이 예시는 처음 자식(0번)이 더 이상 공유되지 않게 되고(`IS_SHAREABLE = N`), 값 범위별로 다른 계획을 가진 두 자식(1, 2번)이 바인드 인식으로 생겼다는 읽는 법을 보여 줍니다. 자식 커서가 늘어나는 것이 이 기능의 의도된 결과이므로 무조건 "자식 수가 많다 = 나쁘다"로 판단하면 안 됩니다. 문제는 이유 없이 자식이 수백 개로 늘어날 때이며, 그 원인은 `V$SQL_SHARED_CURSOR`가 알려 줍니다.

| 구분 | 리터럴 SQL | 바인드 변수 SQL | 바인드 + 적응형 커서 공유 |
|---|---|---|---|
| 커서 수 | 값마다 1개 | 보통 1개 | 값 범위별 소수 |
| 하드 파싱 | 값마다 발생 | 첫 실행 한 번 | 첫 실행 + 계획 분기 시 |
| 값 분포 반영 | 값별 최적 계획 | 첫 값의 계획 고정 | 관찰 후 값 범위별 계획 |
| 메모리 사용 | 큼 | 작음 | 작음~보통 |
| 계획 안정성 | 값마다 달라질 수 있음 | 첫 값 의존 | 비교적 안정, 초기엔 변동 |

## 같은 SQL의 자식 커서가 늘어나는 이유 찾기

텍스트가 같은데 자식 커서가 많이 생기면 `V$SQL_SHARED_CURSOR`가 어떤 이유로 공유되지 못했는지를 컬럼별로 알려 줍니다. 값이 `Y`인 컬럼이 그 자식이 따로 만들어진 이유입니다. 모든 컬럼을 일일이 볼 수는 없으니 먼저 어떤 SQL이 자식 수가 많은지부터 찾습니다.

```sql
SELECT sql_id, version_count, executions, SUBSTR(sql_text,1,60) AS sql_text
FROM   v$sqlarea
WHERE  version_count > 20
ORDER  BY version_count DESC
FETCH FIRST 10 ROWS ONLY;
```

`version_count`는 한 부모 아래 자식 커서(버전) 수입니다. 목록에서 의심스러운 `sql_id` 하나를 잡아 이유 컬럼을 봅니다. 컬럼 이름은 많지만 자주 보이는 것은 바인드 데이터 타입이나 길이 차이를 뜻하는 `BIND_MISMATCH`, 옵티마이저 환경 차이를 뜻하는 `OPTIMIZER_MODE_MISMATCH`, 사용자·번역 차이 등입니다. 정확한 전체 목록과 의미는 `V$SQL_SHARED_CURSOR` 문서에서 확인하세요.

```sql
SELECT child_number, bind_mismatch, optimizer_mode_mismatch,
       roll_invalid_mismatch, auth_check_mismatch
FROM   v$sql_shared_cursor
WHERE  sql_id = '4x9kq2m7t8h1a'
ORDER  BY child_number;
```

예를 들어 `BIND_MISMATCH`가 `Y`인 자식이 많다면, 같은 SQL이 어떤 호출에서는 문자열 바인드 길이 20으로, 다른 호출에서는 200으로 들어온다는 뜻일 수 있습니다. 오라클은 바인드 변수 문자열 길이를 일정 구간(예: 32, 128, 2000, 4000바이트)으로 묶어 비교하는 것으로 알려져 있는데, 정확한 구간은 버전에 따라 다를 수 있으니 문서를 확인하세요. 해결은 애플리케이션이 바인드 타입과 길이를 일관되게 지정하도록 맞추는 것입니다.

## CURSOR_SHARING=FORCE: 코드를 못 고칠 때

레거시 애플리케이션이나 패키지 소프트웨어는 SQL을 문자열 연결로 만들어서 코드를 바꾸기 어렵습니다. 이럴 때 쓸 수 있는 임시 수단이 초기화 파라미터 `CURSOR_SHARING`입니다. 기본값 `EXACT`는 텍스트가 정확히 같아야 커서를 공유하고, `FORCE`로 설정하면 Oracle이 SQL 안의 리터럴을 시스템이 만든 바인드 변수로 자동 치환해서 같은 모양의 SQL이 커서를 공유하게 합니다. 세션 단위로 바꿀 수도 있습니다.

```sql
-- 세션 단위로 시험
ALTER SESSION SET cursor_sharing = FORCE;

-- 확인
SELECT name, value FROM v$parameter WHERE name = 'cursor_sharing';
```

치환된 SQL은 `V$SQL`에서 `:SYS_B_0` 같은 이름의 바인드로 보입니다. 이 방식에는 분명한 대가가 있습니다. 첫째, 앞서 본 바인드 피킹 문제를 그대로 겪습니다. 값 분포에 의존하던 계획이 첫 값 하나로 고정됩니다. 둘째, 리터럴 자체가 의미를 갖는 SQL(예: `WHERE col = 'A'`을 보고 정확한 통계를 쓰던 경우)에서 계획이 나빠질 수 있습니다. 셋째, 근본 원인인 코드의 문자열 연결은 그대로여서 SQL 인젝션 위험도 해소되지 않습니다. 넷째, 같은 텍스트 안의 리터럴 개수나 위치가 다양하면 치환 후에도 문장 모양이 달라 효과가 제한됩니다.

그래서 `FORCE`는 "코드를 고칠 때까지의 완충 장치"로 보고, 도입 전에 테스트 환경에서 주요 SQL의 계획 변화를 확인하는 것이 안전합니다. 과거에 있던 `SIMILAR` 옵션은 오래전부터 사용 중단 예정(deprecated)으로 안내되고 있으므로 새로 쓰지 않는 것이 좋으며, 현재 버전에서의 정확한 지원 여부는 파라미터 문서를 확인하세요. 값 분포에 민감한 일부 SQL만 문제라면 전체 설정을 바꾸는 대신 해당 SQL에 한정된 수단(SQL 플랜 관리 등)을 쓰는 편이 영향 범위가 작습니다. SQL 플랜 베이스라인은 이 블로그의 Oracle SQL Plan Management 글에서 다뤘습니다.

## 진단 쿼리 모음

여기서는 환경에서 바로 돌려 볼 수 있는 쿼리를 한곳에 모았습니다. 앞서 말한 대로 출력은 형식 예시일 뿐이고, 읽는 법에 집중하세요.

**1) 인스턴스 전체의 파싱 비율.** `V$SYSSTAT`의 누적 통계로 전체 파싱 중 하드 파싱 비율과 실행당 파싱 횟수를 봅니다. 누적값은 인스턴스 시작 이후 합계이므로, 두 시점의 차이를 구하면 구간 값이 됩니다.

```sql
SELECT
  MAX(CASE WHEN name = 'parse count (total)' THEN value END) AS parse_total,
  MAX(CASE WHEN name = 'parse count (hard)'  THEN value END) AS parse_hard,
  MAX(CASE WHEN name = 'execute count'       THEN value END) AS exec_count
FROM v$sysstat
WHERE name IN ('parse count (total)','parse count (hard)','execute count');
```

```text
PARSE_TOTAL  PARSE_HARD  EXEC_COUNT
----------- -----------  ----------
   12000000      900000    40000000
```

이 가상 값에서 하드 파싱 비율은 900,000 / 12,000,000 = 7.5%, 실행 1회당 파싱은 0.3회입니다. 어느 정도부터 "높다"고 보는지에 보편적인 기준값은 없으므로, 같은 시스템의 평소 값과 비교하고 부하 시간대에 비율이 튀는지를 보는 것이 의미 있습니다. 하드 파싱의 절대 건수가 CPU와 대기 이벤트에 영향을 주는지는 AWR이나 ASH 리포트로 교차 확인하세요.

**2) 리터럴 SQL 군집 찾기.** 값만 다른 같은 모양의 SQL은 `FORCE_MATCHING_SIGNATURE`가 같습니다. 이 값으로 묶으면 리터럴 SQL 무리를 찾을 수 있습니다.

```sql
SELECT force_matching_signature,
       COUNT(*)            AS cursor_cnt,
       MIN(sql_id)         AS sample_sql_id,
       MIN(SUBSTR(sql_text,1,70)) AS sample_text
FROM   v$sql
WHERE  force_matching_signature <> 0
GROUP  BY force_matching_signature
HAVING COUNT(*) > 50
ORDER  BY cursor_cnt DESC
FETCH FIRST 10 ROWS ONLY;
```

```text
FORCE_MATCHING_SIGNATURE CURSOR_CNT SAMPLE_SQL_ID  SAMPLE_TEXT
------------------------ ---------- -------------- ----------------------------------------
     1234567890123456789      48210 7b3nd0c5w6p2e  SELECT amount FROM orders WHERE order_id
```

`cursor_cnt`가 큰 항목이 바인드 전환 우선순위가 높은 후보입니다. 샘플 SQL을 따라 코드 위치를 찾아 `PreparedStatement` 등으로 바꿉니다. 이 쿼리는 `V$SQL` 전체를 집계하므로 부하가 있는 시간대에는 피하세요.

**3) 파싱을 많이 하는 SQL.** 실행 횟수에 비해 파싱 호출이 많다면, 애플리케이션이 커서를 재사용하지 않고 매번 파싱 요청을 한다는 뜻입니다. 하드가 아니라 소프트 파싱이어도 반복되면 자물쇠 비용이 쌓입니다.

```sql
SELECT sql_id, parse_calls, executions,
       ROUND(parse_calls / NULLIF(executions,0), 2) AS parse_per_exec,
       SUBSTR(sql_text,1,60) AS sql_text
FROM   v$sqlarea
WHERE  executions > 1000
ORDER  BY parse_calls DESC
FETCH FIRST 10 ROWS ONLY;
```

`parse_per_exec`가 1에 가까우면 실행할 때마다 파싱한다는 뜻입니다. 이때는 애플리케이션 프레임워크의 문장 캐시(statement cache) 설정이나 커넥션 풀 설정을 점검합니다. JDBC에서는 구현체와 버전에 따라 암묵적 문장 캐시 기능이 있으므로, 사용하는 드라이버 문서를 확인하세요. 또 데이터베이스 쪽의 `SESSION_CACHED_CURSORS` 파라미터는 반복 파싱의 비용을 줄이는 보조 수단입니다.

**4) 현재 파싱 시간 비중.** 서버가 전체 시간 중 파싱에 얼마를 쓰는지는 시간 모델 통계 `V$SYS_TIME_MODEL`로 봅니다.

```sql
SELECT stat_name, ROUND(value/1000000, 1) AS seconds
FROM   v$sys_time_model
WHERE  stat_name IN ('DB time','DB CPU','parse time elapsed','hard parse elapsed time');
```

```text
STAT_NAME                    SECONDS
------------------------ -----------
DB time                       100000
DB CPU                         70000
parse time elapsed              9000
hard parse elapsed time         7000
```

가상 값에서 하드 파싱 경과 시간은 DB time의 7%입니다. 이런 비중은 개선의 기대 효과를 가늠하는 기준이 됩니다. 비중이 한 자릿수 초반이면 바인드 전환의 이득이 제한적일 수 있고, 수십 퍼센트라면 우선순위가 높습니다. 어떤 값이 문제인지의 판단 기준은 시스템마다 다르며, 이 글의 숫자는 어디까지나 읽는 법을 위한 예시입니다.

## 업무 예시: 월말 정산 조회가 느려진 상황의 점검 순서

가상의 상황입니다. 월말 정산 시간대에 조회 화면이 느려지고, DB 서버의 CPU 사용률은 높은데 디스크 대기는 적다고 합니다. 이 현상이 하드 파싱 과다 때문인지 확인하는 순서를 정리합니다. 실제로 이런 장애를 겪었다는 이야기가 아니라, 위의 진단 쿼리를 어떻게 이어 쓰는지를 보이는 연습용 시나리오입니다.

먼저 시간 모델(4번)로 하드 파싱 경과 시간이 DB time에서 큰 비중인지 확인합니다. 비중이 크면 파싱 비율(1번)로 구간의 하드 파싱 증가를 보고, 리터럴 군집(2번)으로 어떤 SQL 모양이 원인인지 찾습니다. 군집 상위의 샘플 SQL을 `sql_id`로 코드에서 추적해 개발팀과 바인드 전환 대상으로 합의합니다. 동시에 임시 완충이 필요하면 세션 단위 `CURSOR_SHARING=FORCE` 시험을 해당 애플리케이션 계정에서만 검토합니다.

전환 후에는 같은 쿼리로 효과를 확인합니다. 리터럴 군집의 `cursor_cnt`가 줄었는지, 하드 파싱 비율과 `hard parse elapsed time`의 비중이 내려갔는지 봅니다. 또 값 분포가 쏠린 SQL이 느려지지 않았는지 `IS_BIND_SENSITIVE`와 계획 해시 변화를 함께 점검합니다. 성능 비교는 전환 전후의 같은 구간(요일·시간대)끼리 해야 공정합니다.

이 과정에서 지켜야 할 원칙 두 가지가 있습니다. 하나는 운영 DB에서 `V$SQL` 전체 집계를 반복 실행하지 않는 것입니다. 결과를 임시 테이블이나 파일로 떠 두고 분석하는 편이 안전합니다. 다른 하나는 shared pool을 비우는 명령(`ALTER SYSTEM FLUSH SHARED_POOL`)을 문제 해결 수단으로 쓰지 않는 것입니다. 모든 커서가 사라져 한꺼번에 하드 파싱이 몰리므로 상황을 악화시킬 수 있습니다.

## 한계와 적용 기준 Q&A

### Q. 모든 SQL을 바인드 변수로 바꾸면 되나요?

아닙니다. 값 분포가 극단적으로 쏠린 열(상태 코드 등)은 값마다 최선의 계획이 달라, 바인드로 계획을 공유하면 일부 값에서 느려질 수 있습니다. 보통 OLTP의 키 조회처럼 값이 달라도 계획이 같은 SQL은 바인드로, 값에 따라 계획이 갈리는 소수의 SQL은 히스토그램과 적응형 커서 공유를 점검하거나 의도적으로 리터럴을 남기는 식으로 구분합니다. 반대로 분석·배치 쿼리는 실행 횟수가 적고 한 번의 실행이 길어서, 파싱 비용보다 값에 맞는 계획이 더 중요한 경우가 많습니다.

### Q. 하드 파싱 비율이 몇 퍼센트 이하여야 정상인가요?

보편적인 기준값은 없습니다. 비율은 시스템의 업무 성격(OLTP인지 분석인지), 파싱을 하는 SQL 종류, 같은 시각 실행량에 따라 달라집니다. 같은 시스템의 평소 값, 부하 시간대의 급등, 그리고 하드 파싱 경과 시간이 DB time에서 차지하는 비중을 함께 보고 판단하세요. 비율은 낮아도 절대량이 크면 영향이 있을 수 있고, 비율이 높아도 총량이 작으면 무시해도 됩니다.

### Q. 바인드 변수를 썼는데도 하드 파싱이 줄지 않는 이유는 무엇인가요?

몇 가지 후보가 있습니다. 바인드 타입이나 길이가 호출마다 달라 자식 커서가 늘어나거나, 통계 갱신으로 계획이 무효화(invalidation)되어 다시 파싱되거나, shared pool이 작아서 커서가 밀려난 뒤 다시 하드 파싱되거나, 애플리케이션이 `IN` 목록 개수를 바꿔 SQL 텍스트가 달라지는 경우입니다. 위의 `V$SQL_SHARED_CURSOR`와 `V$SQLAREA.VERSION_COUNT` 쿼리로 원인을 좁히세요. 통계를 수집하면 관련 커서가 일정 시간에 걸쳐 무효화되는 것이 기본 동작이라는 점도 알아 두면 좋습니다.

### Q. shared pool 크기를 키우면 해결되나요?

임시로 증상을 줄일 수는 있지만 원인 해결은 아닙니다. 리터럴 SQL이 계속 늘어나면 메모리를 키워도 결국 같은 일이 반복되고, 커서가 많아질수록 캐시 조회와 관리 비용이 커집니다. 근본 대책은 SQL 텍스트 가짓수를 줄이는 것이고, 메모리 조정은 그 위에서 여유를 확보하는 용도로 봅니다. 자동 메모리 관리를 쓰는 환경에서는 SGA 구성 요소 크기를 직접 정하는 방식이 다를 수 있으니 DBA와 상의하세요.

### Q. 다른 데이터베이스(PostgreSQL, MySQL, Tibero)도 같은 문제가 있나요?

일부는 비슷하고 일부는 다릅니다. PostgreSQL의 일반 쿼리는 세션마다 계획을 따로 만들어 서버 전체 공유 계획 캐시가 없어서, 준비된 문장(prepared statement)을 쓰는 연결에서만 계획 재사용 이득이 있고 계획 캐시도 세션 안에 한정됩니다. MySQL은 쿼리 캐시가 8.0에서 제거되어 파싱·최적화는 매번 하되 구조가 단순한 편입니다. 이 글의 라이브러리 캐시와 커서 공유 논의는 Oracle 기준이며, Tibero는 Oracle과 구조가 유사한 부분이 있으나 제품·버전별 파라미터 이름과 동작은 공식 문서로 확인해야 합니다.

### Q. 바인드 변수를 쓰면 실행 계획 확인이 어려워지나요?

조금 번거로울 수 있습니다. 바인드 값에 따라 계획이 달라지므로, 재현할 때는 실제 값을 알아야 합니다. 어떤 값으로 계획이 만들어졌는지는 `V$SQL_BIND_CAPTURE` 같은 뷰나 실행 계획의 "Peeked Binds" 정보로 확인할 수 있습니다. 실제 사용된 계획은 `DBMS_XPLAN.DISPLAY_CURSOR`로 확인하는 것이 `EXPLAIN PLAN`보다 정확합니다. 후자는 바인드 값을 모르는 상태의 예상 계획이기 때문입니다.

## 마무리

Oracle은 SQL이 같은지를 의미가 아니라 텍스트로 판단하고, 같은 텍스트를 찾으면 비싼 최적화를 건너뛰는 소프트 파싱을 합니다. 값을 문자열로 이어 붙이는 코드는 값마다 새 SQL을 만들어 하드 파싱·메모리·자물쇠 경합 비용을 반복 지불하게 하고, 바인드 변수는 이 비용을 한 번으로 줄여 줍니다. 대신 한 계획을 모든 값에 쓰는 구조 때문에 데이터가 쏠린 열에서는 바인드 피킹과 적응형 커서 공유라는 별도의 고려가 필요합니다.

실무에서는 순서를 정해 접근하세요. 시간 모델과 `V$SYSSTAT`으로 하드 파싱이 실제로 문제인지 확인하고, `FORCE_MATCHING_SIGNATURE`로 리터럴 군집을 찾아 코드에서 바인드로 바꾸며, 값 쏠림이 있는 SQL은 `IS_BIND_SENSITIVE` 등으로 계획 안정성을 점검합니다. 코드 수정이 어려울 때만 `CURSOR_SHARING=FORCE`를 임시 완충으로 시험하되 계획 변화를 먼저 확인하세요. 이 글의 출력은 형식 예시이므로, 반드시 여러분의 환경에서 직접 실행해 실제 값으로 판단하기 바랍니다.

<h3 class="references-heading">참고 자료</h3>

- [Oracle Database 19c SQL Tuning Guide: SQL Processing](https://docs.oracle.com/en/database/oracle/oracle-database/19/tgsql/sql-processing.html)
- [Oracle Database 19c SQL Tuning Guide: Improving Real-World Performance Through Cursor Sharing](https://docs.oracle.com/en/database/oracle/oracle-database/19/tgsql/improving-rwp-cursor-sharing.html)
- [Oracle Database 19c SQL Tuning Guide: Query Optimizer Concepts](https://docs.oracle.com/en/database/oracle/oracle-database/19/tgsql/query-optimizer-concepts.html)
- [Oracle Database 19c Reference: CURSOR_SHARING](https://docs.oracle.com/en/database/oracle/oracle-database/19/refrn/CURSOR_SHARING.html)
- [Oracle Database 19c Reference: V$SQL](https://docs.oracle.com/en/database/oracle/oracle-database/19/refrn/V-SQL.html)
- [Oracle Database 19c Reference: V$SQLAREA](https://docs.oracle.com/en/database/oracle/oracle-database/19/refrn/V-SQLAREA.html)
- [Oracle Database 19c Reference: V$SQL_SHARED_CURSOR](https://docs.oracle.com/en/database/oracle/oracle-database/19/refrn/V-SQL_SHARED_CURSOR.html)
- [Oracle Database 19c Reference: V$SYS_TIME_MODEL](https://docs.oracle.com/en/database/oracle/oracle-database/19/refrn/V-SYS_TIME_MODEL.html)
