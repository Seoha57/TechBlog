---
layout: post
title: "API 객체 수준 권한 테스트(BOLA/IDOR): 남의 주문 번호를 넣어도 막히는지 자동으로 확인하는 법"
categories: [QA]
tags: [qa, bola, idor, authorization-testing, api-security, owasp-api-top10, pytest, multi-tenant, access-control]
description: "OWASP API 보안 위험 1위인 BOLA(Broken Object Level Authorization, IDOR)가 왜 생기는지, 두 사용자 A·B 시나리오로 권한 테스트 매트릭스를 설계하고 pytest로 자동화해 CI에서 회귀를 막는 방법을 처음 접하는 QA를 위해 정리합니다."
---

## 먼저 답하기

### Q. BOLA는 무엇이고, 왜 QA가 직접 테스트해야 하나요?

A. **BOLA(Broken Object Level Authorization, 객체 수준 권한 검증 실패)**는 "로그인은 되어 있지만, 내 것이 아닌 데이터를 식별자만 바꿔서 읽거나 고칠 수 있는" 결함입니다. 예를 들어 내 주문이 `GET /orders/1001`이라고 할 때, 주소창의 숫자를 `1002`로 바꿨더니 다른 사람의 주문이 그대로 보이는 경우입니다. 같은 현상을 전통적으로는 **IDOR(Insecure Direct Object Reference, 안전하지 않은 직접 객체 참조)**라고 불렀고, OWASP(Open Worldwide Application Security Project, 웹 보안 비영리 커뮤니티)는 2023년 API 보안 위험 목록에서 이를 1위(API1)로 올려 두었습니다.

QA가 직접 다루어야 하는 이유는 이 결함이 **기능은 정상적으로 동작하기 때문에** 일반 기능 테스트로는 거의 잡히지 않기 때문입니다. 정상 사용자가 자기 주문을 조회하면 200 응답이 오고 화면도 멀쩡합니다. "다른 사용자가 같은 요청을 보냈을 때 막히는가"라는 **부정(negative) 질문**을 의도적으로 던져야만 드러납니다.

### Q. 보안 스캐너(DAST)나 퍼징으로 충분하지 않나요?

A. 충분하지 않은 경우가 많습니다. 자동 스캐너는 "이 숫자가 누구의 소유인지"를 모릅니다. 사용자 A로 만든 데이터가 있고, 사용자 B의 토큰으로 그 데이터에 접근했을 때 막혀야 한다는 **업무 규칙**은 우리 서비스의 도메인 지식이기 때문입니다. 이 글은 그 규칙을 "두 사용자와 몇 개의 객체"라는 작은 표로 만들고, 표의 각 칸을 자동 테스트로 바꾸는 방법을 다룹니다.

### Q. 이 글의 코드는 그대로 운영에 써도 되나요?

A. 아닙니다. 코드는 개념을 보여 주는 **예시**이며, 필자가 특정 운영 시스템에서 실행해 얻은 결과가 아닙니다. 응답 상태 코드·JSON 필드·경로는 가상의 주문 API를 가정했습니다. 독자의 서비스에 맞게 경로와 인증 방식을 바꾸고, **반드시 본인이 권한을 가진 테스트 환경에서만** 실행하십시오. 남의 서비스에 식별자를 바꿔 보내는 행위는 허가 없이 하면 안 됩니다.

## 먼저 알아둘 기반 기술

이 절은 본문의 「BOLA란 무엇이고 왜 반복되는가」「취약한 코드와 안전한 코드 비교」「권한 테스트 매트릭스 설계」「pytest로 두 사용자 테스트 만들기」「목록·검색·일괄 처리·간접 참조에서 놓치기 쉬운 곳」「응답 본문 점검: 거절은 했는데 데이터는 새는 경우」「CI 통합과 결과 해석」을 읽기 위한 사전 개념을 밑바닥부터 쌓습니다. 먼저 "로그인"과 "권한"이 서로 다른 일이라는 점에서 출발해, 식별자, 소유 관계, 응답 코드, 테스트 주체(두 사용자)의 순서로 올라갑니다.

### 인증(Authentication)과 인가(Authorization)는 다른 질문이다

**인증(Authentication, 당신이 누구인지 확인)**은 아이디·비밀번호, 토큰 등으로 "이 요청을 보낸 사람이 김철수가 맞다"를 확인하는 단계입니다. **인가(Authorization, 이 사람이 이 일을 해도 되는지 판단)**는 그다음 단계로 "김철수가 1002번 주문을 조회해도 되는가"를 결정합니다. 건물에 비유하면 인증은 출입증을 찍고 로비에 들어오는 일이고, 인가는 로비에서 각 사무실 문을 여는 권한을 확인하는 일입니다. 출입증이 유효하다고 모든 사무실 문이 열려서는 안 됩니다.

BOLA는 정확히 "인증은 통과했지만 인가가 빠진" 상태입니다. 그래서 로그인 테스트, 토큰 만료 테스트를 아무리 많이 해도 BOLA는 잡히지 않습니다. 이 개념은 아래 「BOLA란 무엇이고 왜 반복되는가」 절에서 결함의 정의로, 「권한 테스트 매트릭스 설계」 절에서 "인증된 사용자 × 객체 소유자" 조합표의 축으로 쓰입니다.

### 객체 식별자와 REST URL: 주소에 번호가 들어 있다

