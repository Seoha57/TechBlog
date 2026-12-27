---
layout: post
title: "MySQL utf8mb4와 콜레이션 입문: 이모지 저장 오류 1366, 한글 깨짐, Illegal mix of collations 1267 해결하기"
categories: [DBA]
tags: [dba, mysql, utf8mb4, utf8mb3, character-set, collation, emoji, mojibake, error-1366, error-1267, unicode, index]
description: "MySQL에서 이모지를 저장할 때 나는 Incorrect string value(1366), 한글이 물음표나 í•œ처럼 깨지는 현상, Illegal mix of collations(1267)의 원인을 구간별로 찾는 방법을 정리합니다. utf8mb3와 utf8mb4의 차이, 깨진 글자를 복구할 수 있는 경우와 없는 경우, 콜레이션마다 달라지는 같은 글자 판정, 인덱스를 못 쓰는 조인, 안전한 전환 절차를 MySQL 8.0과 8.4의 실제 실행 결과로 비교합니다."
---

## 먼저 답하기

### Q. 이모지가 든 글을 저장하면 `Incorrect string value: '\xF0\x9F...'` 오류가 납니다. 왜 그런가요?

글자가 지나가는 길 어딘가가 한 글자에 3바이트까지만 허용하는 `utf8mb3`이기 때문입니다. 이모지는 대부분 4바이트입니다. MySQL에서 `utf8`이라는 이름은 온전한 UTF-8이 아니라 `utf8mb3`의 별칭입니다. **컬럼과 연결을 둘 다 `utf8mb4`로 맞춰야** 해결됩니다. 컬럼만 바꾸고 접속 설정을 `utf8`로 두면 똑같은 1366 오류가 납니다.

### Q. 한글이 `??`나 `í•œê¸€`로 보입니다. 되살릴 수 있나요?

`SELECT HEX(컬럼)`부터 보세요. 값이 `3F3F`라면 물음표 자체가 저장된 것이라 백업 없이는 복구할 수 없습니다. `C3ADE280A2...`처럼 길게 나오면 글자가 두 번 변환된 것이라 되돌릴 수 있는 경우가 많습니다. `ED959C`처럼 정상적인 UTF-8 값이고 컬럼도 `utf8mb4`라면 데이터는 멀쩡하고 조회하는 쪽 설정만 틀린 것입니다.

### Q. `Illegal mix of collations`는 무엇이고, 어떻게 고치나요?

비교하려는 두 컬럼의 콜레이션(글자 비교 규칙)이 달라서, MySQL이 어느 규칙을 쓸지 정하지 못했다는 뜻입니다. 급하면 한쪽에 `COLLATE`를 붙여 넘길 수 있습니다. 이때 **인덱스로 찾으려는 컬럼이 아니라 반대편에** 붙여야 합니다. 이 글의 실습에서는 붙이는 위치만 바꿨는데 읽은 행이 1개와 50,000개로 갈렸습니다. 근본 해결은 두 컬럼의 콜레이션을 통일하는 것입니다.

### Q. 실행 결과는 직접 돌려 본 것인가요?

네. Ubuntu 24.04 샌드박스에서 MySQL 8.0.46과 8.4.6을 기본 설정으로 띄우고 같은 스크립트를 실행했습니다. 오류와 비교 결과는 두 버전이 같았고, 실행 계획의 비용과 시간은 8.4.6의 값을 실었습니다. 긴 줄은 읽기 쉽게 나눴고 생략한 부분은 `...`로 표시했습니다. 혼자 쓰는 작은 환경이므로 시간 수치는 운영 성능의 근거로 삼지 마세요.

## 먼저 알아둘 기반 기술

글자 문제는 "바이트", "연결", "비교 규칙", "인덱스"가 겹쳐서 나타납니다. 가장 아래의 바이트부터 차례로 쌓아 보겠습니다.

### 코드 포인트와 UTF-8 바이트

유니코드(Unicode)는 세계의 글자에 번호를 붙인 표준이고, 그 번호를 코드 포인트(code point)라고 합니다. UTF-8(Unicode Transformation Format, 8-bit)은 그 번호를 1~4바이트로 적는 방법입니다. 번호가 `U+FFFF` 이하인 구역을 기본 다국어 평면(BMP, Basic Multilingual Plane)이라 하고, 여기 속한 글자는 3바이트 안에 들어갑니다. 그보다 큰 번호는 보충 문자(supplementary character)라고 하며 4바이트가 필요합니다. MySQL에서 직접 재 보면 이렇습니다.

```text
+------+----+-----+----------+
| s    | ch | by_ | HEX(s)   |
+------+----+-----+----------+
| A    |  1 |   1 | 41       |
| é    |  1 |   2 | C3A9     |
| 한   |  1 |   3 | ED959C   |
| 👍   |  1 |   4 | F09F918D |
+------+----+-----+----------+
```

`ch`는 `CHAR_LENGTH()`가 센 글자 수, `by_`는 `LENGTH()`가 센 바이트 수입니다. 한글은 3바이트여서 `utf8mb3`에서도 잘 저장됩니다. 그래서 문제가 오래 숨어 있다가 이모지가 처음 들어온 날 드러납니다. 이 개념은 아래 「utf8이라는 이름의 함정」 절에서 1366 오류의 원인으로, 「이미 깨진 글자를 되살릴 수 있을까」 절에서 `HEX()` 값을 읽는 기준으로 쓰입니다.

### 문자 집합과 콜레이션

문자 집합(character set)은 어떤 글자를 어떤 바이트로 저장할지 정한 규칙입니다. 콜레이션(collation)은 그 글자들을 비교하고 줄 세우는 규칙입니다. 문자 집합이 "사전에 실린 글자 목록"이라면 콜레이션은 "사전의 배열 순서와, 무엇을 같은 표제어로 볼지에 대한 약속"입니다. 문자 집합 하나에 콜레이션이 여러 개 있을 수 있고, `utf8mb4`에는 이번 환경에서 89개가 있었습니다.

MySQL은 이 두 가지를 서버, 데이터베이스, 테이블, 컬럼 단위로 지정합니다. 위 단계는 새로 만들 때 물려줄 기본값일 뿐이고, 실제 저장과 비교에는 컬럼의 값이 쓰입니다. 이 구분을 모르면 "서버 설정을 `utf8mb4`로 바꿨는데 왜 그대로인가"를 이해할 수 없습니다. 이 개념은 「Illegal mix of collations가 나는 조건」 절에서 충돌하는 주체로, 「utf8mb4로 전환하는 절차」 절에서 바꿔야 할 단위로 쓰입니다.

### 가중치와 비교 수준

콜레이션은 바이트를 바로 비교하지 않고, 글자마다 정해진 숫자인 가중치(weight)로 바꿔 비교합니다. 가중치가 같으면 다른 글자라도 같은 값이 됩니다. 유니코드 정렬 알고리즘(UCA, Unicode Collation Algorithm)은 이 비교를 단계로 나눕니다. 1단계는 기본 글자, 2단계는 악센트, 3단계는 대소문자 같은 변형입니다. 이름 끝의 `_ai`는 악센트를 무시한다(accent-insensitive), `_as`는 구분한다(accent-sensitive), `_ci`는 대소문자를 무시한다(case-insensitive), `_cs`는 구분한다(case-sensitive)는 뜻입니다.

