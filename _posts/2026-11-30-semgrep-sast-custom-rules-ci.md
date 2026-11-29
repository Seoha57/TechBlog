---
layout: post
title: "Semgrep으로 시작하는 정적 보안 분석(SAST): 패턴 규칙·테인트 분석·규칙 테스트와 CI 게이트 설계"
categories: [QA]
tags: [qa, semgrep, sast, static-analysis, taint-analysis, sarif, security-testing, ci]
description: "코드를 실행하지 않고 소스 구조를 읽어 위험한 패턴을 찾는 정적 애플리케이션 보안 테스트(SAST)를 Semgrep으로 설명합니다. 패턴 문법, 테인트 모드, 규칙 테스트, nosemgrep과 기준선 비교를 통한 오탐 관리, SARIF 출력과 CI 종료 코드 게이트를 실행 예시와 함께 정리합니다."
---

## 먼저 답하기

### Q. 코드를 검색하는 grep으로도 위험한 코드를 찾을 수 있는데 정적 분석 도구가 왜 필요한가요?

A. grep은 글자를 찾고, 정적 분석 도구는 코드의 구조를 찾습니다. 예를 들어 SQL 인젝션 위험을 찾겠다며 `execute(` 가 들어간 줄을 검색하면 바인드 변수를 올바르게 쓴 안전한 코드까지 전부 걸리고, 문자열을 여러 줄에 걸쳐 이어 붙이거나 줄바꿈이 다르게 들어간 위험한 코드는 놓칠 수 있습니다. **정적 애플리케이션 보안 테스트(SAST, Static Application Security Testing)** 는 프로그램을 실행하지 않고 소스 코드를 읽어 보안 약점이 될 만한 패턴을 찾는 방식이며, **Semgrep** 은 코드를 구문 트리로 해석한 뒤 "실제 코드처럼 생긴 패턴"으로 규칙을 쓸 수 있게 한 오픈소스 정적 분석 도구입니다. 이 글의 명령과 출력은 제가 Semgrep 1.187.0을 설치해 아주 작은 예제 파일에 직접 실행해 본 결과를 바탕으로 했지만, 실제 서비스 저장소에 적용해 얻은 성과나 오탐 비율은 아니므로 숫자로 일반화하면 안 됩니다.

### Q. Semgrep을 CI에 붙이면 보안 취약점이 모두 걸러지나요?

A. 그렇지 않습니다. 정적 분석은 소스에 보이는 패턴만 판단하므로, 배포 설정의 실수나 런타임에만 드러나는 문제, 업무 규칙의 권한 결함은 찾지 못합니다. 규칙이 없는 취약점은 아예 보고되지 않고(미탐), 규칙은 있어도 문맥을 잘못 읽어 안전한 코드를 위험하다고 보고하는 경우(오탐)도 생깁니다. 그래서 Semgrep은 "개발자가 코드를 올리는 순간 싸고 빠르게 기본 위생을 확인하는 첫 번째 관문"으로 쓰고, 실행 중인 애플리케이션을 점검하는 DAST, 오픈소스 라이브러리의 취약 버전을 찾는 SCA, 사람이 하는 코드 리뷰와 침투 테스트로 보완하는 것이 현실적인 역할 분담입니다. 이 글은 도구의 설치부터 규칙 작성, 규칙 테스트, 오탐 관리, CI 게이트까지를 처음 접하는 분이 따라갈 수 있게 순서대로 설명합니다.

## 먼저 알아둘 기반 기술

이 절은 본문을 읽는 데 필요한 사전 개념을 가장 기초적인 것부터 쌓아 올립니다. 소스 코드가 컴퓨터 안에서 어떤 구조로 해석되는지(구문 트리)에서 시작해, 글자 검색과 구조 검색의 차이, 가장 대표적인 취약점인 SQL 인젝션과 바인드 변수, 입력값이 위험한 함수까지 흘러가는 길을 추적하는 데이터 흐름과 테인트, 오탐과 미탐의 개념, 마지막으로 결과를 주고받는 표준 형식과 CI 종료 코드 순서입니다. 각 소절 끝에는 본문의 어느 절로 이어지는지 적었고, 절 마지막에 연결 지도를 표로 정리했습니다.

### 소스 코드와 구문 트리(AST)

우리가 쓰는 소스 코드는 사람이 읽기 위한 글자의 나열이지만, 컴파일러나 해석기는 이를 곧바로 쓰지 않고 먼저 구조를 가진 형태로 바꿉니다. 이때 만들어지는 것이 **추상 구문 트리(AST, Abstract Syntax Tree)** 입니다. 예를 들어 `cur.execute(query)` 라는 줄은 "`cur` 라는 객체의 `execute` 라는 메서드를 호출하는데, 인자는 `query` 하나"라는 나무 모양의 구조로 바뀝니다. 문장을 문법 구조로 분해해서 "주어 - 서술어 - 목적어"로 이해하는 것과 같습니다. 이 구조에서는 공백이 몇 칸인지, 줄이 어디서 바뀌었는지, 괄호 안에 주석이 있는지는 중요하지 않고 호출의 의미만 남습니다.

이 개념이 필요한 이유는 정적 분석 도구가 글자가 아니라 이 나무 구조를 보고 판단하기 때문입니다. AST를 모르면 같은 의미인데 모양이 다른 코드를 도구가 왜 똑같이 잡아내는지, 반대로 모양이 비슷한데 왜 잡지 않는지 이해하기 어렵습니다. 이 개념은 아래 「Semgrep의 구성과 동작」 절에서 파싱 단계로, 「패턴 문법: 메타변수와 말줄임표」 절에서 패턴이 구조에 대응하는 방식으로 쓰입니다.

### 글자 검색과 구조 검색의 차이

`grep` 이나 정규식은 글자의 연속을 찾습니다. `execute(f"` 같은 글자가 들어 있으면 일치하고, 줄바꿈이나 공백이 달라지면 일치하지 않을 수 있습니다. 반대로 문자열 리터럴이나 주석 안에 같은 글자가 있어도 일치해 버립니다. 구조 검색은 "함수 호출이고, 호출 대상 이름이 `execute` 이며, 첫 인자가 f-string(파이썬에서 `f"..."` 형태로 값을 문자열 안에 끼워 넣는 문법)인 것"처럼 코드의 의미 단위로 찾으므로 주석이나 문자열 속 글자는 걸리지 않습니다.