REST(Representational State Transfer) 스타일 API는 자원을 URL로 가리킵니다. `/orders/1001`은 "주문 자원 중 1001번"이고, 이때 `1001`이 **객체 식별자(object identifier)**입니다. 식별자는 경로(path), 쿼리 문자열(`?orderId=1001`), 요청 본문(JSON body), 헤더 등 여러 곳에 실려 올 수 있습니다. 공격자나 호기심 많은 사용자는 이 값을 자유롭게 바꿔서 보낼 수 있습니다. 클라이언트 화면에서 버튼을 숨겨도 서버가 막지 않으면 직접 HTTP 요청으로 호출하면 그만입니다.

순차 번호(1001, 1002, ...)는 추측하기 쉬워서 위험해 보이지만, UUID(Universally Unique Identifier, 128비트 고유 식별자)를 쓴다고 BOLA가 사라지지는 않습니다. UUID는 추측을 어렵게 할 뿐이고, 로그·메일·공유 링크·화면 캡처에서 새어 나가면 똑같이 접근됩니다. 이 개념은 아래 「목록·검색·일괄 처리·간접 참조에서 놓치기 쉬운 곳」 절에서 "식별자가 어디에 실려 오는가" 점검 목록으로 쓰입니다.

### 소유 관계와 테넌트: 데이터는 누구의 것인가

권한을 판단하려면 "이 객체의 주인이 누구인가"가 데이터로 존재해야 합니다. 주문 테이블에 `owner_id`(또는 `user_id`) 컬럼이 있고, 여러 회사가 함께 쓰는 서비스라면 `tenant_id`(테넌트, 서비스를 같이 쓰되 데이터는 분리해야 하는 고객 단위)도 있습니다. 서버는 조회할 때 "번호가 1002인 주문"이 아니라 "번호가 1002이고 **소유자가 지금 로그인한 사용자인** 주문"을 찾아야 합니다. SQL로 쓰면 아래 두 쿼리의 차이입니다.

```sql
-- 취약: 번호만 보고 찾는다 (누구의 주문이든 반환)
SELECT * FROM orders WHERE id = :order_id;

-- 안전: 소유자 조건을 함께 건다 (남의 주문이면 0건)
SELECT * FROM orders WHERE id = :order_id AND owner_id = :current_user_id;
```

이 두 줄의 차이가 이 글 전체의 핵심입니다. 이 개념은 아래 「취약한 코드와 안전한 코드 비교」 절에서 코드 수준 원인으로, 「권한 테스트 매트릭스 설계」 절에서 "누가 주인인 객체인가"를 표에 적는 근거로 쓰입니다. 역할(role, 예: 일반 사용자·관리자·상담원)도 소유 관계와 함께 권한을 결정하므로, 역할이 다른 사용자도 매트릭스에 넣어야 합니다.

### HTTP 상태 코드 401·403·404: 거절에도 종류가 있다

HTTP(HyperText Transfer Protocol) 응답의 **401 Unauthorized**는 "인증 정보가 없거나 틀렸다", **403 Forbidden**은 "누구인지는 알지만 권한이 없다", **404 Not Found**는 "그런 자원이 없다"는 뜻입니다. 팀마다 남의 객체에 접근했을 때 403을 줄지 404를 줄지 정책이 다릅니다. 403은 "그 번호의 주문이 존재한다"는 사실을 알려 주는 정보 누출이 될 수 있어서 404로 통일하는 팀이 있고, 반대로 디버깅 편의를 위해 403을 주는 팀도 있습니다.

중요한 것은 정책 자체보다 **테스트가 정책을 명시하는 것**입니다. 테스트가 "403 또는 404이면 통과"처럼 허용 집합을 두면 정책이 바뀌어도 깨지지 않지만, 반대로 200이 오면 반드시 실패해야 합니다. 이 개념은 아래 「pytest로 두 사용자 테스트 만들기」 절에서 단언(assertion)을 작성하는 방식으로, 「CI 통합과 결과 해석」 절에서 실패 원인을 분류하는 기준으로 쓰입니다.

### 테스트 주체: 두 사용자(A, B)와 격리된 테스트 데이터

권한 테스트는 최소한 **두 명의 사용자**가 있어야 성립합니다. 사용자 A가 만든 객체를 사용자 B의 토큰으로 접근해 보는 것입니다. 이를 위해 테스트 환경에는 서로 독립된 계정 두 개(그리고 가능하면 관리자 계정과 다른 테넌트의 계정)와, 각 계정이 소유한 객체가 미리 준비되어 있어야 합니다. 앞선 글의 테스트 데이터 관리(fixture, 테스트가 실행되기 전에 만들어 두는 고정 데이터) 개념과 같은 맥락이며, 실제 고객 데이터를 쓰지 않고 가상 데이터를 쓰는 것이 원칙입니다.

이 개념은 아래 「pytest로 두 사용자 테스트 만들기」 절에서 fixture 코드로 구현되고, 「업무 예시: 주문·배송 API 점검 흐름」 절에서 실제 시나리오의 출발점이 됩니다.