출석부에서 `Kim`과 `KIM`을 같은 사람으로 볼지 정하는 일과 비슷합니다. 1단계만 보면 같고 3단계까지 보면 다릅니다. 이 개념을 모르면 서로 다른 이모지가 `=`로 같다고 나오는 결과가 버그처럼 보입니다. 이 개념은 「콜레이션이 바뀌면 같은 글자도 바뀐다」 절에서 비교표를 읽는 열쇠로 쓰이고, 「업무 예시: 이모지 반응이 전부 하나로 집계될 때」 절에서 원인이 됩니다.

### 연결과 세션 변수

애플리케이션은 MySQL에 접속할 때 어떤 문자 집합으로 대화할지 알립니다. 서버는 이를 받아 세션 변수(현재 연결에만 적용되는 설정) 세 개를 채웁니다. `character_set_client`는 "클라이언트가 보낸 문장을 이 문자 집합으로 읽겠다", `character_set_connection`은 "읽은 문장을 이 문자 집합으로 바꾸겠다", `character_set_results`는 "결과를 이 문자 집합으로 돌려주겠다"는 뜻입니다. `SET NAMES utf8mb4` 한 줄이 셋을 한꺼번에 바꿉니다.

통역사에게 "저는 지금 한국어로 말합니다"라고 알려 주는 일과 같습니다. 실제로는 한국어로 말하면서 영어라고 알리면, 통역사는 소리를 영어 단어로 받아 적습니다. 서버는 받은 바이트만 보고 신고 내용이 틀렸는지 항상 알아챌 수는 없습니다. 이 개념은 「글자가 지나가는 네 구간을 확인하기」 절에서 점검할 대상으로 쓰입니다.

### 인덱스와 정렬 순서

인덱스(index)는 컬럼 값을 정렬해 둔 별도의 자료 구조입니다. MySQL의 기본 스토리지 엔진(데이터를 실제로 저장하고 읽는 부분)인 InnoDB는 B-tree 계열 구조를 씁니다. 정렬되어 있으므로 책의 색인처럼 절반씩 좁혀 찾을 수 있습니다. 그런데 문자열 인덱스의 "정렬"은 그 컬럼의 콜레이션 순서입니다. 다른 규칙으로 비교하라고 하면 그 정렬을 믿을 수 없습니다.

가나다순 색인만 있는 책에서 획수 순으로 찾으라는 요청을 받으면 처음부터 끝까지 넘겨야 하는 것과 같습니다. 또 인덱스 키에는 바이트 단위 상한이 있어서, 글자당 최대 바이트가 3에서 4로 늘면 인덱스에 넣을 수 있는 글자 수가 줄어듭니다. 이 개념은 「오류는 없는데 느려지는 조인」 절에서 전체 스캔의 이유로, 「utf8mb4로 전환하는 절차」 절에서 1071 오류의 이유로 쓰입니다.

### 엄격한 SQL 모드와 테이블 복사

SQL 모드(sql_mode)는 MySQL이 잘못된 값을 어떻게 다룰지 정하는 설정입니다. 기본값에 들어 있는 `STRICT_TRANS_TABLES`가 켜져 있으면 담을 수 없는 값은 오류로 거부합니다. 꺼져 있으면 값을 고쳐 넣고 경고만 남깁니다. 택배 주소가 틀렸을 때 접수를 거절하는 창구와, 적당히 고쳐서 보내는 창구의 차이입니다. 이 차이가 「utf8이라는 이름의 함정」 절에서 오류와 조용한 손상을 가릅니다.

테이블 구조를 바꾸는 `ALTER TABLE`에도 방식이 나뉩니다. `INPLACE`는 스토리지 엔진 안에서 처리하는 방식이고(작업에 따라 내부에서 테이블을 다시 만들기도 합니다), `COPY`는 서버가 새 테이블을 만들어 모든 행을 옮기는 방식입니다. `COPY` 동안에는 읽기만 되고 쓰기는 기다려야 합니다. 이 개념은 「utf8mb4로 전환하는 절차」 절에서 작업 시간을 잡는 기준으로 쓰입니다.

### 기반 개념 연결 지도

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
|---|---|---|
| 코드 포인트와 UTF-8 바이트 | utf8이라는 이름의 함정 | 이모지만 실패하는 이유 |
| 엄격한 SQL 모드와 테이블 복사 | utf8이라는 이름의 함정 | 오류로 막힐지 물음표로 저장될지 결정 |
| 연결과 세션 변수 | 글자가 지나가는 네 구간을 확인하기 | 컬럼 밖에서 깨지는 원인 |
| 코드 포인트와 UTF-8 바이트 | 이미 깨진 글자를 되살릴 수 있을까 | HEX 값으로 복구 가능성 판정 |
| 가중치와 비교 수준 | 콜레이션이 바뀌면 같은 글자도 바뀐다 | 같다고 판정되는 이유 |
| 문자 집합과 콜레이션 | Illegal mix of collations가 나는 조건 | 충돌하는 규칙의 주체 |
| 인덱스와 정렬 순서 | 오류는 없는데 느려지는 조인 | 인덱스를 못 쓰는 이유 |
| 문자 집합과 콜레이션 | utf8mb4로 전환하는 절차 | 기본값과 실제 컬럼 값의 구분 |
| 인덱스와 정렬 순서 | utf8mb4로 전환하는 절차 | 키 길이 제한과 중복 키 |
| 엄격한 SQL 모드와 테이블 복사 | utf8mb4로 전환하는 절차 | 쓰기가 멈추는 시간 예상 |
| 가중치와 비교 수준 | 업무 예시: 이모지 반응이 전부 하나로 집계될 때 | 집계가 합쳐진 원인 |
| 가중치와 비교 수준 | 무엇을 골라야 할까: 콜레이션 선택 기준 | 컬럼 용도별 비교 수준 선택 |
| 연결과 세션 변수 | 한계와 적용 기준 Q&A | 점검 순서와 init_connect의 한계 |

## utf8이라는 이름의 함정

앞서 기반 기술에서 본 것처럼 이모지는 4바이트 글자입니다. 예전 자료를 따라 `utf8`로 테이블을 만들고 넣어 보겠습니다.

```sql
CREATE TABLE review_old (
  id INT PRIMARY KEY AUTO_INCREMENT,
  body VARCHAR(100)
) DEFAULT CHARACTER SET utf8;

INSERT INTO review_old(body) VALUES ('배송 빨라요');
INSERT INTO review_old(body) VALUES ('배송 빨라요👍 재구매');
```

```text
Warning (Code 3719): 'utf8' is currently an alias for the character set UTF8MB3,
but will be an alias for UTF8MB4 in a future release. ...

Query OK, 1 row affected
ERROR 1366 (HY000): Incorrect string value: '\xF0\x9F\x91\x8D \xEC...' for column 'body' at row 1
```

테이블을 만들 때 이미 경고가 나왔습니다. `SHOW CREATE TABLE`로 보면 `DEFAULT CHARSET=utf8mb3`라고 적혀 있습니다. 오류 메시지의 `F0 9F 91 8D`는 앞의 표에서 본 👍의 바이트입니다. `\xF0`으로 시작하는 1366 오류라면 4바이트 글자 문제라고 보면 됩니다.