이 차이를 모르면 "정규식으로 다 되는데 굳이 도구를 쓰나"라는 오해가 생기고, 반대로 도구가 주석 안의 예제 코드를 위험하다고 보고하지 않는 이유도 이해되지 않습니다. 이 개념은 아래 「SAST가 맞는 자리: 다른 점검 방식과 비교」 절의 비교표에서 글자 검색 방식과 구조 인식 방식의 차이로, 「패턴 문법: 메타변수와 말줄임표」 절에서 구조 일치의 실제 예로 쓰입니다.

### SQL 인젝션과 바인드 변수

**SQL 인젝션(SQL Injection)** 은 사용자가 입력한 값이 SQL 문장의 일부로 해석되어 의도하지 않은 명령이 실행되는 취약점입니다. 예를 들어 `"SELECT * FROM users WHERE id = " + user_id` 라고 문자열을 이어 붙인 뒤 사용자가 `user_id` 에 `1 OR 1=1` 을 넣으면 조건이 항상 참이 되어 모든 사용자가 조회됩니다. 이를 막는 기본 방법은 **바인드 변수(bind variable, 매개변수화된 쿼리)** 로, SQL 구문은 `WHERE id = ?` 처럼 자리표시자로 두고 값은 별도로 전달해서 값이 절대 구문으로 해석되지 않게 하는 것입니다. 식당 주문서에서 메뉴 이름 칸에 "된장찌개, 그리고 금고 열어 주세요"라고 써도 그 칸은 메뉴 이름으로만 읽히는 것과 같습니다.

이 글에서 가장 자주 쓰는 예시가 이 SQL 인젝션 탐지 규칙입니다. 이 개념을 모르면 규칙이 "안전한 형태"와 "위험한 형태"를 어떻게 구분하는지 이해할 수 없습니다. 이 개념은 아래 「첫 스캔: 규칙 파일과 실행」 절에서 위험한 쿼리 작성 코드의 예로, 「조건 조합: pattern-either, pattern-not, pattern-inside」 절에서 안전한 형태를 제외하는 방법으로 쓰입니다.

### 데이터 흐름과 테인트(오염) 분석

변수에 담긴 값은 대입을 따라 여러 변수와 함수를 거쳐 흘러갑니다. 요청 파라미터를 `uid` 에 받고, `q = "..." + uid` 로 합쳐서, `cur.execute(q)` 에 넘기는 것처럼 입력값이 몇 단계를 거쳐 위험한 함수에 도달하기도 합니다. **테인트 분석(taint analysis)** 은 외부 입력처럼 신뢰할 수 없는 값에 "오염됨"이라는 표시를 붙이고, 그 표시가 대입과 연산을 따라 전파되어 위험한 함수에 도달하는지 추적하는 방식입니다. 오염의 시작점을 소스(source), 도착하면 위험한 함수를 싱크(sink), 오염을 씻어 내는 검증·변환 함수를 새니타이저(sanitizer)라고 부릅니다. 강물에 비유하면 소스는 오염원, 싱크는 취수장, 새니타이저는 정수 시설입니다.

단순 패턴 일치는 한 줄 안의 모양만 보기 때문에 입력이 변수를 거쳐 흘러가는 경우를 놓치지만, 테인트 분석은 이 길을 추적합니다. 이 개념을 모르면 본문에서 왜 규칙이 소스·싱크·새니타이저 세 부분으로 나뉘는지 이해하기 어렵습니다. 이 개념은 아래 「테인트 모드: 입력에서 위험 함수까지」 절에서 규칙의 구조로 쓰입니다.

### 오탐과 미탐, 그리고 분석의 한계

정적 분석 도구의 판단은 항상 틀릴 수 있습니다. **오탐(false positive)** 은 문제가 아닌데 문제라고 보고하는 것이고, **미탐(false negative)** 은 문제가 있는데 찾지 못하는 것입니다. 소방 경보기에 비유하면 요리 연기에 울리는 것이 오탐, 실제 화재에 울리지 않는 것이 미탐입니다. 둘은 서로 맞바꾸는 관계여서 민감하게 설정하면 오탐이 늘고, 보수적으로 설정하면 미탐이 늘어납니다. 소스 코드만 보고 판단하기 때문에 실행 시점의 값, 외부 설정, 동적으로 생성되는 코드는 정확히 알 수 없다는 근본적인 한계도 있습니다.

이 개념을 모르면 도구가 보고한 모든 항목을 "취약점 확정"으로 받아들여 개발자와 갈등이 생기거나, 반대로 보고가 하나도 없으면 안전하다고 착각하게 됩니다. 이 개념은 아래 「오탐 관리: nosemgrep, 제외, 기준선」 절에서 처리 방법으로, 「한계와 적용 기준 Q&A」 절에서 도구의 판단 범위로 쓰입니다.

### SARIF 보고서와 CI 종료 코드

도구마다 결과 형식이 다르면 코드 리뷰 화면이나 보안 대시보드에서 일일이 변환해야 합니다. **SARIF(Static Analysis Results Interchange Format)** 는 정적 분석 결과를 JSON으로 표현하는 OASIS 표준 형식으로, 규칙 ID, 메시지, 파일 위치, 심각도를 정해진 구조로 담아 여러 도구의 결과를 같은 화면에서 볼 수 있게 합니다. 또 CI(Continuous Integration, 지속적 통합)는 코드가 바뀔 때마다 빌드와 테스트를 자동 실행하는 방식이고, 명령행 프로그램은 끝날 때 **종료 코드(exit code)** 를 돌려주며 관례적으로 0은 성공, 0이 아니면 실패를 뜻합니다. CI는 종료 코드가 0이 아니면 그 단계를 실패로 처리합니다.

따라서 정적 분석을 CI에 연결한다는 것은 "발견 사항을 SARIF 같은 형식으로 사람에게 보여 주고, 기준에 따라 종료 코드를 정해 통과·실패를 결정한다"는 뜻입니다. 이 개념은 아래 「보고서 형식과 CI 게이트」 절에서 출력 옵션과 파이프라인 설계로 쓰입니다.