### 연결 지도: 기반 개념이 본문 어디로 이어지는가

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
|---|---|---|
| 인증과 인가의 구분 | 「BOLA란 무엇이고 왜 반복되는가」 | BOLA를 "인증은 통과, 인가는 누락"으로 정의 |
| 인증과 인가의 구분 | 「권한 테스트 매트릭스 설계」 | 사용자 × 객체 소유자 조합표의 축 |
| 객체 식별자와 REST URL | 「목록·검색·일괄 처리·간접 참조에서 놓치기 쉬운 곳」 | 식별자가 실려 오는 위치 점검 목록 |
| 소유 관계와 테넌트 | 「취약한 코드와 안전한 코드 비교」 | 소유자 조건 유무라는 코드 수준 원인 |
| 소유 관계와 테넌트 | 「권한 테스트 매트릭스 설계」 | 객체별 주인·역할을 표에 기록하는 근거 |
| HTTP 상태 코드 401·403·404 | 「pytest로 두 사용자 테스트 만들기」 | 기대 응답을 허용 집합으로 단언 |
| HTTP 상태 코드 401·403·404 | 「CI 통합과 결과 해석」 | 실패 유형 분류 기준 |
| 소유 관계와 테넌트 | 「응답 본문 점검: 거절은 했는데 데이터는 새는 경우」 | 객체뿐 아니라 필드 단위 소유 관계 점검 |
| HTTP 상태 코드 401·403·404 | 「응답 본문 점검: 거절은 했는데 데이터는 새는 경우」 | 상태 코드가 정상이어도 본문 노출을 별도 확인 |
| 두 사용자와 테스트 데이터 | 「pytest로 두 사용자 테스트 만들기」 | fixture로 계정·객체 준비 |
| 두 사용자와 테스트 데이터 | 「업무 예시: 주문·배송 API 점검 흐름」 | 시나리오의 출발점 |

## BOLA란 무엇이고 왜 반복되는가

앞서 기반 기술에서 본 인증과 인가의 차이를 다시 떠올리면, BOLA는 구현이 어려워서가 아니라 **빠뜨리기 쉬워서** 반복되는 결함입니다. 새 엔드포인트(endpoint, API의 URL 하나)를 만들 때 개발자는 "로그인한 사용자만 호출 가능"이라는 공통 미들웨어(middleware, 요청이 핸들러에 도달하기 전에 거치는 공통 처리 단계)를 붙이는 것까지는 습관처럼 합니다. 그러나 "이 객체가 이 사용자의 것인가"는 **객체마다** 도메인 지식으로 판단해야 하므로 공통 코드로 자동 처리되지 않습니다. 엔드포인트가 100개면 100번 기억해야 하는 구조입니다.

OWASP API Security Top 10 2023은 BOLA를 1위로 두면서, API가 객체 식별자를 노출하는 특성상 공격 면이 넓다고 설명합니다. 일반 웹 페이지는 서버가 HTML을 만들어 주며 링크를 제어하지만, API는 클라이언트가 식별자를 직접 조립해 보내기 때문에 모든 엔드포인트에서 객체 권한 검사를 해야 합니다. 이 글에서 다루는 범위는 이 **객체 수준**이며, 기능 수준 권한(BFLA, Broken Function Level Authorization: 일반 사용자가 관리자 전용 기능을 호출하는 문제)은 비슷하지만 별개 항목이라 역할 비교로만 다룹니다.

BOLA가 자주 생기는 전형적인 경로는 다음과 같습니다.

- 새 기능을 만들며 "조회 API는 이미 보호됨"이라고 가정하고 수정·삭제 API를 추가할 때 소유자 검사를 복사하지 않는 경우
- 프런트엔드가 자기 것만 보여 주므로 서버는 믿어도 된다고 판단하는 경우
- 관리자용·내부용으로 만든 API가 나중에 외부에 노출되는 경우
- 목록 API는 소유자 필터를 거는데 상세·내보내기(export)·첨부파일 다운로드 API는 빠뜨리는 경우
- 응답에 포함된 중첩 객체(예: 주문 안의 배송지 정보)의 소유 관계를 따로 검사하지 않는 경우

이 가운데 어느 것도 "복잡한 해킹 기술"이 필요하지 않다는 점이 중요합니다. 필요한 것은 두 번째 사용자 토큰과, 식별자를 바꿔 보내는 요청 하나입니다. 그래서 같은 요청을 **체계적으로 모든 엔드포인트에 반복**하는 일은 사람의 수동 탐색보다 자동화가 훨씬 적합합니다.

<figure class="article-figure"><img src="{{ '/assets/images/api-bola-two-user-authorization-matrix.svg' | relative_url }}" alt="사용자 A와 B가 각각 자신의 주문과 상대방 주문에 요청을 보낼 때 서버가 소유자 검사를 통과하면 200, 거절하면 403 또는 404를 반환하고 BOLA 결함이 있으면 B의 요청이 200으로 통과하는 구조"><figcaption>그림. 두 사용자 A·B가 자기 객체와 남의 객체에 요청할 때 기대하는 응답과, BOLA 결함이 있을 때 달라지는 응답. 이미지 출처: 직접 제작</figcaption></figure>

## 취약한 코드와 안전한 코드 비교

테스트를 설계하려면 결함이 코드에서 어떻게 생기는지 알아야 어디를 찌를지 보입니다. 아래는 앞서 SQL에서 본 소유자 조건 유무를 애플리케이션 코드로 옮긴 가상 예시입니다. Python과 Flask 스타일의 의사 코드이며, 프레임워크를 몰라도 흐름만 읽으면 됩니다.

```python
# 취약한 핸들러: 로그인 여부만 확인하고 소유자는 확인하지 않는다
@app.get("/orders/<int:order_id>")
@login_required
def get_order(order_id):
    order = db.query("SELECT * FROM orders WHERE id = %s", [order_id])
    if order is None:
        return {"error": "not found"}, 404
    return order, 200
```