### 엄격 모드를 끄면 더 나빠진다

오류를 없애겠다고 엄격 모드를 끄면 어떻게 될까요?

```sql
SET SESSION sql_mode='';
INSERT INTO review_old(body) VALUES ('배송 빨라요👍 재구매');
SELECT id, body, CHAR_LENGTH(body) AS chars, LENGTH(body) AS bytes FROM review_old;
```

```text
Query OK, 1 row affected, 1 warning
+----+-----------------------------+-------+-------+
| id | body                        | chars | bytes |
+----+-----------------------------+-------+-------+
|  1 | 배송 빨라요                 |     6 |    16 |
|  2 | 배송 빨라요? 재구매         |    11 |    27 |
+----+-----------------------------+-------+-------+
```

저장은 "성공"했지만 👍가 물음표로 바뀌었습니다. 원래 무엇이었는지는 어디에도 남지 않습니다. 이 시점의 1366 오류는 장애가 아니라 데이터를 지켜 준 안전장치입니다. 엄격 모드를 켠 채 `INSERT IGNORE`로 넣어도 똑같이 `?`(`3F`)가 저장되었으므로, 이것도 우회 수단으로 쓰면 안 됩니다.

### utf8mb3와 utf8mb4 비교

| 구분 | utf8mb3 (옛 이름 utf8) | utf8mb4 |
|---|---|---|
| 글자당 최대 바이트 | 3 | 4 |
| 이모지 등 보충 문자 | 저장 불가 | 저장 가능 |
| 한글 한 글자 | 3바이트 | 3바이트 (늘지 않음) |
| InnoDB 인덱스 키 3,072바이트에 들어가는 글자 수 | 1,024 | 768 |
| MySQL 8.4에서의 지위 | 지원 중단 예정(deprecated) | 서버 기본값이자 권장 |

`utf8mb4`로 바꾸면 용량이 3분의 1 늘어난다는 오해가 흔합니다. BMP 글자는 두 문자 집합에서 바이트가 완전히 같으므로, 기존 한글과 영문 데이터의 크기는 그대로입니다. 늘어나는 것은 "최대로 필요할 수 있는 크기"이며, 이 값이 뒤에서 볼 인덱스 제한에 영향을 줍니다.

## 글자가 지나가는 네 구간을 확인하기

컬럼을 `utf8mb4`로 만들었는데도 오류가 계속되는 경우가 많습니다. 글자는 컬럼에 닿기 전에 연결을 지나고, 나올 때도 한 번 더 변환되기 때문입니다.

<figure class="article-figure"><img src="{{ '/assets/images/mysql-charset-conversion-path.svg' | relative_url }}" alt="클라이언트 바이트가 character_set_client, character_set_connection, 컬럼 문자 집합, character_set_results를 거치는 흐름과 증상별 의심 구간"><figcaption>글자가 저장되고 돌아오는 네 구간과 증상별 의심 지점. 이미지 출처: 직접 제작</figcaption></figure>

### 컬럼은 맞는데 연결이 틀린 경우

기반 기술에서 본 세션 변수를 일부러 틀리게 두고, `utf8mb4` 테이블에 넣었습니다.

```sql
CREATE TABLE review_new (
  id INT PRIMARY KEY AUTO_INCREMENT,
  body VARCHAR(100)
) DEFAULT CHARACTER SET utf8mb4;

SET NAMES utf8mb3;
INSERT INTO review_new(body) VALUES ('배송 빨라요👍');
```

```text
Warning (Code 1300): Invalid utf8mb3 character string: 'F09F91'
Error (Code 1366): Incorrect string value: '\xF0\x9F\x91\x8D' for column 'body' at row 1
```

오류 메시지는 컬럼 `body`를 가리키지만 컬럼은 정상입니다. 함께 나온 1300 경고의 `Invalid utf8mb3 character string`이 진짜 단서입니다. `SHOW WARNINGS`까지 봐야 알 수 있습니다.

`SET NAMES utf8mb4`로 정상 저장한 뒤 조회할 때만 `utf8mb3`로 바꾸면 이번에는 오류 없이 `배송 빨라요?`가 나옵니다. 앞의 비엄격 모드와 화면은 비슷하지만, 이쪽은 `HEX()`에 `F09F918D`가 그대로 있습니다. 화면만 보고 데이터가 깨졌다고 판단하면 안 되는 이유입니다.

### 애플리케이션 접속 설정 비교

파이썬 드라이버 PyMySQL 2.2.8로 접속 옵션만 바꿔 같은 문장을 저장했습니다.

```python
import pymysql

for kw in ({}, {"charset": "utf8"}, {"charset": "utf8mb4"}):
    conn = pymysql.connect(unix_socket="/var/lib/exp/84/s.sock",
                           user="root", database="lab", **kw)
    cur = conn.cursor()
    cur.execute("SELECT @@character_set_client, @@character_set_results, @@collation_connection")
    print(kw, cur.fetchone(), end=" -> ")
    try:
        cur.execute("INSERT INTO review_new(body) VALUES (%s)", ("좋아요👍",))
        print("INSERT OK")
    except Exception as e:
        print(type(e).__name__, e)
    conn.rollback()
```

```text
{} ('utf8mb4', 'utf8mb4', 'utf8mb4_0900_ai_ci') -> INSERT OK
{'charset': 'utf8'} ('utf8mb3', 'utf8mb3', 'utf8mb3_general_ci') -> DataError (1366, "Incorrect string value: '\\xF0\\x9F\\x91\\x8D' for column 'body' at row 1")
{'charset': 'utf8mb4'} ('utf8mb4', 'utf8mb4', 'utf8mb4_0900_ai_ci') -> INSERT OK
```

`charset="utf8"`이라고 적힌 오래된 접속 설정 한 줄이 원인이 됩니다. 드라이버와 버전마다 기본값이 다르므로, 추측하지 말고 애플리케이션 연결에서 `@@character_set_client`를 직접 출력해 보는 편이 빠릅니다.

### 배치 서버에서만 한글이 깨지는 이유

`mysql` 명령행 프로그램은 옵션이 없으면 운영체제의 로케일(언어와 문자 설정)을 보고 문자 집합을 고릅니다. 크론(cron, 정해진 시각에 명령을 실행하는 도구)이나 최소 구성 컨테이너는 로케일이 `C`인 경우가 있습니다. 같은 파일을 두 방식으로 넣어 봤습니다.

```bash
# ins.sql: INSERT INTO lab5.cron_t(name) VALUES('한글');  (접속 계정 옵션은 생략)
LC_ALL=C mysql < ins.sql                                  # 1번 행
LC_ALL=C mysql --default-character-set=utf8mb4 < ins.sql  # 2번 행
```

```text
+----+----------------+-------+------------------------------+
| id | name           | chars | HEX(name)                    |
+----+----------------+-------+------------------------------+
|  1 | í•œê¸€         |     6 | C3ADE280A2C593C3AAC2B8E282AC |
|  2 | 한글           |     2 | ED959CEAB880                 |
+----+----------------+-------+------------------------------+
```