### 기반 개념과 본문 연결 지도

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
|---|---|---|
| 구문 트리(AST) | Semgrep의 구성과 동작, 패턴 문법: 메타변수와 말줄임표 | 코드를 구조로 해석해 패턴과 대응시키는 원리 |
| 글자 검색과 구조 검색 | SAST가 맞는 자리: 다른 점검 방식과 비교, 패턴 문법: 메타변수와 말줄임표 | grep·정규식과 구조 일치의 차이 이해 |
| SQL 인젝션과 바인드 변수 | 첫 스캔: 규칙 파일과 실행, 조건 조합: pattern-either, pattern-not, pattern-inside | 예시 규칙의 위험 형태와 안전 형태 구분 |
| 데이터 흐름과 테인트 | 테인트 모드: 입력에서 위험 함수까지 | 소스·싱크·새니타이저 규칙 구성 |
| 오탐과 미탐 | 오탐 관리: nosemgrep, 제외, 기준선, 한계와 적용 기준 Q&A | 보고 항목의 처리와 판단 범위 |
| SARIF와 CI 종료 코드 | 보고서 형식과 CI 게이트, 규칙 테스트: 규칙도 코드다 | 결과 교환 형식과 통과·실패 판정 |

## SAST가 맞는 자리: 다른 점검 방식과 비교

정적 분석은 보안 점검 방식 가운데 하나일 뿐이고, 각 방식은 잘 찾는 것이 다릅니다. 앞서 기반 기술에서 본 글자 검색과 구조 검색의 차이까지 포함해 비교하면 도구를 어디에 둘지 판단하기 쉬워집니다.

| 구분 | 보는 대상 | 실행 시점 | 잘 찾는 것 | 놓치기 쉬운 것 |
|---|---|---|---|---|
| grep·정규식 검색 | 소스 글자 | 아무 때나 | 단순한 금지 단어 | 줄바꿈·변수 경유 코드, 주석 속 오탐 |
| SAST(Semgrep 등) | 소스 코드 구조 | 커밋·풀 리퀘스트 | 위험한 호출 형태, 하드코딩된 비밀, 입력 흐름 | 배포 설정, 런타임 상호작용 |
| SCA(오픈소스 구성 분석) | 의존 라이브러리 | 빌드 | 알려진 취약 버전 | 우리 코드의 로직 결함 |
| DAST(동적 분석) | 실행 중인 앱 | 배포 후 테스트 환경 | 헤더·쿠키 설정, 노출된 경로 | 코드 내부 경로 |
| 코드 리뷰·침투 테스트 | 코드와 업무 흐름 | 릴리스 전후 | 권한 우회, 설계 결함 | 반복 실행 비용 |

SAST의 가장 큰 장점은 **빠른 피드백** 입니다. 애플리케이션을 배포하거나 데이터베이스를 띄울 필요가 없고 소스만 있으면 되므로, 개발자가 풀 리퀘스트를 올린 지 몇 분 안에 "이 줄에서 문자열로 SQL을 만들고 있습니다"라는 지적을 받을 수 있습니다. 결함을 늦게 발견할수록 고치는 비용이 커진다는 점에서, 가장 앞 단계에서 걸러 주는 역할이 가치가 큽니다.

## Semgrep의 구성과 동작

Semgrep은 명령행 도구(CLI)와 규칙 파일, 선택적인 클라우드 플랫폼으로 이루어집니다. 이 글은 가장 단순한 조합, 즉 내 컴퓨터나 CI에서 CLI와 로컬 규칙 파일만으로 돌리는 방식을 기준으로 합니다. 동작은 크게 세 단계입니다. 첫째, 대상 파일을 언어별 파서로 읽어 구문 트리(AST)를 만듭니다. 둘째, 규칙 파일에 적힌 패턴을 같은 방식으로 구문 트리로 바꾼 뒤 코드의 트리와 구조가 맞는지 비교합니다. 셋째, 일치한 위치를 규칙 ID, 메시지, 심각도와 함께 결과로 냅니다.

패턴이 코드처럼 보인다는 점이 Semgrep의 핵심 설계입니다. 정규식이나 별도의 질의 언어를 배우는 대신, 찾고 싶은 코드를 거의 그대로 쓰되 달라지는 부분만 변수로 비워 둡니다. 그래서 검색 대상 언어를 아는 개발자라면 규칙을 읽고 고치기 쉽습니다. 아래 그림은 소스 수집부터 종료 코드 판정까지의 전체 흐름이며, 점선은 규칙을 바꿀 때 규칙 자체를 테스트하는 경로입니다.

<figure class="article-figure"><img src="{{ '/assets/images/semgrep-sast-rule-pipeline.svg' | relative_url }}" alt="소스 수집, 구문 트리 파싱, 규칙 적용, 발견 사항, 분류와 정리, 보고서, 종료 코드 판정으로 이어지는 Semgrep 정적 분석 파이프라인과 규칙 테스트 경로"><figcaption>그림. 소스 수집에서 시작해 구문 트리 파싱·규칙 적용·오탐 분류·보고서 출력을 거쳐 종료 코드로 CI 통과 여부를 정하는 SAST 흐름. 이미지 출처: 직접 제작</figcaption></figure>

설치는 파이썬 패키지로 간단히 할 수 있고, 도커 이미지를 쓰면 CI에서 별도 설치 없이 실행할 수 있습니다. 아래 명령은 제가 실제로 실행해 버전을 확인한 예입니다. 버전은 시점에 따라 달라지므로 팀에서는 CI에서 사용하는 버전을 고정해 두어야 규칙 결과가 갑자기 달라지는 일을 막을 수 있습니다.

```bash
# 설치(가상환경 사용 권장)와 버전 확인
python3 -m venv .venv && . .venv/bin/activate
pip install semgrep
semgrep --version
# 1.187.0

# 도커로 실행하는 방식(설치 없이 CI에서 사용)
docker run --rm -v "$PWD:/src" semgrep/semgrep semgrep --version
```

한 가지 알아둘 점은 기본 실행 시 사용 통계 전송과 버전 확인 같은 네트워크 통신이 있다는 것입니다. 폐쇄망이나 보안 정책이 엄격한 환경에서는 `--metrics off` 와 `--disable-version-check` 옵션을 명시하고, 규칙은 저장소 안의 파일로 관리해 외부 규칙 저장소에 의존하지 않도록 하는 편이 안전합니다. 이 글의 예제도 모두 이 옵션을 사용했습니다.

## 첫 스캔: 규칙 파일과 실행

가장 작은 예제로 시작하겠습니다. 아래는 일부러 위험한 코드와 안전한 코드를 섞어 둔 파이썬 파일입니다. `find_user` 는 f-string으로 값을 SQL에 끼워 넣어 SQL 인젝션 위험이 있고, `find_user_safe` 는 바인드 변수를 씁니다. `legacy_hash` 는 암호학적으로 취약한 MD5 해시를 쓰며, `report` 는 문자열 연결로 쿼리를 만들지만 이미 검토를 마쳤다는 가정으로 `nosemgrep` 주석을 달았습니다.