```python
# 안전한 핸들러: 조회 조건에 현재 사용자를 포함시킨다
@app.get("/orders/<int:order_id>")
@login_required
def get_order(order_id):
    order = db.query(
        "SELECT * FROM orders WHERE id = %s AND owner_id = %s",
        [order_id, current_user.id],
    )
    if order is None:
        # 존재 여부를 숨기기 위해 '없음'과 '권한 없음'을 같은 응답으로 통일
        return {"error": "not found"}, 404
    return order, 200
```

차이는 `AND owner_id = %s` 한 줄입니다. 두 번째 방식은 "찾은 다음 검사"가 아니라 "찾을 때부터 조건에 포함"하기 때문에, 나중에 누군가 검사 코드를 지워도 데이터가 아예 조회되지 않아 방어가 한 겹 더 있는 셈입니다. 이를 흔히 **쿼리 수준 범위 제한(scoping)**이라고 부릅니다. 역할 기반 예외(관리자는 모두 조회 가능)가 필요하면 그 예외를 한곳에 모아 두는 것이 좋습니다. 여러 핸들러에 `if user.is_admin` 조건이 흩어져 있을수록 한 곳이 빠지기 쉽고, 테스트도 어렵습니다.

두 방식을 비교하면 테스트 관점에서 다음 차이가 있습니다. 표는 일반적인 경향을 정리한 것이며 구현에 따라 달라질 수 있습니다.

| 구분 | 번호만으로 조회(취약) | 소유자 조건 포함 조회(안전) |
|---|---|---|
| 남의 객체 요청 결과 | 200과 함께 데이터 반환 | 조회 0건, 404 또는 403 |
| 일반 기능 테스트가 잡는가 | 못 잡음 (본인 데이터만 확인) | 해당 없음 |
| 권한 테스트가 잡는가 | 잡음 (B의 토큰이 200이면 실패) | 통과 |
| 코드 리뷰에서 발견 단서 | WHERE 절에 사용자 조건 없음 | 사용자 조건이 쿼리에 포함 |
| 정보 노출 위험 | 데이터와 존재 여부 모두 노출 | 정책에 따라 존재 여부도 숨길 수 있음 |
| 관리자 예외 처리 | 보통 별도 구분 없이 전부 노출 | 역할 분기를 한곳에 모으기 쉬움 |

## 권한 테스트 매트릭스 설계

이제 테스트를 설계합니다. 핵심 도구는 **권한 테스트 매트릭스**라는 표입니다. 행은 "요청하는 사용자", 열은 "대상 객체의 주인", 각 칸에는 기대하는 응답을 적습니다. 앞서 기반 기술에서 본 소유 관계와 역할이 이 표의 축이 됩니다. 가상의 주문 API를 예로 들면 다음과 같습니다.

| 요청 사용자 | A 소유 주문 | B 소유 주문 | 다른 테넌트 C 주문 | 존재하지 않는 주문 |
|---|---|---|---|---|
| 비로그인(토큰 없음) | 401 | 401 | 401 | 401 |
| 사용자 A | 200 | 403 또는 404 | 403 또는 404 | 404 |
| 사용자 B | 403 또는 404 | 200 | 403 또는 404 | 404 |
| 상담원(같은 테넌트) | 정책에 따라 200 | 정책에 따라 200 | 403 또는 404 | 404 |
| 관리자(같은 테넌트) | 200 | 200 | 403 또는 404 | 404 |

여기서 눈여겨볼 점은 두 가지입니다. 첫째, **200이어야 하는 칸은 대각선뿐**이고 나머지는 모두 거절이어야 합니다. 둘째, 관리자·상담원 같은 역할도 **다른 테넌트의 객체**에는 접근하면 안 된다는 칸이 있습니다. 실무에서 사고가 잦은 곳이 바로 이 마지막 열(테넌트 경계)입니다.

이 표를 엔드포인트마다 만들면 칸이 폭발적으로 늘어나므로, 현실적으로는 다음 순서로 범위를 줄입니다.

1. **객체 식별자를 받는 엔드포인트를 목록화**한다. OpenAPI(OpenAPI Specification, API를 기계가 읽을 수 있게 기술하는 표준 문서) 명세에 `{orderId}` 같은 경로 파라미터가 있는 항목을 뽑으면 후보가 나옵니다.
2. **HTTP 메서드별로 위험도를 매긴다.** 조회(GET)는 정보 노출, 수정(PUT·PATCH)과 삭제(DELETE)는 데이터 변조·파괴이므로 후자를 먼저 본다.
3. **민감한 자원부터** 매트릭스를 채운다. 결제, 개인정보, 주소, 첨부파일, 내보내기 기능이 우선순위가 높다.
4. 나머지는 **같은 패턴을 파라미터화한 테스트 한 벌**로 전체에 적용한다.

OpenAPI 명세에서 후보를 뽑는 일도 자동화할 수 있습니다. 아래는 명세 파일에서 경로 파라미터가 있는 엔드포인트와 메서드를 나열하는 짧은 스크립트 예시입니다.

```python
# list_object_endpoints.py -- OpenAPI(JSON)에서 객체 식별자를 받는 엔드포인트 나열
import json, re, sys

spec = json.load(open(sys.argv[1], encoding="utf-8"))
for path, methods in spec.get("paths", {}).items():
    if re.search(r"\{[^}]+\}", path):  # 경로에 {id} 같은 파라미터가 있는가
        for method in methods:
            if method.lower() in {"get", "put", "patch", "delete"}:
                print(method.upper(), path)
```