`LC_ALL=C`에서 이 클라이언트의 `character_set_client`는 `latin1`이었습니다. 파일의 바이트는 UTF-8인데 서버에는 `latin1`이라고 신고했으니, 서버는 `한`의 3바이트를 `í`, `•`, `œ` 세 글자로 읽어 저장했습니다. **오류도 경고도 없었습니다.** 터미널에서는 멀쩡하던 스크립트가 배치에서만 데이터를 망가뜨리는 전형적인 경로입니다. 배치 스크립트와 덤프 복원 명령에는 `--default-character-set=utf8mb4`를 항상 적으세요.

## 이미 깨진 글자를 되살릴 수 있을까

기반 기술에서 본 UTF-8 바이트를 기준으로 `HEX()` 값을 읽으면 복구 가능성을 판단할 수 있습니다.

| `HEX()` 값 (원래 글자는 `한글`) | 컬럼 문자 집합 | 상태 | 조치 |
|---|---|---|---|
| `ED959CEAB880` | utf8mb4 | 정상 | 조회 연결 설정만 수정 |
| `ED959CEAB880` | latin1 | 바이트는 온전, 이름표만 틀림 | 이진 타입을 거쳐 문자 집합 변경 |
| `C3ADE280A2C593C3AAC2B8E282AC` | utf8mb4 | 이중 변환 | 역변환으로 복구 시도 |
| `3F3F` | 무엇이든 | 물음표로 대체됨 | 백업이나 원본에서 다시 적재 |

### latin1 컬럼에 UTF-8 바이트가 들어 있는 경우

오래된 시스템에서는 연결도 컬럼도 `latin1`이어서, 화면에는 잘 나오는데 실제로는 이름표가 틀린 경우가 있습니다. 이때 흔히 쓰는 `CONVERT TO`는 문제를 굳혀 버립니다. 같은 데이터를 가진 두 테이블로 비교했습니다.

```sql
-- 잘못된 방법: latin1 글자로 읽어서 utf8mb4로 다시 변환한다
ALTER TABLE lat CONVERT TO CHARACTER SET utf8mb4;

-- 올바른 방법: 이진 타입을 거쳐 바이트는 그대로 두고 이름표만 바꾼다
ALTER TABLE lat2 MODIFY name VARBINARY(200);
ALTER TABLE lat2 MODIFY name VARCHAR(50) CHARACTER SET utf8mb4;
```

```text
| convert | í•œê¸€         | C3ADE280A2C593C3AAC2B8E282AC |
| binary  | 한글           | ED959CEAB880                 |
```

이진 타입에는 문자 집합이 없어서 오갈 때 변환이 일어나지 않습니다. MySQL 공식 문서도 이 상황에서 `BLOB`을 거치라고 안내합니다. 단, 컬럼 안의 모든 행이 UTF-8 바이트일 때만 맞는 방법입니다. `MODIFY`는 적지 않은 속성을 유지하지 않으므로 `NOT NULL`, `DEFAULT`, `COMMENT`도 다시 적어야 합니다.

### 정상 행과 깨진 행이 섞인 경우

배치가 며칠 동안만 잘못 돌았다면 한 테이블에 정상 행과 이중 변환된 행이 섞입니다. 전체에 역변환을 걸면 어떻게 될까요?

```sql
SELECT id, name,
       CONVERT(CAST(CONVERT(name USING latin1) AS BINARY) USING utf8mb4) AS naive
FROM mix;
```

```text
+----+----------------+--------+
| id | name           | naive  |
+----+----------------+--------+
|  1 | í•œê¸€         | 한글   |
|  2 | 정상           | ??     |
|  3 | café           | NULL   |
|  4 | plain          | plain  |
+----+----------------+--------+
```

1번은 살아났지만 2번과 3번은 오히려 망가집니다. 그래서 세 조건을 모두 만족하는 행만 고릅니다. `latin1`로 갔다가 돌아와도 원래 값과 같고(글자 손실 없음), 역변환 결과가 올바른 UTF-8이며, 결과가 원래 값과 다른 행입니다.

```sql
CREATE TABLE mix_fix AS
SELECT id, name AS before_name, fixed
FROM (
  SELECT id, name,
         CONVERT(CAST(CONVERT(name USING latin1) AS BINARY) USING utf8mb4) AS fixed,
         CONVERT(CONVERT(name USING latin1) USING utf8mb4)
           COLLATE utf8mb4_0900_bin = name AS round_trip
  FROM mix
) t
WHERE round_trip = 1
  AND fixed IS NOT NULL
  AND fixed <> name COLLATE utf8mb4_0900_bin;

-- mix_fix를 눈으로 확인한 뒤에만 실행
UPDATE mix m JOIN mix_fix f USING (id)
SET m.name = f.fixed
WHERE m.name = f.before_name COLLATE utf8mb4_0900_bin;
```

실습에서는 1번 행만 `mix_fix`에 들어갔고, 갱신 후 1번은 `한글`, 나머지 세 행은 그대로였습니다. 이 조건도 완벽하지는 않습니다. 누군가 정말로 `Ã©`라는 글자를 입력했다면 `é`로 바뀝니다. 바꾸기 전 값을 담은 `mix_fix`를 남겨 두고, 사람이 표본을 확인한 다음 갱신하세요.

## 콜레이션이 바뀌면 같은 글자도 바뀐다

저장이 제대로 되면 다음은 비교입니다. 기반 기술에서 본 가중치 때문에, 같은 `WHERE a = b`도 콜레이션에 따라 답이 달라집니다. 1은 같다, 0은 다르다입니다.

| 비교 | general_ci | unicode_ci | 0900_ai_ci | 0900_as_ci | 0900_as_cs | 0900_bin |
|---|---|---|---|---|---|---|
| `Kim` = `KIM` | 1 | 1 | 1 | 1 | 0 | 0 |
| `resume` = `résumé` | 1 | 1 | 1 | 0 | 0 | 0 |
| 👍 = 👎 | **1** | **1** | 0 | 0 | 0 | 0 |
| 🍣 = 🍺 | **1** | **1** | 0 | 0 | 0 | 0 |
| `kim` = `kim ` (끝에 공백) | 1 | 1 | **0** | 0 | 0 | 0 |
| `가` = `ㄱㅏ` (자모 두 글자) | 0 | 0 | **1** | 1 | 0 | 0 |
| `가` 완성형 = 조합형 | 0 | 0 | 1 | 1 | 1 | 0 |
| `ABC` = `ＡＢＣ` (전각) | 0 | 1 | 1 | 1 | 0 | 0 |
| `ab` = `a`+폭 없는 공백+`b` | 0 | 1 | 1 | 1 | **1** | 0 |

표의 이름 앞에는 모두 `utf8mb4_`가 붙습니다. 굵은 칸이 실무에서 자주 놀라는 부분입니다.

<figure class="article-figure"><img src="{{ '/assets/images/mysql-collation-weight-comparison.svg' | relative_url }}" alt="unicode_ci에서는 두 이모지의 가중치가 FFFD로 같고 0900_ai_ci에서는 13F6과 161C로 다르며, 한글 가와 자모 ㄱㅏ는 0900_ai_ci에서 가중치가 같음을 보여주는 도식"><figcaption>콜레이션이 글자를 가중치로 바꿔 비교하는 모습. 이미지 출처: 직접 제작</figcaption></figure>