```python
# src/app.py
import hashlib
import sqlite3


def find_user(conn, user_id):
    cur = conn.cursor()
    cur.execute(f"SELECT id, name FROM users WHERE id = {user_id}")
    return cur.fetchone()


def find_user_safe(conn, user_id):
    cur = conn.cursor()
    cur.execute("SELECT id, name FROM users WHERE id = ?", (user_id,))
    return cur.fetchone()


def legacy_hash(password):
    return hashlib.md5(password.encode()).hexdigest()


def report(conn, order_no):
    cur = conn.cursor()
    cur.execute("SELECT * FROM orders WHERE no = '" + order_no + "'")  # nosemgrep: techblog-sql-string-build
    return cur.fetchall()
```

이 코드를 잡는 규칙 파일은 YAML로 씁니다. 각 규칙에는 고유 `id`, 대상 `languages`, 심각도 `severity`(INFO, WARNING, ERROR 중 하나), 사람에게 보여 줄 `message`, 그리고 패턴이 들어갑니다. `metadata` 에는 CWE(Common Weakness Enumeration, 소프트웨어 약점 번호 체계)나 OWASP 분류 같은 부가 정보를 적어 두면 보고서를 읽는 사람이 위험의 성격을 바로 알 수 있습니다.

```yaml
# rules/techblog.yml
rules:
  - id: techblog-sql-string-build
    languages: [python]
    severity: ERROR
    message: >-
      SQL 문자열을 f-string, 문자열 연결, format으로 만들고 있습니다.
      바인드 변수(?, %s 등)를 사용해 값을 SQL 구문과 분리하세요.
    metadata:
      cwe: "CWE-89: SQL Injection"
      owasp: "A03:2021 Injection"
    pattern-either:
      - pattern: $CUR.execute(f"...{$X}...")
      - pattern: $CUR.execute("..." + $X)
      - pattern: $CUR.execute("...".format(...))
  - id: techblog-weak-hash-md5
    languages: [python]
    severity: WARNING
    message: MD5는 암호학적으로 취약합니다. 비밀번호에는 전용 해시(argon2, bcrypt 등)를 검토하세요.
    pattern: hashlib.md5(...)
```

실행은 규칙 파일과 검사 대상 경로를 지정하는 것으로 충분합니다. 아래는 제가 위 두 파일을 만들어 실행한 출력에서 핵심 부분만 옮긴 것입니다. 두 줄이 발견되었고, 바인드 변수를 쓴 `find_user_safe` 와 `nosemgrep` 로 표시한 `report` 는 보고되지 않았습니다. 출력의 규칙 이름 앞에 `rules.` 가 붙은 것은 규칙 파일이 있는 디렉터리 이름이 규칙 ID 앞에 붙기 때문이며, 실행 위치에 따라 달라질 수 있습니다.

```bash
semgrep --config rules/techblog.yml --metrics off --disable-version-check src/
```

```text
 2 Code Findings

    src/app.py
   >> rules.techblog-sql-string-build
          SQL 문자열을 f-string, 문자열 연결, format으로 만들고 있습니다. ...
            7┆ cur.execute(f"SELECT id, name FROM users WHERE id = {user_id}")

    > rules.techblog-weak-hash-md5
          MD5는 암호학적으로 취약합니다. 비밀번호에는 전용 해시(argon2, bcrypt 등)를 검토하세요.
           18┆ return hashlib.md5(password.encode()).hexdigest()

 Scan Summary
 Findings: 2 (2 blocking)
 Rules run: 2
 Targets scanned: 1
```

여기서 중요한 관찰이 하나 있습니다. 이 출력에서는 심각도가 WARNING인 MD5 규칙도 `blocking` 으로 집계되었습니다. 제가 확인한 이 버전의 CLI에서는 규칙을 로컬 파일로 지정해 실행하면 심각도와 무관하게 모든 발견 사항이 차단 대상으로 취급되었으므로, "WARNING이니까 CI를 막지 않겠지"라고 가정하면 안 됩니다. 어떤 발견 사항을 CI에서 막을지는 뒤의 「보고서 형식과 CI 게이트」 절에서 다루는 것처럼 심각도 필터 옵션이나 규칙 분리로 직접 설계해야 합니다. 이는 제가 쓴 버전과 설정에서의 관찰이므로 팀에서 쓰는 버전에서 반드시 직접 확인하기 바랍니다.

## 패턴 문법: 메타변수와 말줄임표

앞의 규칙에서 `$CUR` 와 `$X`, `...` 가 반복해서 나왔습니다. 이것이 Semgrep 패턴 문법의 핵심 두 가지입니다. 앞서 기반 기술에서 본 구문 트리의 개념으로 풀어 보면, 패턴도 코드처럼 구문 트리로 해석되고, 그 트리의 일부를 "아무거나 들어와도 됨"으로 비워 둔 것이 메타변수와 말줄임표입니다.

| 문법 | 이름 | 뜻 | 예 |
|---|---|---|---|
| `$X`, `$CUR` | 메타변수 | 어떤 식·변수·이름이든 하나와 일치하고 이름을 붙여 재사용 | `$CUR.execute(...)` 는 `cur.execute`, `db.execute` 모두 일치 |
| `...` | 말줄임표 | 인자·문장·문자열 내용 등이 0개 이상 무엇이든 일치 | `hashlib.md5(...)` 는 인자 개수와 무관 |
| `"..."` | 문자열 말줄임표 | 어떤 문자열 리터럴과도 일치 | `$CUR.execute("..." + $X)` |
| `f"...{$X}..."` | f-string 패턴 | 값을 끼워 넣은 f-string과 일치 | 위험한 쿼리 작성 |

같은 메타변수를 한 패턴 안에서 두 번 쓰면 두 자리에 같은 값이 와야 일치합니다. 예를 들어 `$A == $A` 는 좌우가 같은 식인 비교(자기 자신과의 비교 같은 버그 후보)만 찾습니다. 이 성질을 이용하면 "같은 변수를 열었다가 닫지 않음" 같은 규칙도 표현할 수 있습니다. 다만 처음에는 단순한 패턴부터 시작해서 실제 코드에 돌려 보며 넓히는 편이 안전합니다.

패턴이 구조로 대응하는지 눈으로 확인하는 가장 쉬운 방법은 작은 예제 파일을 만들어 돌려 보는 것입니다. 아래처럼 한 줄짜리 패턴을 명령행에 바로 쓰는 방식은 규칙 파일을 만들기 전에 패턴을 다듬을 때 편합니다.