이 스크립트가 출력하는 목록이 권한 테스트 범위의 "분모"가 됩니다. 분모를 모르면 "권한 테스트를 했다"는 말이 얼마나 덮었는지 알 수 없습니다. 목록과 실제 테스트에 등장한 엔드포인트를 비교해 빠진 것을 찾는 것이 커버리지 관점의 첫걸음입니다.

## pytest로 두 사용자 테스트 만들기

이제 매트릭스의 칸을 자동 테스트로 바꿉니다. pytest(Python의 대표적인 테스트 프레임워크)와 requests 라이브러리를 쓴 예시입니다. 앞서 기반 기술에서 말한 "두 사용자와 격리된 테스트 데이터"를 fixture로 준비하고, 상태 코드 허용 집합으로 단언합니다.

```python
# test_order_authorization.py
import os
import pytest
import requests

BASE = os.environ["API_BASE_URL"]           # 예: 테스트 환경 주소(운영 주소 금지)
DENIED = {403, 404}                          # 정책상 '거절'로 인정하는 상태 코드


def login(username, password):
    r = requests.post(f"{BASE}/auth/token",
                      json={"username": username, "password": password},
                      timeout=10)
    r.raise_for_status()
    return {"Authorization": "Bearer " + r.json()["access_token"]}


@pytest.fixture(scope="session")
def user_a():
    return login(os.environ["USER_A"], os.environ["PASS_A"])


@pytest.fixture(scope="session")
def user_b():
    return login(os.environ["USER_B"], os.environ["PASS_B"])


@pytest.fixture()
def order_of_a(user_a):
    """사용자 A 소유의 주문을 테스트용으로 만들고, 끝나면 정리한다."""
    r = requests.post(f"{BASE}/orders", json={"item": "test-item", "qty": 1},
                      headers=user_a, timeout=10)
    assert r.status_code == 201
    order_id = r.json()["id"]
    yield order_id
    requests.delete(f"{BASE}/orders/{order_id}", headers=user_a, timeout=10)


def test_owner_can_read(order_of_a, user_a):
    r = requests.get(f"{BASE}/orders/{order_of_a}", headers=user_a, timeout=10)
    assert r.status_code == 200


def test_other_user_cannot_read(order_of_a, user_b):
    r = requests.get(f"{BASE}/orders/{order_of_a}", headers=user_b, timeout=10)
    assert r.status_code in DENIED, f"BOLA 의심: 상태 {r.status_code}"


def test_other_user_cannot_modify(order_of_a, user_a, user_b):
    r = requests.patch(f"{BASE}/orders/{order_of_a}", json={"qty": 99},
                       headers=user_b, timeout=10)
    assert r.status_code in DENIED
    # 거절 응답만 믿지 말고, 실제 데이터가 바뀌지 않았는지 소유자로 재확인
    check = requests.get(f"{BASE}/orders/{order_of_a}", headers=user_a, timeout=10)
    assert check.json()["qty"] == 1


def test_other_user_cannot_delete(order_of_a, user_a, user_b):
    r = requests.delete(f"{BASE}/orders/{order_of_a}", headers=user_b, timeout=10)
    assert r.status_code in DENIED
    still = requests.get(f"{BASE}/orders/{order_of_a}", headers=user_a, timeout=10)
    assert still.status_code == 200
```

이 코드에서 배울 점이 몇 가지 있습니다. 첫째 `test_other_user_cannot_modify`처럼 **상태 코드뿐 아니라 부작용(side effect)이 없었음을 소유자 관점에서 재확인**합니다. 거절 코드(403)를 반환하면서도 이미 DB는 바뀌어 버린 결함이 실제로 존재하기 때문입니다. 둘째, 환경 변수로 주소와 계정을 받아 **운영 주소를 코드에 박지 않습니다**. 셋째, fixture가 테스트 데이터를 만들고 정리해 다른 테스트에 영향을 남기지 않습니다.

여러 엔드포인트에 같은 패턴을 적용하려면 `pytest.mark.parametrize`로 표 형태의 데이터를 돌립니다. 엔드포인트가 늘어도 테스트 코드는 늘지 않고 **표의 행만 늘어나는** 구조가 유지보수에 유리합니다.

```python
# 엔드포인트별 (메서드, 경로 템플릿, 요청 본문) 표를 한 벌의 테스트로 전개
CASES = [
    ("GET",    "/orders/{id}",          None),
    ("PATCH",  "/orders/{id}",          {"qty": 5}),
    ("GET",    "/orders/{id}/receipt",  None),
    ("GET",    "/orders/{id}/shipment", None),
    ("DELETE", "/orders/{id}",          None),
]


@pytest.mark.parametrize("method,path,body", CASES)
def test_b_is_denied_on_a_object(method, path, body, order_of_a, user_b):
    url = BASE + path.format(id=order_of_a)
    r = requests.request(method, url, json=body, headers=user_b, timeout=10)
    assert r.status_code in DENIED, f"{method} {path} -> {r.status_code}"
```

실행 결과는 다음과 같은 모양이 됩니다. 아래는 형태를 보여 주는 **가상의 출력**이며, 어느 시스템에서 실제 측정한 값이 아닙니다.

```text
$ pytest test_order_authorization.py -q
.........F.                                                          [100%]
FAILED test_order_authorization.py::test_b_is_denied_on_a_object[GET-/orders/{id}/receipt-None]
AssertionError: GET /orders/{id}/receipt -> 200
1 failed, 10 passed
```