`WEIGHT_STRING()` 함수로 가중치를 직접 볼 수 있습니다.

```sql
SELECT HEX(WEIGHT_STRING('👍' COLLATE utf8mb4_unicode_ci)) AS thumb_old,
       HEX(WEIGHT_STRING('😡' COLLATE utf8mb4_unicode_ci)) AS angry_old,
       HEX(WEIGHT_STRING('👍' COLLATE utf8mb4_0900_ai_ci)) AS thumb_new,
       HEX(WEIGHT_STRING('😡' COLLATE utf8mb4_0900_ai_ci)) AS angry_new;
-- FFFD | FFFD | 13F6 | 161C
```

공식 문서는 `general` 계열과 UCA 4.0.0 기반 콜레이션(`unicode_ci`)에서 보충 문자의 가중치가 모두 `0xFFFD`라서 서로 같게 취급된다고 설명합니다. 이모지를 **저장**하려면 `utf8mb4`가 필요하고, **구별**하려면 알맞은 콜레이션도 필요합니다.

### 한글에서 특히 조심할 점

`utf8mb4_0900_ai_ci`는 MySQL 8.0부터 `utf8mb4`의 기본값입니다. 표에서 보듯 이 규칙은 `가`와 `ㄱㅏ`를 같게 봅니다. 닉네임에 유니크 제약을 걸면 이런 일이 생깁니다.

```text
INSERT INTO coupon VALUES('가');     -- Query OK
INSERT INTO coupon VALUES('ㄱㅏ');   -- ERROR 1062 (23000): Duplicate entry 'ㄱㅏ' for key 'coupon.code'
```

반면 macOS 등에서 넘어올 수 있는 조합형(자모를 이어 붙인 표현) `가`를 완성형과 같게 봐 주는 장점도 있습니다. 받침이 있으면 결과가 또 다릅니다. `각`과 `가ㄱ`은 같지 않았고, `가`와 `까`도 구별되었습니다.

한국어 전용 콜레이션은 따로 없습니다. 이번 환경의 `utf8mb4` 콜레이션 89개 가운데 이름에 `ko`가 든 것은 0개였습니다. 그래도 가나다순은 맞게 나옵니다. 같은 목록을 정렬한 결과입니다.

```text
general_ci : 10 apple Banana ㄴ 韓國 가나 각도 까치 나비 하늘 👍
0900_ai_ci : 👍 10 apple Banana 가나 각도 까치 ㄴ 나비 하늘 韓國
0900_bin   : 10 Banana apple ㄴ 韓國 가나 각도 까치 나비 하늘 👍
```

한글 완성형의 순서는 셋 다 같고, 달라지는 것은 이모지·한자·낱자모·대소문자의 자리입니다. 콜레이션을 바꾸면 목록 화면의 순서도 달라질 수 있다는 뜻이므로 전환 전에 확인해야 합니다.

### 끝 공백과 LIKE

`general_ci`와 `unicode_ci`는 비교할 때 끝 공백을 무시하는 `PAD SPACE`이고, `0900` 계열은 공백도 글자로 보는 `NO PAD`입니다. 그래서 `0900_ai_ci`의 유니크 컬럼에는 `민수`와 `민수 `가 함께 들어갔습니다. 눈으로 구별할 수 없는 중복 회원이 생길 수 있으니, 입력 단계에서 앞뒤 공백을 제거하세요.

`LIKE`는 `=`와 달리 글자 하나씩 비교합니다. `0900_ai_ci`에서 `'가' = 'ㄱㅏ'`는 1이지만 `'가' LIKE 'ㄱㅏ'`는 0이었습니다. "같다고 나오는데 검색은 안 된다"는 문의의 원인이 될 수 있습니다.

## Illegal mix of collations가 나는 조건

MySQL 5.7에서 `utf8mb4`로 만든 테이블은 `utf8mb4_general_ci`, 8.0 이후에 추가한 테이블은 `utf8mb4_0900_ai_ci`인 상황이 흔합니다. `utf8mb4`의 기본 콜레이션이 바뀌었기 때문입니다. 업그레이드는 기존 테이블의 콜레이션을 바꾸지 않으므로 두 규칙이 한 데이터베이스에 섞입니다.

```sql
CREATE TABLE member (            -- 예전에 만든 테이블
  id INT PRIMARY KEY, email VARCHAR(100), name VARCHAR(50), KEY idx_email(email)
) COLLATE utf8mb4_general_ci;

CREATE TABLE orders (            -- 새로 만든 테이블
  id INT PRIMARY KEY AUTO_INCREMENT, email VARCHAR(100), KEY idx_email(email)
) COLLATE utf8mb4_0900_ai_ci;

SELECT o.id, m.name FROM orders o JOIN member m ON m.email = o.email WHERE o.id = 7;
```

```text
ERROR 1267 (HY000): Illegal mix of collations (utf8mb4_general_ci,IMPLICIT)
and (utf8mb4_0900_ai_ci,IMPLICIT) for operation '='
```

### 누구의 규칙이 이기는가

기반 기술에서 본 콜레이션이 둘 충돌할 때, MySQL은 강제성(coercibility) 값이 **낮은** 쪽을 따릅니다.

| 값 | 대상 | 오류 메시지의 표시 |
|---|---|---|
| 0 | `COLLATE`를 직접 붙인 식 | `EXPLICIT` |
| 1 | 콜레이션이 다른 두 문자열을 이어 붙인 결과 | `NONE` |
| 2 | 컬럼, 저장 프로시저의 매개변수와 지역 변수 | `IMPLICIT` |
| 3 | `USER()`, `VERSION()` 같은 시스템 상수 | `SYSCONST` |
| 4 | 따옴표로 적은 문자열 | `COERCIBLE` |

컬럼과 따옴표 문자열을 비교하면 2가 4보다 낮으므로 컬럼 규칙을 따르고 오류가 없습니다. 컬럼끼리는 2 대 2로 비겨서 1267이 납니다. 예외로 같은 문자 집합에서 `_bin`과 `_ci`가 만나면 `_bin`이 이깁니다.

### SQL은 그대로인데 변수로 바꾸면 나는 오류

직접 적은 값으로는 되는데 변수에 담으면 실패하는 경우도 이 규칙으로 설명됩니다. 접속 콜레이션이 `utf8mb4_unicode_ci`이고 컬럼은 `utf8mb4_0900_ai_ci`인 상태입니다.

```sql
SET NAMES utf8mb4 COLLATE utf8mb4_unicode_ci;
SET @e = 'user7@example.com';
SELECT id FROM orders WHERE email = 'user7@example.com';  -- 성공
SELECT id FROM orders WHERE email = @e;                   -- ERROR 1267
```