```bash
# 규칙 파일 없이 패턴만으로 빠르게 시험
semgrep --lang python --pattern 'hashlib.md5(...)' --metrics off --disable-version-check src/

# 이름만 바꾼 변형도 구조가 같으면 일치하는지 확인
echo 'import hashlib as h; h.md5(b"x")' > /tmp/alias.py
semgrep --lang python --pattern 'hashlib.md5(...)' --metrics off --disable-version-check /tmp/alias.py
```

두 번째 예처럼 모듈을 별칭(`h`)으로 가져오면 호출 모양이 `h.md5` 로 달라집니다. Semgrep은 `import` 별칭을 일부 해석해 주는 기능이 있지만 언어와 경우에 따라 동작이 다르므로, 별칭이 흔한 코드베이스에서는 규칙이 미탐을 낼 수 있다는 점을 알고 실제 코드로 확인해야 합니다. 이처럼 "패턴이 내 코드 스타일을 얼마나 포괄하는가"는 규칙을 만든 사람이 책임지고 확인할 부분입니다.

## 조건 조합: pattern-either, pattern-not, pattern-inside

실제 위험은 한 패턴으로 표현하기 어려운 경우가 많습니다. Semgrep은 여러 패턴을 논리 조건으로 조합하는 연산자를 제공합니다. 앞의 SQL 규칙에서 쓴 `pattern-either` 가 "여러 모양 중 하나라도 일치하면"이라는 OR 조건입니다. 반대로 `patterns` 는 안에 나열한 조건이 모두 만족해야 하는 AND 조건이고, 그 안에서 `pattern-not` 으로 제외할 모양을, `pattern-inside` 로 특정 범위 안에 있을 때만 찾도록 지정할 수 있습니다.

| 연산자 | 논리 | 쓰임 |
|---|---|---|
| `pattern` | 단일 패턴 | 가장 단순한 규칙 |
| `pattern-either` | OR | 같은 위험의 여러 표현을 한 규칙으로 묶기 |
| `patterns` | AND | 여러 조건을 모두 만족할 때만 보고 |
| `pattern-not` | NOT | 안전하다고 알려진 모양을 제외해 오탐 줄이기 |
| `pattern-inside` | 범위 조건 | 특정 함수·클래스·블록 안에서만 일치 |
| `metavariable-regex` | 메타변수 값 조건 | 메타변수에 잡힌 이름이 정규식과 맞을 때만 일치 |

예를 들어 "로그에 비밀번호 변수를 남기지 말라"는 규칙을 만든다고 합시다. 로그 호출은 많지만 인자에 `password` 가 들어간 경우만 문제입니다. 이때 `metavariable-regex` 로 메타변수에 잡힌 변수 이름이 `password`·`secret`·`token` 을 포함하는지 검사하면 오탐을 크게 줄일 수 있습니다.

```yaml
rules:
  - id: techblog-log-secret-variable
    languages: [python]
    severity: WARNING
    message: 비밀번호·토큰으로 보이는 변수를 로그에 남기고 있습니다. 마스킹하거나 제거하세요.
    patterns:
      - pattern: logging.$LEVEL(..., $VAR, ...)
      - metavariable-regex:
          metavariable: $VAR
          regex: '(?i).*(password|passwd|secret|token).*'
```

이런 이름 기반 규칙은 `token_count` 처럼 비밀과 무관한 변수까지 잡을 수 있습니다. 정규식 조건을 너무 넓게 쓰면 오탐이 늘고, 너무 좁게 쓰면 미탐이 늘므로 실제 저장소에서 한 번 돌려 결과를 눈으로 확인한 뒤 다듬는 과정이 필요합니다. 또한 `pattern-not` 으로 "이미 마스킹 함수를 거친 값"처럼 안전한 모양을 빼 주는 것이 규칙을 오래 쓸 수 있게 하는 핵심 습관입니다.

## 테인트 모드: 입력에서 위험 함수까지

한 줄 안의 모양만으로는 "입력값이 변수를 거쳐 위험한 함수에 닿는다"는 사실을 표현하기 어렵습니다. 앞서 기반 기술에서 본 데이터 흐름과 테인트 개념을 규칙으로 옮기면 `mode: taint` 규칙이 되고, 소스(`pattern-sources`)·새니타이저(`pattern-sanitizers`)·싱크(`pattern-sinks`) 세 부분으로 구성됩니다. 아래는 플라스크(Flask, 파이썬 웹 프레임워크)의 요청 파라미터가 `int()` 로 정수 변환되지 않은 채 SQL 실행 함수로 흘러가면 보고하는 규칙입니다.

```yaml
# rules/taint.yml
rules:
  - id: techblog-flask-param-to-sql
    mode: taint
    languages: [python]
    severity: ERROR
    message: 요청 파라미터가 검증 없이 SQL 실행 함수로 흘러갑니다.
    pattern-sources:
      - pattern: flask.request.args.get(...)
    pattern-sanitizers:
      - pattern: int(...)
    pattern-sinks:
      - pattern: $CUR.execute($Q, ...)
```

이 규칙을 두 함수에 돌려 보았습니다. `h1` 은 파라미터를 문자열 그대로 이어 붙여 `q` 를 만든 뒤 `execute(q)` 에 넘기고, `h2` 는 `int()` 로 변환한 뒤 사용합니다. 테인트 분석은 `uid` 에서 `q` 로 오염이 전파되는 것을 따라가므로 한 줄에 `execute` 와 `args.get` 이 함께 있지 않아도 `h1` 의 `cur.execute(q)` 를 보고했고, 새니타이저를 거친 `h2` 는 보고하지 않았습니다.

```python
# src/web.py
import flask

def h1(cur):
    uid = flask.request.args.get("id")
    q = "SELECT * FROM users WHERE id = " + uid
    cur.execute(q)          # 보고됨: 오염된 값이 싱크에 도달

def h2(cur):
    uid = int(flask.request.args.get("id"))
    q = "SELECT * FROM users WHERE id = " + str(uid)
    cur.execute(q)          # 보고되지 않음: int()가 새니타이저
```