이 가상 결과에서 상세·수정·삭제는 막혔는데 `receipt`(영수증) 하위 경로만 200이 나왔습니다. 현실에서도 "본체는 보호했지만 파생 자원(영수증, 첨부, 이력)을 빠뜨리는" 패턴이 흔해서, 하위 경로를 CASES에 포함하는 것이 중요합니다.

## 목록·검색·일괄 처리·간접 참조에서 놓치기 쉬운 곳

앞서 기반 기술에서 식별자가 경로 외에도 여러 곳에 실려 온다고 했습니다. 단건 조회만 점검하면 다음 구멍을 놓칩니다.

**목록과 검색.** `GET /orders?userId=1002`처럼 쿼리 문자열의 필터 값을 클라이언트가 지정할 수 있는 경우입니다. 서버가 "로그인한 사용자의 것만"이라는 조건을 강제하지 않고 파라미터를 신뢰하면 B가 `userId=A`를 보내 A의 목록을 받습니다. 테스트는 B의 토큰으로 A의 식별자를 필터에 넣어 보내고, 응답에 A 소유 객체가 한 건도 없어야 함을 확인합니다.

**일괄(bulk) 처리.** `POST /orders/bulk-cancel` 본문에 `{"ids": [1001, 1002, 1003]}`처럼 여러 식별자를 보내는 경우, 첫 번째만 검사하고 나머지는 통과시키는 결함이 생길 수 있습니다. 내 것 하나와 남의 것 하나를 섞어 보내 **전체가 거절되는지, 내 것만 처리되고 남의 것은 무시되는지**를 정책대로 확인합니다.

**중첩 객체와 요청 본문 속 식별자.** `POST /shipments` 본문에 `orderId`가 들어 있는데 그 주문이 내 것인지 검사하지 않으면, 남의 주문에 배송 정보를 붙일 수 있습니다. 경로에 식별자가 없어도 본문의 모든 외래 키(foreign key, 다른 객체를 가리키는 식별자) 필드를 소유 검사 대상으로 봐야 합니다.

**간접 참조와 첨부파일.** 이미지 다운로드 URL, 서명 링크, 내보내기 파일 이름처럼 "다른 방식으로 객체를 가리키는" 경로입니다. 링크가 한번 만들어지면 누구나 열 수 있는 구조가 아닌지, 링크 유효 시간과 대상 사용자 제한이 있는지 확인합니다.

**대량 할당(mass assignment).** `PATCH /users/me` 요청에 `{"role": "admin", "owner_id": 1002}` 같은 필드를 섞어 보냈을 때 서버가 이를 그대로 반영하면 안 됩니다. 소유자·역할 같은 필드는 클라이언트가 바꾸지 못하게 서버가 걸러야 하며, 이것도 권한 테스트의 한 칸입니다.

점검할 위치를 한눈에 정리하면 다음과 같습니다.

| 식별자가 실려 오는 위치 | 예시 | 테스트 아이디어 |
|---|---|---|
| 경로 파라미터 | `/orders/{id}` | B의 토큰으로 A의 id 호출 |
| 쿼리 문자열 | `?userId=A` | 필터에 남의 식별자 지정 후 결과 확인 |
| 요청 본문 필드 | `{"orderId": 1001}` | 남의 객체를 참조하는 하위 자원 생성 시도 |
| 일괄 요청 배열 | `{"ids": [...]}` | 내 것과 남의 것을 섞어 전송 |
| 헤더·쿠키 | `X-Tenant-Id: C` | 다른 테넌트 값으로 위조 |
| 서명 URL·공유 링크 | `/files/abc?sig=...` | 만료·재사용·다른 사용자 접근 확인 |

## CI 통합과 결과 해석

권한 테스트는 한 번 돌리고 끝나는 일이 아니라 **새 엔드포인트가 추가될 때마다 다시** 돌아야 의미가 있습니다. CI(Continuous Integration, 코드 변경마다 빌드·테스트를 자동 실행하는 체계)에 넣어 병합 전 실행하는 것이 가장 효과적입니다. 아래는 GitHub Actions 스타일의 설정 예시입니다. 비밀 값은 저장소 시크릿으로 두고, 테스트 대상은 **격리된 스테이징 환경**으로 한정합니다.

{% raw %}
```yaml
# .github/workflows/authz-tests.yml (예시)
name: authz-tests
on:
  pull_request:
    paths: ["api/**", "tests/authz/**"]
jobs:
  authz:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: "3.12" }
      - run: pip install pytest requests
      - run: pytest tests/authz -q --junitxml=authz-report.xml
        env:
          API_BASE_URL: ${{ secrets.STAGING_API_URL }}
          USER_A: ${{ secrets.AUTHZ_USER_A }}
          PASS_A: ${{ secrets.AUTHZ_PASS_A }}
          USER_B: ${{ secrets.AUTHZ_USER_B }}
          PASS_B: ${{ secrets.AUTHZ_PASS_B }}
```
{% endraw %}

결과를 해석할 때는 실패 유형을 구분하면 대응이 빨라집니다. 앞서 본 상태 코드 구분이 여기에서 쓰입니다.

| 실패 모습 | 가능한 의미 | 우선 확인할 것 |
|---|---|---|
| B의 요청이 200 | 객체 수준 인가 누락(BOLA 의심) | 해당 핸들러의 쿼리에 소유자 조건이 있는가 |
| B의 요청이 403인데 데이터가 바뀜 | 검사 순서 오류(수정 후 검사) | 수정 로직과 검사 로직의 순서 |
| 소유자 A 본인의 요청이 403 | 과도한 차단, 회귀 | 최근 권한 로직 변경, 토큰 범위 |
| 401이 와야 할 곳에서 200 | 인증 누락 | 엔드포인트에 인증 미들웨어가 붙었는가 |
| 간헐적으로만 실패 | 테스트 데이터 격리 문제 | fixture 정리, 병렬 실행 충돌 |