두 번째 오류 메시지에는 변수 쪽도 `IMPLICIT`로 표시됩니다. 사용자 변수는 만들 때의 접속 콜레이션을 달고 다니며 컬럼과 같은 세기로 맞섭니다. 저장 프로시저의 매개변수를 `COLLATE utf8mb4_unicode_ci`로 선언했을 때도 같은 오류가 났습니다. 매개변수에 콜레이션을 적지 않으면 데이터베이스 기본값을 물려받습니다. 기본값이 `general_ci`인 데이터베이스에서 `0900_ai_ci` 컬럼과 비교하는 프로시저를 만들어 보니, 콜레이션을 한 번도 적지 않았는데도 호출할 때 1267이 났습니다.

## 오류는 없는데 느려지는 조인

1267을 없애려고 `COLLATE`를 붙일 때는 위치가 중요합니다. 두 테이블에 50,000행씩 넣고 비교했습니다.

```sql
-- A: 반대편 값에 붙인다
EXPLAIN ANALYZE SELECT o.id, m.name FROM orders o
JOIN member m ON m.email = o.email COLLATE utf8mb4_general_ci WHERE o.id = 7;

-- B: 찾으려는 인덱스 컬럼에 붙인다
EXPLAIN ANALYZE SELECT o.id, m.name FROM orders o
JOIN member m ON m.email COLLATE utf8mb4_0900_ai_ci = o.email WHERE o.id = 7;
```

```text
-- A
-> Index lookup on m using idx_email (...)  (actual time=0.0216..0.0233 rows=1 loops=1)

-- B
-> Filter: ((m.email collate utf8mb4_0900_ai_ci) = 'user7@example.com')  (actual time=0.0698..9.75 rows=1 loops=1)
    -> Table scan on m  (actual time=0.0663..6.25 rows=50000 loops=1)
Warning (Code 1739): Cannot use ref access on index 'idx_email' due to type or collation conversion on field 'email'
```

기반 기술에서 본 대로 `member.email`의 인덱스는 `general_ci` 순서로 정렬되어 있습니다. B는 다른 규칙으로 비교하라고 했으니 그 정렬을 쓸 수 없어 5만 행을 모두 읽었습니다.

### 더 위험한 경우: utf8mb3와 utf8mb4의 조인

문자 집합이 다르면 오류조차 나지 않습니다. 공식 문서에 따르면 `utf8mb4`는 `utf8mb3`를 모두 포함하는 상위 집합이라, 비교할 때 `utf8mb4` 쪽 규칙을 따르기 때문입니다. `member`를 `utf8mb3`로 만든 `member3`와 조인하면 이렇게 됩니다.

```text
EXPLAIN ANALYZE SELECT o.id, m.name FROM orders o JOIN member3 m ON m.email = o.email WHERE o.id=7;

-> Filter: (m.email = 'user7@example.com')  (actual time=0.0431..9.98 rows=1 loops=1)
    -> Table scan on m  (actual time=0.0396..6.13 rows=50000 loops=1)
Warning (Code 1739): Cannot use ref access on index 'idx_email' due to type or collation conversion on field 'email'
```

SQL 어디에도 `COLLATE`가 없고 인덱스도 있는데 전체를 읽습니다. 결과는 맞으니 데이터가 적은 개발 환경에서는 아무도 모릅니다. 그래서 **테이블을 하나씩 나눠 전환하는 중간 기간**이 가장 위험합니다. 조인되는 테이블은 한 묶음으로 옮겨야 합니다. `member3`를 `utf8mb4_0900_ai_ci`로 바꾼 뒤에는 실행 계획이 `ref` 접근, 예상 행 1개로 돌아왔습니다.

의심되면 `EXPLAIN`을 실행하고 이어서 `SHOW WARNINGS`를 보세요. 경고 1739가 있으면 변환이 원인입니다. 다만 A에서도 `orders` 쪽 인덱스 때문에 같은 경고가 나왔으므로, 경고만 보지 말고 실제 접근 방식이 전체 스캔인지 함께 확인해야 합니다.

## utf8mb4로 전환하는 절차

### 1단계: 현황 조사

기반 기술에서 구분했듯 서버 기본값이 아니라 컬럼의 값을 봐야 합니다.

```sql
SELECT TABLE_SCHEMA, CHARACTER_SET_NAME, COLLATION_NAME, COUNT(*) AS cols
FROM information_schema.COLUMNS
WHERE TABLE_SCHEMA = 'shop' AND CHARACTER_SET_NAME IS NOT NULL
GROUP BY TABLE_SCHEMA, CHARACTER_SET_NAME, COLLATION_NAME
ORDER BY cols DESC;
```

결과가 한 줄이면 이상적이고, 여러 줄이면 섞여 있는 것입니다. 목표 콜레이션을 하나 정하고, 예외로 둘 컬럼(예: 대소문자를 구분하는 토큰)을 목록으로 만듭니다.

### 2단계: 기본값 변경과 컬럼 변환을 구분

이름이 비슷한 두 명령의 결과는 전혀 다릅니다.

```text
-- ALTER TABLE post DEFAULT CHARACTER SET utf8mb4;  실행 후
  `title` varchar(100) CHARACTER SET utf8mb3 DEFAULT NULL,   <- 그대로
  `body` text CHARACTER SET utf8mb3,                         <- 그대로
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci

-- ALTER TABLE post CONVERT TO CHARACTER SET utf8mb4;  실행 후
  `code` varchar(20) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci DEFAULT NULL,
  `body` mediumtext,
  `note` text,
```

앞의 것은 앞으로 추가할 컬럼의 기본값만 바꿉니다. 테이블 정의의 마지막 줄만 보고 전환이 끝났다고 착각하기 쉽습니다.

뒤의 것은 모든 문자 컬럼을 바꾸는데 부작용이 둘 있었습니다. 첫째, `utf8mb3_bin`이어서 대소문자를 구분하던 `code`가 구분하지 않는 규칙으로 바뀌었습니다. 둘째, 예전만큼의 글자 수를 보장하려고 `TEXT`가 `MEDIUMTEXT`로, `TINYTEXT`가 `TEXT`로 커졌습니다. 둘 중 하나라도 원하지 않으면 `MODIFY`로 컬럼마다 타입과 콜레이션을 적으세요. 그렇게 했을 때 `code`는 지정한 `utf8mb4_0900_bin`, `body`는 `TEXT`로 유지되었습니다.

### 3단계: 막힐 조건을 미리 찾기

실습에서 전환을 막은 오류는 세 가지입니다.

| 오류 | 원인 | 대응 |
|---|---|---|
| 1071 `Specified key was too long; max key length is 3072 bytes` | `VARCHAR(1000)` 전체 인덱스가 3,000바이트에서 4,000바이트가 됨 | 앞 768글자만 인덱싱하거나 컬럼 길이 축소 |
| 1062 `Duplicate entry` | 새 규칙에서 같은 값이 됨 | 전환 전에 중복 조회 후 정리 |
| 3780 `Referencing column ... are incompatible` | 외래 키로 묶인 한쪽만 변환 | 두 테이블을 한 작업으로 변환 |

오래된 `COMPACT`나 `REDUNDANT` 행 형식이면 한도가 767바이트라서 `VARCHAR(255)` 인덱스도 실패합니다. 이때는 191글자까지만 들어갑니다. 유니크 인덱스를 앞부분만 거는 방식으로 바꾸면 앞 768글자가 같은 두 값이 중복으로 처리된다는 점도 주의하세요.