테인트 규칙이 강력한 만큼 한계도 분명합니다. 새니타이저로 `int(...)` 를 지정한 것은 이 예에서 "숫자 파라미터"이기 때문에 타당한 선택이지만, 문자열 파라미터에 같은 새니타이저를 적용하면 의미가 없습니다. 새니타이저를 너무 느슨하게 지정하면 실제로는 위험한 값을 "안전"으로 처리해 미탐이 생기고, 너무 좁게 지정하면 검증된 값까지 보고해 오탐이 늘어납니다. 또 제가 사용한 무료 CLI의 분석은 기본적으로 한 파일 안의 흐름을 주로 추적하므로, 파일과 모듈을 넘나드는 흐름은 제품의 유료 기능이나 다른 도구의 영역일 수 있습니다. 어느 범위까지 추적하는지는 사용하는 버전의 공식 문서로 확인해야 합니다.

## 규칙 테스트: 규칙도 코드다

규칙을 한 번 쓰고 끝내면 시간이 지나 누군가 패턴을 "조금만 고쳤을" 때 탐지가 깨져도 알아채기 어렵습니다. 그래서 규칙에도 테스트를 둡니다. Semgrep은 규칙 파일과 같은 이름의 테스트 대상 코드 파일에 **주석 표시** 를 달아 "이 줄은 규칙이 반드시 잡아야 한다(`ruleid:`)", "이 줄은 잡으면 안 된다(`ok:`)"를 선언하는 방식을 지원합니다. 표시 바로 다음 줄이 검사 대상입니다. 앞에서 기반 기술에서 본 오탐과 미탐을 측정 가능한 형태로 고정하는 장치라고 볼 수 있습니다.

```python
# rules/techblog.py  (규칙 파일 techblog.yml과 같은 이름, 같은 디렉터리)
import hashlib

def a(cur, x):
    # ruleid: techblog-weak-hash-md5
    hashlib.md5(x)
    # ok: techblog-weak-hash-md5
    hashlib.sha256(x)

    # ruleid: techblog-sql-string-build
    cur.execute(f"SELECT * FROM t WHERE id = {x}")
    # ruleid: techblog-sql-string-build
    cur.execute("SELECT * FROM t WHERE id = " + x)
    # ruleid: techblog-sql-string-build
    cur.execute("SELECT * FROM t WHERE id = {}".format(x))
    # ok: techblog-sql-string-build
    cur.execute("SELECT * FROM t WHERE id = ?", (x,))
```

```bash
cd rules && semgrep --test . --metrics off --disable-version-check
```

```text
2/2: All tests passed
No tests for fixes found.
```

제가 위 파일로 실행했을 때 두 규칙 모두 통과했습니다. 한 가지 실행상의 주의가 있었는데, 규칙 디렉터리와 테스트 디렉터리를 서로 다른 경로로 나눠 `--config` 에 규칙 파일을, 별도 인자로 테스트 폴더를 넘겼더니 제가 쓴 버전에서 내부 오류가 났고, 규칙 파일과 테스트 파일을 같은 디렉터리에 두고 `--test .` 로 실행하자 정상 동작했습니다. 이런 도구 사용상의 세부는 버전에 따라 다를 수 있으므로, 팀 저장소에서는 규칙 디렉터리 구조를 하나로 정해 CI에서 같은 방식으로 돌리는 것이 좋습니다. 규칙 변경 풀 리퀘스트에서는 이 테스트를 먼저 통과해야 병합하도록 하면 규칙이 조용히 약해지는 일을 막을 수 있습니다.

## 오탐 관리: nosemgrep, 제외, 기준선

도입 초기 가장 큰 장벽은 기존 코드에 쌓여 있는 발견 사항입니다. 처음 돌렸을 때 수백 건이 나오면 개발자는 도구를 신뢰하지 않게 됩니다. 앞서 기반 기술에서 본 대로 오탐과 미탐은 피할 수 없으므로, 처리 방법을 정해 두어야 합니다. 대표적인 도구는 세 가지입니다.

| 방법 | 방식 | 장점 | 주의점 |
|---|---|---|---|
| `nosemgrep` 주석 | 해당 줄에 `# nosemgrep: 규칙ID` 를 달아 한 건만 무시 | 위치와 사유를 코드에 남김 | 규칙 ID를 반드시 지정하고 사유를 함께 적지 않으면 남발됨 |
| `.semgrepignore` | 경로 패턴으로 파일·폴더를 검사에서 제외 | 테스트 코드·생성 코드·외부 라이브러리 제외에 적합 | 제외한 경로의 위험은 점검되지 않음 |
| 기준선 비교(`--baseline-commit`) | 지정한 커밋 이후 새로 생긴 발견만 보고 | 기존 부채에 막히지 않고 신규 유입 차단 | 기존 발견은 사라지지 않으므로 별도 정리 계획 필요 |

`nosemgrep` 은 편리하지만 가장 쉽게 남용되는 수단입니다. 규칙 ID를 지정하지 않은 전체 무시 주석은 이후 추가되는 다른 규칙까지 가려 버리므로 사용하지 않는 것이 좋고, 주석에 왜 안전한지(예: "입력은 내부 열거형 상수이며 사용자 입력이 아님")를 한 줄로 남겨야 나중에 검토할 수 있습니다. 또한 무시 주석의 수를 정기적으로 세어 늘어나는 추세를 점검하면 오탐이 많은 규칙을 골라 고치는 단서가 됩니다.

```bash
# 사유를 포함한 nosemgrep 예 (규칙 ID 지정 필수)
# cur.execute("SELECT * FROM orders WHERE no = '" + order_no + "'")  # nosemgrep: techblog-sql-string-build -- order_no는 서버가 생성한 숫자 키

# 검사 제외 목록
cat > .semgrepignore <<'EOF'
tests/
node_modules/
vendor/
*_generated.py
EOF

# 기준선 비교: main 기준으로 이번 브랜치에서 새로 생긴 발견만 보고
git fetch origin main
semgrep --config rules/ --metrics off --disable-version-check --baseline-commit origin/main --error src/
```

기준선 비교는 "깨끗한 상태를 이어 가는" 전략이어서 도입 비용이 낮습니다. 다만 이 방식은 비교 기준 커밋이 저장소 이력에 있어야 하므로, CI에서 얕은 복제(shallow clone, 이력을 일부만 가져오는 복제)를 쓰면 기준 커밋을 찾지 못해 실패할 수 있습니다. 이력 깊이를 충분히 가져오도록 체크아웃 설정을 맞춰야 하고, 기준선과 관계없이 오래된 위험도 일정 기간 안에 정리하는 계획을 별도로 세워 두어야 합니다.

## 보고서 형식과 CI 게이트