실패했다고 곧바로 "취약점"으로 단정하지 말고, 정책(403이냐 404냐, 상담원의 허용 범위)이 테스트에 올바르게 반영되었는지 먼저 확인합니다. 반대로 통과한다고 해서 안전이 증명되는 것은 아니라는 점을 아래 한계 절에서 다룹니다.

## 업무 예시: 주문·배송 API 점검 흐름

아래는 가상의 쇼핑몰 팀이 새 릴리스 전에 권한 점검을 수행하는 흐름입니다. 실제 사례가 아니라 이 글을 위해 구성한 시나리오입니다.

1. **분모 만들기.** OpenAPI 명세에서 경로 파라미터가 있는 GET·PUT·PATCH·DELETE 엔드포인트를 뽑아 보니 주문, 배송, 영수증, 리뷰 관련 24개가 나왔다고 가정합니다.
2. **우선순위 정하기.** 개인정보(배송지, 연락처)와 금전(환불, 취소)이 걸린 9개를 1순위로 정합니다.
3. **계정과 데이터 준비.** 테넌트 1의 사용자 A·B, 상담원, 테넌트 2의 사용자 C를 테스트 환경에 만들고 각자의 주문 1건씩을 fixture로 생성합니다.
4. **매트릭스 채우기.** 9개 엔드포인트 × 4개 요청 주체(비로그인, B, 상담원, C)의 기대값을 표로 합의합니다. 이때 "상담원은 같은 테넌트의 주문을 읽을 수 있으나 수정은 불가" 같은 정책이 처음으로 문서에 적힙니다. 이것만으로도 팀 내 인식 차이를 찾는 효과가 있습니다.
5. **자동화.** 앞의 parametrize 패턴으로 한 벌의 테스트를 만들고, 표의 행을 데이터 파일로 분리합니다.
6. **실패 분석.** 첫 실행에서 영수증 하위 경로가 200을 반환하는 것이 드러났다고 가정합니다. 핸들러가 부모 주문 검사를 호출하지 않고 영수증 테이블만 id로 조회하는 것이 원인이었고, 영수증 조회에도 `owner_id` 조건을 넣어 수정합니다.
7. **회귀 방지.** 이 테스트를 PR(Pull Request, 코드 변경 병합 요청) 검증에 포함하고, 새 엔드포인트 추가 시 분모 스크립트 결과와 테스트 목록을 비교하는 단계를 체크리스트에 넣습니다.

이 흐름에서 QA가 만든 가장 큰 가치는 테스트 코드 자체보다 **"누가 무엇을 해도 되는가"라는 정책 표**입니다. 표가 있으면 개발자는 구현 기준을 얻고, 리뷰어는 검증 기준을 얻으며, 보안 담당자는 감사 근거를 얻습니다.

## 응답 본문 점검: 거절은 했는데 데이터는 새는 경우

상태 코드만 보면 놓치는 결함이 하나 더 있습니다. 서버가 200을 반환하되 본문에 **내 것이 아닌 필드**가 섞여 나오는 **과다 노출(excessive data exposure)** 문제입니다. 예를 들어 내 주문 조회 응답에 다른 사용자의 이메일 주소나 내부 메모 필드가 포함되어 있다면, 요청한 객체는 내 것이 맞아도 응답에는 남의 정보가 실려 있는 셈입니다. 앞서 기반 기술에서 말한 소유 관계는 객체 단위뿐 아니라 **필드 단위**에도 적용됩니다. 응답을 만드는 직렬화(serialization, 객체를 JSON으로 바꾸는 과정) 코드가 DB 행 전체를 그대로 내보내면 이런 일이 생기기 쉽습니다.

테스트는 두 가지 방식으로 만들 수 있습니다. 하나는 **허용 목록(allow-list) 단언**으로, 응답 JSON의 키 집합이 명세에 정의된 필드와 정확히 같은지 확인합니다. 다른 하나는 **금지 필드 단언**으로 `internal_note`, `password_hash`, 다른 사용자의 식별자 같은 필드가 응답 어디에도 없는지 재귀적으로 확인합니다. 아래는 가상의 응답 구조를 가정한 예시입니다.

```python
ALLOWED_ORDER_KEYS = {"id", "item", "qty", "status", "created_at"}
FORBIDDEN_KEYS = {"owner_id", "internal_note", "password_hash", "tenant_id"}


def walk_keys(obj):
    """JSON 안의 모든 키를 재귀적으로 꺼낸다."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from walk_keys(v)
    elif isinstance(obj, list):
        for item in obj:
            yield from walk_keys(item)


def test_order_response_has_no_extra_fields(order_of_a, user_a):
    r = requests.get(f"{BASE}/orders/{order_of_a}", headers=user_a, timeout=10)
    body = r.json()
    assert set(body.keys()) <= ALLOWED_ORDER_KEYS, set(body.keys()) - ALLOWED_ORDER_KEYS
    assert FORBIDDEN_KEYS.isdisjoint(set(walk_keys(body)))
```