외래 키는 `foreign_key_checks`를 끄고 두 테이블을 모두 바꾼 뒤 다시 켜는 것이 공식 문서의 방법입니다. 실습에서도 이 순서로는 오류 없이 바뀌었습니다. 한쪽만 바꾼 채로 켜면 연쇄 삭제·갱신 중에 데이터가 손상될 수 있다고 문서는 경고합니다.

중복은 전환할 규칙으로 미리 묶어 보면 찾을 수 있습니다.

```sql
SELECT GROUP_CONCAT(id ORDER BY id) AS ids,
       GROUP_CONCAT(name ORDER BY id SEPARATOR ' / ') AS names,
       COUNT(*) AS cnt
FROM nick
GROUP BY name COLLATE utf8mb4_0900_ai_ci
HAVING COUNT(*) > 1;
```

```text
+------+-----------------+-----+
| ids  | names           | cnt |
+------+-----------------+-----+
| 3,4  | abc / ａｂｃ    |   2 |
| 1,2  | 가 / ㄱㅏ       |   2 |
+------+-----------------+-----+
```

컬럼이 아직 `utf8mb3`라면 `COLLATE utf8mb4_0900_ai_ci`를 바로 붙이면 1253 오류가 나므로 `CONVERT(name USING utf8mb4) COLLATE utf8mb4_0900_ai_ci`로 씁니다.

### 4단계: 쓰기가 멈추는지 확인

원하는 방식을 명시하면 안 될 때 조용히 복사하지 않고 오류로 알려 줍니다. 컬럼 길이와 인덱스 유무를 바꿔 가며 `ALGORITHM=INPLACE, LOCK=NONE`을 요청했습니다.

| `utf8mb3` 컬럼 | 인덱스 없음 | 인덱스 있음 |
|---|---|---|
| `VARCHAR(63)` 이하 | 성공 | 1846 오류 |
| `VARCHAR(64)`~`VARCHAR(85)` | 1846 오류 | 1846 오류 |
| `VARCHAR(86)` 이상 | 성공 | 1846 오류 |

실제로 시험한 길이는 63, 64, 85, 86, 100입니다. 경계가 생기는 이유는 `VARCHAR`가 최대 255바이트까지는 길이를 1바이트로, 그보다 크면 2바이트로 기록하기 때문입니다. 64글자는 192바이트에서 256바이트가 되어 경계를 넘고, 86글자는 이미 258바이트여서 넘을 일이 없습니다.

대부분의 테이블에는 인덱스가 걸린 문자 컬럼이 있으므로 실제로는 복사 방식을 각오해야 합니다. `ALGORITHM=COPY, LOCK=NONE`은 `COPY algorithm requires a lock. Try LOCK=SHARED.`로 거부되었습니다. 복사하는 동안 쓰기가 멈춘다는 뜻입니다. 공식 온라인 DDL 표에도 문자 집합 변환은 동시 쓰기를 허용하지 않는 작업으로 분류되어 있어, 표의 "성공"을 무중단 보장으로 읽으면 안 됩니다. 행이 하나뿐인 테이블의 결과이기도 하므로, 운영과 같은 구조의 복제본에서 다시 확인하고 소요 시간도 재야 합니다. 멈출 수 없는 큰 테이블이라면 gh-ost나 pt-online-schema-change처럼 사본을 만들어 바꿔 끼우는 도구를 검토합니다. 이 글에서는 두 도구를 실행하지 않았습니다.

### 5단계: 순서와 확인

1. 백업하고, 복원까지 되는지 확인합니다.
2. 애플리케이션 연결을 먼저 `utf8mb4`로 바꿉니다. 기존 `utf8mb3` 컬럼에 BMP 글자를 읽고 쓰는 데는 문제가 없습니다. 이모지는 이 단계에서 여전히 1366으로 거부됩니다.
3. 조인되는 테이블을 한 묶음으로 변환합니다.
4. 데이터베이스 기본값도 바꿔 새 테이블이 옛 규칙으로 생기지 않게 합니다.
5. 1단계 조회를 다시 실행하고, 이모지 한 건을 애플리케이션으로 저장해 `HEX()`로 확인합니다.
6. 주요 조인의 `EXPLAIN`을 전환 전과 비교합니다.

```sql
ALTER DATABASE shop CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
```

데이터베이스 기본값을 쓰던 저장 프로시저는 삭제하고 다시 만들어야 새 기본값을 따른다고 공식 문서가 안내합니다.

## 업무 예시: 이모지 반응이 전부 하나로 집계될 때

게시글 반응 기능을 만든 팀을 가정해 보겠습니다. 이모지가 잘 저장되는 것까지 확인하고 배포했는데, "화난 반응이 6개라고 나온다"는 문의가 들어왔습니다. 실제 데이터는 👍 3개, 😡 2개, 🎉 1개입니다.

```sql
-- reaction.emoji는 utf8mb4_unicode_ci
SELECT emoji, COUNT(*) FROM reaction GROUP BY emoji;
SELECT COUNT(*) FROM reaction WHERE emoji = '😡';
```

```text
+-------+----------+
| emoji | COUNT(*) |
+-------+----------+
| 👍    |        6 |
+-------+----------+

+----------+
| COUNT(*) |
+----------+
|        6 |
+----------+
```

저장은 정상인데 집계와 조회가 모두 틀렸습니다. 기반 기술에서 본 가중치가 세 이모지 모두 같아서 `GROUP BY`가 하나로 묶은 것입니다. 데이터는 손상되지 않았으므로 복구 작업은 필요 없습니다. 확인 순서는 이렇습니다.

1. `SELECT emoji, HEX(emoji)`로 값이 서로 다르게 저장되었는지 봅니다. 다르면 저장이 아니라 비교 문제입니다.
2. `SHOW FULL COLUMNS FROM reaction`으로 콜레이션을 확인합니다.
3. `GROUP BY emoji COLLATE utf8mb4_0900_ai_ci`로 바꿔 3, 2, 1로 나뉘는지 확인합니다. 실습에서도 이렇게 나뉘었습니다.
4. 컬럼을 `utf8mb4_0900_bin`으로 바꿉니다. 반응 종류는 언어 규칙으로 비교할 이유가 없는 식별자이기 때문입니다.

같은 콜레이션에서 `(post_id, user_id, emoji)` 유니크 키를 걸고 시험하니, 같은 사용자가 👍 다음에 😡를 넣는 순간 1062 오류가 났습니다. 더 좋은 설계는 이모지 자체 대신 `like`, `angry` 같은 코드를 저장하는 것입니다.

## 무엇을 골라야 할까: 콜레이션 선택 기준

기반 기술에서 본 비교 수준을 컬럼 용도에 맞춥니다.