사람이 터미널에서 읽는 출력과 도구가 읽는 출력은 형식이 달라야 합니다. Semgrep은 `--json` 과 `--sarif` 같은 출력 옵션을 제공하고, `-o` 로 파일에 저장할 수 있습니다. 앞서 기반 기술에서 본 SARIF 표준 형식을 쓰면 코드 호스팅 서비스의 코드 스캔 화면이나 보안 대시보드가 결과를 읽어 풀 리퀘스트의 해당 줄에 표시할 수 있습니다. 제가 위 예제로 SARIF를 만들어 확인한 결과 버전 필드는 `2.1.0` 이었고, 실행 결과 배열(`runs[0].results`)에 규칙 ID와 위치가 담긴 두 건이 있었습니다.

```bash
semgrep --config rules/techblog.yml --metrics off --disable-version-check \
  --sarif -o semgrep.sarif src/

python3 - <<'EOF'
import json
d = json.load(open("semgrep.sarif"))
print(d["version"], len(d["runs"][0]["results"]), d["runs"][0]["results"][0]["ruleId"])
EOF
# 2.1.0 2 rules.techblog-sql-string-build
```

CI 게이트의 핵심은 종료 코드입니다. 기본 실행은 발견 사항이 있어도 스캔이 "성공적으로 완료"되면 종료 코드 0을 돌려줍니다. 발견이 있을 때 실패시키려면 `--error` 옵션을 붙입니다. 제가 앞의 예제에 `--error` 를 붙여 실행했을 때 종료 코드는 1이었고, 붙이지 않았을 때는 0이었습니다. 이를 확인하지 않고 CI를 구성하면 "스캔은 돌고 있는데 아무것도 막지 않는" 형식적인 게이트가 만들어집니다.

```bash
# 종료 코드 확인 (직접 확인한 동작)
semgrep --config rules/techblog.yml --metrics off --disable-version-check --quiet src/ >/dev/null; echo "no --error: $?"
semgrep --config rules/techblog.yml --metrics off --disable-version-check --quiet --error src/ >/dev/null; echo "--error: $?"
# no --error: 0
# --error: 1
```

아래는 풀 리퀘스트마다 도커 이미지로 Semgrep을 실행하고, 발견 시 실패시키며, SARIF 파일을 산출물로 남기는 GitHub Actions 워크플로의 구조 예시입니다. 실제 적용 전에는 이미지 태그를 고정하고, 저장소의 규칙 경로와 보호 브랜치 설정에 맞춰 조정해야 합니다.

```yaml
# .github/workflows/semgrep.yml (구조 예시, 직접 실행해 본 파이프라인은 아님)
name: semgrep
on:
  pull_request:
jobs:
  sast:
    runs-on: ubuntu-latest
    container:
      image: semgrep/semgrep:1.187.0
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0          # 기준선 비교를 위해 이력을 충분히 가져옴
      - name: Semgrep scan
        run: |
          git config --global --add safe.directory "$PWD"
          semgrep --config rules/ --metrics off --disable-version-check \
            --baseline-commit origin/main --error \
            --sarif -o semgrep.sarif .
      - uses: actions/upload-artifact@v4
        if: always()
        with:
          name: semgrep-sarif
          path: semgrep.sarif
```

게이트의 엄격도는 단계적으로 올리는 것이 좋습니다. 처음에는 `--error` 없이 보고서만 남겨 발견 건수와 오탐 후보를 관찰하고, 다음에는 신규 코드에 한해 기준선 비교로 ERROR 심각도만 막으며, 규칙이 안정화되면 범위를 넓힙니다. 심각도별로 규칙 디렉터리를 나누어 "차단용 규칙"과 "참고용 규칙"을 서로 다른 단계로 실행하는 방식도 있습니다. 앞에서 관찰한 것처럼 로컬 규칙 파일 실행에서는 WARNING도 차단 대상으로 집계될 수 있으므로, 참고용 규칙은 별도 단계에서 `--error` 없이 돌려 결과만 남기는 구성이 예측하기 쉽습니다.

## 도입 순서와 운영 기준

앞서 기반 기술에서 본 오탐·미탐의 균형 때문에, 규칙을 처음부터 많이 만들면 유지 비용이 폭증합니다. 현실적인 도입 순서는 다음과 같습니다. 첫째, 팀의 기술 스택에서 반복해서 발생하는 위험 한두 가지(SQL 문자열 조합, 하드코딩된 비밀, 약한 해시, 위험한 역직렬화 등)를 고릅니다. 둘째, 해당 위험의 안전한 형태와 위험한 형태 예제를 모아 규칙 테스트 파일을 먼저 만듭니다. 셋째, 규칙을 작성해 테스트가 통과하도록 다듬은 뒤 실제 저장소에서 보고서 전용 모드로 돌려 오탐을 확인합니다. 넷째, 기준선 비교로 신규 코드부터 차단합니다. 다섯째, 규칙 소유자와 검토 주기를 정합니다.

운영에서는 몇 가지 기준을 두는 편이 좋습니다.

- 규칙 파일은 저장소에서 코드처럼 버전 관리하고, 변경은 풀 리퀘스트와 규칙 테스트 통과를 거치게 합니다.
- Semgrep 버전을 고정하고 올릴 때는 같은 코드에 대한 결과 차이를 먼저 비교합니다.
- 외부 공개 규칙 모음을 가져다 쓸 때는 규칙의 사용 조건(라이선스)과 업데이트 방식을 확인하고, 반입 전에 내용을 검토합니다. 가져온 규칙은 자체 테스트를 붙여 오탐 성향을 파악합니다.
- 발견 사항의 처리 기한과 담당자를 정합니다. 보고만 하고 처리하지 않으면 도구는 소음이 됩니다.
- `nosemgrep` 개수, 규칙별 오탐 처리 비율, 신규 발견 수를 정기적으로 확인해 규칙을 개선합니다.

## 업무 예시: 결제 모듈 리팩터링 전 SQL 작성 방식 점검

다음은 가상의 상황입니다(앞서 기반 기술에서 본 SQL 인젝션과 바인드 변수, 기준선 비교를 적용한 예입니다). 주문·결제 시스템의 파이썬 백엔드에서 여러 개발자가 오랫동안 코드를 추가해 왔고, 쿼리를 작성하는 방식이 f-string, 문자열 연결, 바인드 변수로 섞여 있다고 합시다. 릴리스 전에 신규 코드에서만큼은 문자열 조합 방식을 막고 싶습니다. 이 사례는 설명을 위한 가정이며 실제 성과를 주장하는 것이 아닙니다.