이 테스트는 정책이 바뀔 때마다 허용 목록을 같이 고쳐야 하는 비용이 있습니다. 그래서 모든 API에 적용하기보다 개인정보와 내부 운영 정보가 섞이기 쉬운 응답(사용자 프로필, 주문 상세, 관리자 목록)에 우선 적용하고, 명세(OpenAPI 스키마)에서 허용 필드를 자동으로 읽어 오도록 만들어 유지 비용을 줄이는 방법을 생각해 볼 수 있습니다.

또 하나 점검할 것은 **로그와 오류 메시지**입니다. 권한 거절 응답의 본문에 "주문 1002는 사용자 7번의 소유입니다" 같은 문장이 들어 있으면 거절 자체가 정보 누출이 됩니다. 응답 본문은 "찾을 수 없습니다" 정도로 단순하게 두고, 상세 사유는 서버 로그에만 남기는 것이 일반적인 권장입니다. QA는 거절 응답의 본문 문자열에 다른 사용자의 식별자·이름·이메일이 포함되지 않는지도 한 줄 단언으로 확인할 수 있습니다.

## 한계와 적용 기준 Q&A

### Q. 권한 테스트가 모두 통과하면 BOLA가 없다고 말해도 되나요?

A. 아닙니다. 테스트는 **작성한 칸**만 확인합니다. 매트릭스에 없는 엔드포인트, 경로를 우회하는 비동기 작업(큐 처리, 배치), 캐시된 응답, 내보내기 파일은 따로 점검하지 않으면 사각지대로 남습니다. 통과 결과는 "점검한 범위에서 결함이 발견되지 않았다"는 뜻으로 보고하고, 범위(분모 대비 몇 개를 덮었는지)를 함께 적어야 정직합니다.

### Q. 서버가 아니라 프런트엔드에서 막으면 안 되나요?

A. 프런트엔드 제어는 사용성 개선일 뿐 보안 통제가 아닙니다. 클라이언트는 사용자가 완전히 통제하는 환경이므로 서버가 매 요청마다 소유 관계를 검사해야 합니다. 테스트도 UI를 거치지 않고 HTTP 요청으로 직접 호출해야 UI 차단에 가려진 결함이 드러납니다.

### Q. UUID를 쓰면 이 테스트는 필요 없지 않나요?

A. 필요합니다. 예측 불가능한 식별자는 추측 공격을 어렵게 할 뿐 인가를 대신하지 않습니다. 식별자는 로그, 이메일 링크, 공유 화면, 브라우저 기록 등으로 새어 나가며, 새어 나간 식별자로 접근했을 때 서버가 막아야 합니다.

### Q. 어느 팀이 이 테스트를 소유해야 하나요?

A. 정책 표는 제품·개발·QA·보안이 함께 합의하고, 자동화 코드는 보통 QA나 개발 팀이 저장소에서 관리합니다. 중요한 것은 소유 팀이 정해져 있고, 엔드포인트 추가 절차에 "권한 매트릭스 갱신"이 들어 있는 것입니다. 팀 규모와 조직 구조에 따라 형태는 달라질 수 있습니다.

### Q. 어떤 경우에는 이 방식이 과한가요?

A. 모든 사용자가 같은 데이터를 공유하는 공개 읽기 전용 API, 사용자별 데이터가 전혀 없는 내부 도구라면 객체 수준 매트릭스의 이득이 작습니다. 반대로 개인정보·결제·다중 테넌트가 걸려 있다면 비용 대비 효과가 큽니다. 처음에는 민감 자원 몇 개로 시작해 범위를 늘리는 점진적 접근을 권합니다.

### Q. 운영 환경에서 직접 실행해도 되나요?

A. 권장하지 않습니다. 쓰기·삭제 요청이 포함되고 실제 사용자 데이터가 섞일 수 있습니다. 격리된 스테이징에 가상 계정과 가상 데이터를 두고 실행하며, 운영 점검이 필요하면 읽기 전용 요청에 한정하고 승인 절차와 감사 기록을 갖춘 뒤에 진행합니다.

### Q. 이 글의 접근과 DAST·SAST는 어떻게 함께 쓰나요?

A. 이미 다룬 DAST(Dynamic Application Security Testing, 실행 중인 앱에 요청을 보내 취약점을 찾는 방식)와 SAST(Static Application Security Testing, 소스 코드를 정적으로 분석하는 방식)는 일반적인 취약 패턴 탐지에 강하고, 이 글의 매트릭스 방식은 **우리 서비스의 도메인 권한 규칙**을 검증하는 데 강합니다. 서로 대체 관계가 아니라 보완 관계입니다.

<h3 class="references-heading">참고 자료</h3>

- [OWASP API Security Top 10 2023: API1:2023 Broken Object Level Authorization](https://owasp.org/API-Security/editions/2023/en/0xa1-broken-object-level-authorization/)
- [OWASP Web Security Testing Guide: Testing for Insecure Direct Object References](https://owasp.org/www-project-web-security-testing-guide/latest/4-Web_Application_Security_Testing/05-Authorization_Testing/04-Testing_for_Insecure_Direct_Object_References)
- [OWASP Cheat Sheet Series: Authorization Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html)
- [OWASP Cheat Sheet Series: Insecure Direct Object Reference Prevention Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Insecure_Direct_Object_Reference_Prevention_Cheat_Sheet.html)
- [OWASP API Security Top 10 2023: API5:2023 Broken Function Level Authorization](https://owasp.org/API-Security/editions/2023/en/0xa5-broken-function-level-authorization/)
- [MDN Web Docs: HTTP 403 Forbidden](https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/403)
- [pytest 공식 문서: How to parametrize fixtures and test functions](https://docs.pytest.org/en/stable/how-to/parametrize.html)