| 컬럼 용도 | 권장 콜레이션 | 이유와 주의점 |
|---|---|---|
| 이름, 제목, 본문 등 새 서비스의 일반 텍스트 | `utf8mb4_0900_ai_ci` | 서버 기본값이라 섞일 위험이 적음. 자모·전각·끝 공백 동작 확인 |
| 토큰, 해시, 쿠폰 코드, 외부 시스템 ID | `utf8mb4_0900_bin` | 바이트가 같을 때만 같음. 끝 공백도 구분 |
| 대소문자는 구분하고 언어 순서로 정렬 | `utf8mb4_0900_as_cs` | 폭 없는 공백은 여전히 무시되므로 식별자용으로는 부적합 |
| 이미 `general_ci`로 통일된 운영 시스템 | 당장은 유지 | 새 테이블도 같은 규칙으로 명시. 이모지를 비교하는 컬럼만 예외 처리 |
| MariaDB와 덤프를 주고받는 시스템 | 양쪽에 모두 있는 콜레이션 | `0900` 계열 지원 여부를 대상 버전에서 먼저 확인 |

"`general_ci`가 빠르니까 쓴다"는 오래된 조언은 다시 볼 필요가 있습니다. 문서상 `general_ci`가 빠르다는 비교 대상은 `unicode_ci`입니다. 같은 문서는 UCA 9.0.0 이상 기반 콜레이션이 그 이전 UCA 기반보다 빠르다고도 설명합니다. 속도 차이보다 규칙이 섞여 인덱스를 못 쓰는 손해가 훨씬 큽니다. 어느 것을 고르든 **조인하는 컬럼끼리 같게** 두는 것이 우선입니다.

새 테이블을 만들 때는 기본값에 기대지 말고 적어 두세요. `CHARACTER SET utf8mb4`만 쓰면 콜레이션은 데이터베이스 설정이 아니라 `utf8mb4`의 기본값인 `0900_ai_ci`가 됩니다. `general_ci`로 통일한 시스템에서 이 한 줄이 1267의 씨앗이 됩니다.

## 한계와 적용 기준 Q&A

### Q. 문제가 생기면 무엇부터 확인하나요?

첫째, `HEX(컬럼)`으로 저장된 값이 정상인지 봅니다. 둘째, 애플리케이션 연결에서 `@@character_set_client`와 `@@character_set_results`를 출력합니다. 터미널에서 확인하면 다른 연결이라 의미가 없습니다. 셋째, `SHOW FULL COLUMNS`로 컬럼의 콜레이션을 봅니다. 넷째, 느린 조인이면 `EXPLAIN` 뒤의 `SHOW WARNINGS`에서 1739를 찾습니다.

### Q. 서버의 `init_connect`에 `SET NAMES utf8mb4`를 넣으면 한 번에 해결되지 않나요?

권하지 않습니다. 공식 문서는 `CONNECTION_ADMIN` 권한(또는 이제 쓰지 않기를 권하는 `SUPER` 권한)이 있는 사용자에게는 `init_connect`가 실행되지 않아 결과가 일관되지 않을 수 있다고 설명합니다. 관리자 계정으로 도는 배치만 깨지는 식입니다. 접속하는 쪽에서 설정하는 것이 맞습니다.

### Q. 모든 컬럼을 `utf8mb4_0900_bin`으로 두면 안전하지 않나요?

비교는 분명해지지만 `Kim`으로 `kim`을 찾을 수 없고, 정렬하면 `Banana`가 `apple`보다 앞에 옵니다. 완성형과 조합형 한글도 서로 다른 값이 됩니다. 사람이 검색하는 컬럼에는 맞지 않습니다. 식별자에만 쓰세요.

### Q. 당장 전환하지 않아도 되는 경우가 있나요?

이모지를 받을 일이 없고 규칙이 하나로 통일된 내부 시스템이라면 급하지 않습니다. 다만 `utf8mb3`는 지원 중단이 예고되었고 8.0과 8.4 시리즈의 수명까지만 유지된다고 문서에 적혀 있으므로, 다음 메이저 업그레이드 계획에는 넣어야 합니다. 이름과 주소에도 보충 문자로 분류된 드문 한자가 들어올 수 있습니다.

### Q. 복제 구성에서는 무엇을 조심하나요?

보충 문자를 쓰려면 모든 복제본이 그 문자 집합을 이해해야 합니다. 공식 문서는 원본은 `utf8mb3`, 복제본은 `utf8mb4`처럼 정의가 다르면 인덱스 키 최대 길이 차이 때문에 위험하다고 설명합니다. 5.7에서 올릴 때는 업그레이드가 끝난 다음 기본 문자 집합을 바꾸는 순서를 권합니다. 이 글에서는 복제 구성을 실행해 보지 않았습니다.

### Q. 이 결과를 MariaDB나 다른 DBMS에도 적용할 수 있나요?

연결과 컬럼을 나눠 보고 `HEX()`로 확인하는 순서는 통하지만 세부 결과는 다릅니다. MariaDB는 콜레이션 목록과 기본값이 MySQL과 다르고, Oracle이나 PostgreSQL은 문자 집합을 주로 데이터베이스 단위로 정합니다. 이 글의 비교표는 MySQL 8.0.46과 8.4.6에서만 확인했으니, 다른 제품에서는 같은 표를 직접 만들어 보세요.

<h3 class="references-heading">참고 자료</h3>

- [MySQL 8.4 Reference Manual: The utf8mb4 Character Set](https://dev.mysql.com/doc/refman/8.4/en/charset-unicode-utf8mb4.html)
- [MySQL 8.4 Reference Manual: The utf8mb3 Character Set](https://dev.mysql.com/doc/refman/8.4/en/charset-unicode-utf8mb3.html)
- [MySQL 8.4 Reference Manual: Unicode Character Sets](https://dev.mysql.com/doc/refman/8.4/en/charset-unicode-sets.html)
- [MySQL 8.4 Reference Manual: Connection Character Sets and Collations](https://dev.mysql.com/doc/refman/8.4/en/charset-connection.html)
- [MySQL 8.4 Reference Manual: Configuring Application Character Set and Collation](https://dev.mysql.com/doc/refman/8.4/en/charset-applications.html)
- [MySQL 8.4 Reference Manual: Collation Coercibility in Expressions](https://dev.mysql.com/doc/refman/8.4/en/charset-collation-coercibility.html)
- [MySQL 8.4 Reference Manual: Converting Between 3-Byte and 4-Byte Unicode Character Sets](https://dev.mysql.com/doc/refman/8.4/en/charset-unicode-conversion.html)
- [MySQL 8.4 Reference Manual: ALTER TABLE Statement](https://dev.mysql.com/doc/refman/8.4/en/alter-table.html)
- [MySQL 8.4 Reference Manual: Online DDL Operations](https://dev.mysql.com/doc/refman/8.4/en/innodb-online-ddl-operations.html)
- [MySQL 8.4 Reference Manual: InnoDB Limits](https://dev.mysql.com/doc/refman/8.4/en/innodb-limits.html)
- [MySQL 8.4 Reference Manual: Server SQL Modes](https://dev.mysql.com/doc/refman/8.4/en/sql-mode.html)
- [MySQL 8.4 Reference Manual: String Comparison Functions](https://dev.mysql.com/doc/refman/8.4/en/string-comparison-functions.html)
- [MySQL 8.0 Reference Manual: Changes in MySQL 8.0](https://dev.mysql.com/doc/refman/8.0/en/upgrading-from-previous-series.html)
- [Unicode Technical Standard #10: Unicode Collation Algorithm](https://www.unicode.org/reports/tr10/)