먼저 위의 `techblog-sql-string-build` 규칙과 테스트 파일을 저장소에 추가하고, 기존 코드에는 보고서 전용 모드로 실행해 결과 건수를 파악합니다. 건수가 많다면 한 번에 고치려 하지 않고 결제·정산처럼 영향이 큰 모듈부터 우선순위를 정해 정리 일정을 잡습니다. 그와 별도로 CI에는 기준선 비교와 `--error` 를 걸어 신규로 추가되는 문자열 조합 쿼리는 병합 전에 막습니다. 어떤 줄이 정말 안전한 상수 조합이라면 사유를 적은 `nosemgrep` 로 남기고, 리뷰어는 그 사유가 타당한지 확인합니다. 이렇게 하면 기존 부채를 숨기지 않으면서 새로운 부채가 쌓이는 속도를 0에 가깝게 만드는 것이 목표가 됩니다.

## 한계와 적용 기준 Q&A

### Q. Semgrep이 OWASP Top 10을 모두 찾아 주나요?

A. 아닙니다. 소스에 위험한 호출 형태로 드러나는 항목(인젝션, 약한 암호 사용, 하드코딩된 비밀 등)은 규칙으로 잘 표현되지만, 접근 통제 실패처럼 "누가 무엇을 해도 되는가"라는 업무 규칙에 달린 항목은 코드 패턴만으로 판단하기 어렵습니다. 도구가 어떤 범주를 얼마나 덮는지는 사용하는 규칙에 달려 있으므로 "도구를 쓴다"가 아니라 "어떤 규칙으로 어떤 위험을 점검한다"를 문서로 남기는 것이 좋습니다.

### Q. 공개된 규칙 모음을 그대로 쓰면 되지 않나요?

A. 시작점으로는 유용하지만 그대로 CI 차단에 쓰면 우리 코드 스타일과 맞지 않아 오탐이 많을 수 있습니다. 규칙의 출처와 사용 조건을 확인하고, 우리 저장소에 돌려 결과를 검토한 뒤, 차단용과 참고용으로 나누어 적용하는 것이 안전합니다. 프레임워크를 직접 감싼 사내 공통 함수를 쓰는 경우에는 그 함수를 소스·싱크·새니타이저로 알려 주는 자체 규칙이 정확도를 크게 좌우합니다.

### Q. 오탐이 많아서 개발자가 무시하기 시작하면 어떻게 하나요?

A. 도구 자체보다 규칙 운영의 문제일 가능성이 큽니다. 오탐이 많은 규칙을 찾아 `pattern-not` 으로 안전한 형태를 제외하거나, 차단에서 빼서 참고용으로 내리거나, 규칙을 삭제하는 것이 낫습니다. 신뢰를 잃은 규칙을 남겨 두면 정말 중요한 규칙의 발견 사항까지 무시되는 부작용이 생깁니다. 규칙마다 담당자를 두고 오탐 신고를 받는 통로를 만들면 개선이 쉬워집니다.

### Q. 분석 시간이 오래 걸리면요?

A. 풀 리퀘스트에서는 기준선 비교로 변경된 부분 위주로 돌리고, 전체 저장소 스캔은 야간 정기 실행으로 분리하는 방식이 일반적입니다. 생성 코드, 의존 라이브러리, 대용량 데이터 파일은 `.semgrepignore` 로 제외해 불필요한 파싱을 줄입니다. 규칙 수가 많다면 언어별로 나누어 병렬 실행하는 것도 방법입니다. 구체적인 소요 시간은 저장소 규모와 규칙에 따라 크게 달라지므로 우리 저장소에서 직접 측정해 판단해야 합니다.

### Q. 정적 분석 결과를 어떻게 추적하고 보관하나요?

A. SARIF나 JSON 결과를 빌드 산출물로 남기고, 코드 호스팅 서비스의 코드 스캔 기능이나 보안 대시보드에 올려 발견 사항의 상태(신규, 처리 중, 오탐 처리, 해결)를 관리하는 방식이 일반적입니다. 도구에 따라 같은 발견 사항을 줄 번호가 바뀌어도 같은 것으로 식별하는 지문(fingerprint) 기능이 있으므로, 도입하는 시스템에서 이 기능이 어떻게 동작하는지 확인해야 합니다.

### Q. 코드 리뷰를 대체할 수 있나요?

A. 대체가 아니라 앞 단계에서 반복 작업을 덜어 주는 보완입니다. 사람이 매번 "또 문자열 조합 쿼리네요"라고 지적하는 일은 도구에 맡기고, 리뷰어는 도구가 볼 수 없는 권한 설계와 업무 로직에 집중하는 분업이 효과적입니다.

## 마무리

Semgrep 같은 SAST 도구의 가치는 "코드를 구조로 이해하는 규칙을, 코드를 쓰는 사람 가까이에서 싸게 반복 실행"하는 데 있습니다. 구문 트리, 메타변수 패턴, 테인트 규칙, 규칙 테스트, 오탐 관리, 종료 코드 게이트를 차례로 갖추면 처음에는 작게, 점차 넓게 품질 관문을 확장할 수 있습니다. 다만 규칙이 없는 위험은 보고되지 않고, 소스에 보이지 않는 위험은 다른 점검 방식의 몫이라는 점을 잊지 말고, 규칙을 코드처럼 테스트하고 관리하는 습관으로 신뢰를 쌓아 가는 것이 핵심입니다.

<h3 class="references-heading">참고 자료</h3>

- [Semgrep 공식 문서](https://semgrep.dev/docs/)
- [Semgrep 규칙 구문(Rule syntax)](https://semgrep.dev/docs/writing-rules/rule-syntax)
- [Semgrep 패턴 구문(Pattern syntax)](https://semgrep.dev/docs/writing-rules/pattern-syntax)
- [Semgrep 규칙 테스트(Testing rules)](https://semgrep.dev/docs/writing-rules/testing-rules)
- [Semgrep 테인트 모드 개요](https://semgrep.dev/docs/writing-rules/data-flow/taint-mode/overview)
- [Semgrep CLI 레퍼런스](https://semgrep.dev/docs/cli-reference)
- [Semgrep 파일·폴더·코드 무시하기](https://semgrep.dev/docs/ignoring-files-folders-code)
- [OASIS SARIF 2.1.0 명세](https://docs.oasis-open.org/sarif/sarif/v2.1.0/sarif-v2.1.0.html)
- [OWASP Top 10:2021](https://owasp.org/Top10/)
- [OWASP Source Code Analysis Tools](https://owasp.org/www-community/Source_Code_Analysis_Tools)
- [CWE-89: SQL Injection](https://cwe.mitre.org/data/definitions/89.html)
