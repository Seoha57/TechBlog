---
layout: post
title: "MySQL InnoDB 언두 로그와 퍼지: 오래 열린 트랜잭션이 History List Length와 디스크를 키우는 이유"
categories: [DBA]
tags: [dba, mysql, innodb, undo-log, purge, history-list-length, mvcc, long-transaction, read-view, information_schema]
description: "InnoDB 언두 로그가 롤백과 일관된 읽기(MVCC)에 어떻게 쓰이는지, 퍼지 스레드가 언제 언두를 지울 수 있는지, 오래 열린 트랜잭션이 History List Length와 언두 테이블스페이스 증가를 일으키는 원리와 점검·대응 쿼리를 MySQL 공식 문서 기준으로 정리합니다."
---

## 먼저 답하기

### Q. 언두 로그와 History List Length는 무엇이고 왜 알아야 하나요?

**언두 로그(undo log)**는 InnoDB가 행을 바꿀 때 "바뀌기 전 모습"을 따로 적어 두는 기록입니다. 이 기록 덕분에 두 가지가 가능합니다. 하나는 트랜잭션을 `ROLLBACK`하면 원래 값으로 되돌리는 것이고, 다른 하나는 다른 트랜잭션이 "내가 시작했을 때의 모습"으로 데이터를 계속 읽게 해 주는 것(MVCC, 다중 버전 동시성 제어)입니다. **History List Length(HLL)**는 아직 정리되지 못하고 쌓여 있는 언두 기록 묶음의 개수를 보여 주는 지표입니다. 이 숫자가 계속 커지면 어딘가에서 오래 열린 트랜잭션이 "지우지 마세요"라고 붙잡고 있다는 신호이고, 디스크 사용량과 조회 속도 모두에 영향을 줍니다.

### Q. 오래 열린 트랜잭션 하나가 왜 서비스 전체를 느리게 만드나요?

InnoDB의 정리 작업인 **퍼지(purge)**는 "이 언두 기록을 필요로 하는 읽기 시점이 더 이상 없을 때"만 지울 수 있습니다. 반나절째 `COMMIT`도 `ROLLBACK`도 하지 않은 세션이 하나 있으면, 그 세션이 시작된 뒤 만들어진 모든 변경 이력이 지워지지 못하고 쌓입니다. 쌓인 이력은 언두 테이블스페이스 파일을 키우고, 읽기 쿼리가 이력 체인을 길게 따라가게 만들며, 삭제 표시만 된 행이 인덱스에 남아 스캔 비용을 늘립니다. 이 글은 그 연결고리를 하나씩 풀고, 진단 쿼리와 운영 대응 순서를 정리합니다.

### Q. 이 글의 쿼리와 출력은 직접 실행한 결과인가요?

아닙니다. 이 글을 쓴 환경에는 MySQL 서버가 없었기 때문에 직접 실행한 측정값은 하나도 없습니다. 쿼리와 설정은 MySQL 8.4 공식 문서의 테이블·변수 이름을 기준으로 작성했고, 출력 예시는 형태를 설명하기 위한 가상의 값입니다. 숫자(HLL, 크기, 시간)를 실제 서비스의 기준값으로 쓰지 마시고, 본인 환경에서 평소 값을 먼저 기록해 비교 기준으로 삼으세요. 버전에 따라 변수 기본값과 일부 컬럼이 다를 수 있으니 사용 중인 버전의 문서를 함께 확인하세요.

## 먼저 알아둘 기반 기술

이 글을 읽는 데 필요한 사전 지식을 아래에서 위로 쌓아 소개합니다. 트랜잭션과 롤백에서 시작해 MVCC 읽기 뷰, 언두 로그의 구조, 퍼지로 이어지고, 마지막 연결 지도에서 각 개념이 본문 어느 절로 이어지는지 정리합니다.

### 트랜잭션과 롤백: 여러 변경을 하나의 약속으로 묶기

**트랜잭션(transaction)**은 여러 SQL 변경을 "전부 반영하거나 전부 취소"하는 하나의 작업 단위입니다. 계좌 이체에서 출금과 입금이 한 묶음이어야 하는 것과 같습니다. `COMMIT`은 변경을 확정하고, `ROLLBACK`은 시작 전 상태로 되돌립니다. 되돌린다는 말은 쉽지만, DB 입장에서는 "바뀌기 전 값을 어딘가에 기억해 두었다가 복구한다"는 뜻이어서 반드시 이전 값을 저장하는 공간이 필요합니다.

이 개념이 필요한 이유는 언두 로그의 첫 번째 존재 이유가 바로 롤백이기 때문입니다. 롤백이 무엇을 되돌리는지 모르면 언두가 왜 "바뀌기 전 값"을 담는지 이해하기 어렵습니다. 또 트랜잭션이 "열려 있다"는 상태가 무엇인지 알아야 뒤에서 말할 오래 열린 트랜잭션 문제를 정확히 이해할 수 있습니다. 이 개념은 아래 「언두 로그가 하는 두 가지 일」 절에서 롤백 용도로 쓰이고, 「오래 열린 트랜잭션을 찾는 쿼리」 절에서 진단 대상이 됩니다.

### MVCC와 읽기 뷰: 읽는 사람을 막지 않는 방법

**MVCC(Multi-Version Concurrency Control, 다중 버전 동시성 제어)**는 한 행의 여러 버전을 동시에 유지해서 읽는 쪽이 쓰는 쪽을 기다리지 않게 하는 방식입니다. 도서관에서 누군가 책을 개정하는 동안에도 다른 사람이 이전 판을 계속 읽을 수 있는 것과 비슷합니다. InnoDB의 기본 격리 수준인 `REPEATABLE READ`에서는 트랜잭션이 첫 일관된 읽기를 할 때 **읽기 뷰(read view)**, 즉 "이 시점까지 커밋된 변경만 보인다"는 기준선을 만들고, 그 트랜잭션이 끝날 때까지 같은 기준선으로 데이터를 읽습니다. 앞서 소개한 트랜잭션의 개념을 읽기 쪽에 적용한 것입니다.

읽기 뷰를 이해해야 하는 이유는, 퍼지가 언두를 못 지우는 직접적인 원인이 "누군가의 읽기 뷰가 아직 그 이력을 필요로 한다"이기 때문입니다. 행의 최신 값이 기준선 이후에 바뀌었다면, 읽는 트랜잭션은 언두에 저장된 이전 값을 거슬러 올라가 자기 시점의 값을 재구성해야 합니다. 이 내용은 아래 「퍼지는 언제 언두를 지울 수 있는가」 절에서 "가장 오래된 읽기 뷰"라는 기준으로 이어집니다.

### 언두 로그와 롤백 세그먼트: 이전 값을 담는 저장 공간

**언두 로그(undo log)**는 행을 바꿀 때 바뀌기 전 정보를 담아 두는 레코드의 모음입니다. InnoDB는 행 자체에 "마지막으로 이 행을 바꾼 트랜잭션 번호"와 "언두 기록을 가리키는 포인터"를 함께 저장해서, 필요하면 포인터를 따라 과거 버전을 한 단계씩 복원합니다. 이 기록들은 **롤백 세그먼트(rollback segment)**라는 구조에 담기고, 롤백 세그먼트는 **언두 테이블스페이스(undo tablespace)** 파일 안에 있습니다. MySQL 8.0부터는 기본으로 `undo_001`, `undo_002` 같은 독립 파일이 쓰이고 필요하면 늘리거나 줄이는 작업을 지원합니다.

이 개념이 필요한 이유는 "디스크가 왜 느는가"라는 질문의 답이 여기 있기 때문입니다. 언두 공간이 쌓이는 곳이 언두 테이블스페이스이고, 한 번 커진 파일은 자동으로 줄지 않으며 별도의 축소 절차가 필요합니다. 이 내용은 아래 「언두 테이블스페이스 크기 관리」 절에서 다시 만납니다. 또한 언두에는 INSERT용과 UPDATE·DELETE용이 있는데, 앞의 것은 커밋하면 바로 버려도 되지만 뒤의 것은 MVCC 때문에 남겨야 해서 HLL을 키우는 주범이 됩니다. 이 구분은 「언두 로그가 하는 두 가지 일」 절에서 자세히 다룹니다.

### 삭제 표시와 퍼지: 지연된 정리 작업

InnoDB는 `DELETE`를 실행해도 행을 곧바로 물리적으로 지우지 않고 **삭제 표시(delete-mark)**만 합니다. 다른 트랜잭션의 읽기 뷰가 그 행을 아직 봐야 할 수도 있기 때문입니다. 나중에 아무도 그 행을 볼 필요가 없어지면 **퍼지(purge)**라는 백그라운드 작업이 실제로 행과 인덱스 항목을 지우고 사용이 끝난 언두 기록을 해제합니다. 식당에서 손님이 일어난 뒤 바로 치우지 않고, 모든 손님이 나간 시점에 한꺼번에 식탁을 정리하는 방식에 비유할 수 있습니다.

퍼지를 모르면 "분명히 행을 지웠는데 왜 테이블이 줄지 않는가", "왜 삭제 후에도 인덱스 스캔이 느린가"를 설명할 수 없습니다. 퍼지는 아래 「퍼지는 언제 언두를 지울 수 있는가」 절에서 핵심 동작으로 다뤄지고, 「퍼지 지연이 일으키는 증상」 절에서 지연의 결과를 확인합니다.

### 기반 개념 연결 지도

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
|---|---|---|
| 트랜잭션·롤백 | 언두 로그가 하는 두 가지 일 / 오래 열린 트랜잭션을 찾는 쿼리 | 롤백용 언두의 이유, 진단 대상인 "열린 트랜잭션"의 정의 |
| MVCC·읽기 뷰 | 퍼지는 언제 언두를 지울 수 있는가 | 가장 오래된 읽기 뷰가 정리 가능 범위를 결정 |
| 언두 로그·롤백 세그먼트 | 언두 로그가 하는 두 가지 일 / 버전 체인은 어떻게 이어지는가: 행 헤더의 숨은 필드 / 언두 테이블스페이스 크기 관리 | 이전 값이 저장되는 위치와 파일 증가의 원인 |
| 삭제 표시·퍼지 | 퍼지는 언제 언두를 지울 수 있는가 / 퍼지 지연이 일으키는 증상 | 정리가 밀리면 생기는 읽기 지연과 공간 증가 |

## 언두 로그가 하는 두 가지 일

언두 로그의 용도는 크게 둘입니다. 첫째는 앞서 기반 기술에서 본 롤백입니다. 트랜잭션 도중 오류가 나거나 애플리케이션이 `ROLLBACK`을 호출하면, InnoDB는 그 트랜잭션이 남긴 언두 기록을 역순으로 적용해서 행을 원래대로 되돌립니다. 둘째는 일관된 읽기입니다. 다른 트랜잭션이 이미 바꾼 행을 내 읽기 뷰 시점의 값으로 보여 주려면, 언두 체인을 따라 내 시점에 맞는 버전을 찾습니다.

```sql
-- 세션 A: 읽기 뷰를 만들고 열어 둔다 (REPEATABLE READ 기본값)
START TRANSACTION;
SELECT balance FROM account WHERE id = 1;   -- 예: 1000

-- 세션 B: 같은 행을 바꾸고 커밋
UPDATE account SET balance = 900 WHERE id = 1;
COMMIT;

-- 세션 A: 다시 읽어도 여전히 1000이 보인다
SELECT balance FROM account WHERE id = 1;   -- 1000 (언두에서 복원한 값)
```

위 예에서 세션 A가 1000을 계속 볼 수 있는 이유는 세션 B의 변경 직전 값 1000이 언두 로그에 남아 있기 때문입니다. 세션 A가 `COMMIT`하기 전까지 이 언두 기록은 지울 수 없습니다. 반대로 세션 A가 종료되고 다른 읽기 뷰가 이 이력을 필요로 하지 않으면 퍼지가 지울 수 있게 됩니다.

언두는 종류도 나뉩니다. `INSERT`가 만든 언두는 새 행이 어떤 다른 트랜잭션에게도 "이전 버전"으로 보일 일이 없으므로 커밋 즉시 버려도 됩니다. 반면 `UPDATE`와 `DELETE`가 만든 언두는 다른 읽기 뷰가 이전 버전을 필요로 할 수 있어서 커밋 후에도 남겨 두었다가 퍼지가 정리합니다. 그래서 HLL을 키우는 것은 주로 갱신·삭제 중심 워크로드입니다.

| 구분 | INSERT 언두 | UPDATE·DELETE 언두 |
|---|---|---|
| 롤백에 쓰이는가 | 예 | 예 |
| 커밋 후 MVCC에 필요한가 | 아니오 | 예, 읽기 뷰가 남아 있는 동안 |
| 커밋 후 처리 | 즉시 해제 가능 | 퍼지 대상으로 큐에 쌓임 |
| HLL 증가 기여 | 거의 없음 | 큼 |

<figure class="article-figure"><img src="{{ '/assets/images/mysql-innodb-undo-purge-history-list.svg' | relative_url }}" alt="행 갱신 시 언두 로그에 이전 버전이 쌓이고, 가장 오래된 읽기 뷰가 있는 동안 퍼지 스레드가 앞부분만 정리하며 History List Length가 커지는 흐름"><figcaption>그림. 갱신이 언두 이력을 만들고, 오래된 읽기 뷰가 퍼지 범위를 막아 History List Length가 커지는 구조. 이미지 출처: 직접 제작</figcaption></figure>

## 퍼지는 언제 언두를 지울 수 있는가

퍼지 스레드는 단순한 규칙을 따릅니다. 현재 시스템에서 열려 있는 모든 읽기 뷰 가운데 **가장 오래된 읽기 뷰**보다 먼저 커밋된 변경의 언두 기록은 지울 수 있고, 그 뒤의 것은 남겨야 합니다. 앞서 기반 기술에서 본 "읽기 뷰가 기준선 역할을 한다"는 개념이 여기서 곧바로 쓰입니다. 즉 아무리 빠른 퍼지 스레드가 여러 개 있어도, 가장 오래된 읽기 뷰가 뒤로 가지 않으면 그 뒤의 이력은 하나도 지울 수 없습니다.

쉬운 비유를 들어 보겠습니다. 회사 공용 게시판에 공지 개정본이 쌓이는데, 어떤 직원이 "나는 오늘 아침 판으로 끝까지 일한다"고 선언했다면, 그 아침 판 이후의 모든 개정본을 지울 수 없습니다. 그 직원 한 명이 퇴근하기 전까지는 게시판 정리 담당자가 아무리 많아도 소용이 없습니다. 한 사람이 정리 범위를 막는 구조입니다.

```sql
-- 읽기 뷰는 첫 일관된 읽기에서 만들어진다.
-- 아래 두 방식은 읽기 뷰 시작 시점이 다르다.
START TRANSACTION;                          -- 아직 읽기 뷰 없음
SELECT 1;                                   -- 이 시점에 읽기 뷰 생성 (트랜잭션 본격 시작)

START TRANSACTION WITH CONSISTENT SNAPSHOT; -- 시작 즉시 읽기 뷰 생성
```

`REPEATABLE READ`에서는 트랜잭션 전체가 하나의 읽기 뷰를 유지하므로 오래 열린 트랜잭션의 영향이 큽니다. `READ COMMITTED`에서는 문장마다 새 읽기 뷰를 만들기 때문에, 같은 오래 열린 세션이어도 문장 사이에 읽기 뷰가 갱신되어 퍼지를 덜 막습니다. 다만 격리 수준 변경은 애플리케이션 동작(반복 읽기 보장 여부, 갭 락 동작)을 바꾸므로 HLL 때문에만 바꾸는 선택은 아닙니다.

```sql
-- 현재 격리 수준 확인 (MySQL 8.0 이상)
SELECT @@transaction_isolation;
-- REPEATABLE-READ 예시
```

퍼지 동작은 몇 가지 시스템 변수로 조절됩니다. 아래 표는 공식 문서 기준의 대표 변수입니다. 기본값과 허용 범위는 버전마다 다를 수 있으니 사용하는 버전의 문서에서 확인하세요.

| 변수 | 의미 | 조정할 때 주의점 |
|---|---|---|
| `innodb_purge_threads` | 퍼지를 수행하는 스레드 수 | 늘려도 가장 오래된 읽기 뷰가 막고 있으면 효과 없음 |
| `innodb_purge_batch_size` | 한 번에 처리하는 언두 레코드 묶음 크기 | 크게 하면 처리량은 늘지만 순간 부하가 커질 수 있음 |
| `innodb_max_purge_lag` | 퍼지가 뒤처지면 DML을 의도적으로 지연시키는 임계값 | 서비스 쓰기 지연으로 이어지므로 신중히 설정 |
| `innodb_max_purge_lag_delay` | 위 지연의 최대 시간(마이크로초) | 상한 설정 없이 두면 쓰기 지연이 길어질 수 있음 |

특히 `innodb_max_purge_lag`는 "퍼지가 밀리면 쓰는 쪽을 늦춰서 따라잡게 한다"는 보호 장치입니다. 하지만 근본 원인이 오래 열린 트랜잭션이라면 쓰기만 느려지고 퍼지는 여전히 진행되지 못합니다. 그래서 이 변수는 최후의 안전망이지 해결책이 아닙니다.

## History List Length 읽는 법

History List Length는 퍼지 대기 중인 언두 로그 묶음의 수입니다. 두 가지 경로로 확인합니다. 하나는 `SHOW ENGINE INNODB STATUS`의 `TRANSACTIONS` 구역이고, 다른 하나는 `information_schema.INNODB_METRICS` 테이블입니다. 후자는 쿼리로 수집하기 쉬워 모니터링에 적합합니다.

```sql
-- 방법 1: 상태 출력에서 확인 (사람이 직접 볼 때)
SHOW ENGINE INNODB STATUS\G
-- TRANSACTIONS 구역 예시 (가상의 값):
-- Trx id counter 5811234
-- Purge done for trx's n:o < 5810000 undo n:o < 0 state: running
-- History list length 2400000

-- 방법 2: 메트릭 테이블로 수집 (모니터링 용도)
SELECT NAME, COUNT, STATUS
FROM information_schema.INNODB_METRICS
WHERE NAME = 'trx_rseg_history_len';
```

`trx_rseg_history_len`은 기본으로 켜져 있는 메트릭으로 알려져 있지만, 환경에 따라 비활성일 수 있으니 `STATUS` 컬럼으로 확인하세요. 꺼져 있다면 `SET GLOBAL innodb_monitor_enable = 'trx_rseg_history_len';`로 켤 수 있습니다.

"몇 이상이면 위험하다"는 보편적인 기준은 없습니다. 쓰기가 많은 서비스에서는 평소에도 수천~수만이 흔할 수 있고, 조용한 서비스에서는 수백만이 비정상일 수 있습니다. 중요한 것은 절대값이 아니라 **추세**입니다. 평소 값 대비 계속 단조 증가하는지, 특정 시각에 급증한 뒤 줄지 않는지를 보세요.

```bash
# 1분 간격으로 HLL 추세를 기록하는 간단한 스크립트 예시 (인증 정보는 별도 옵션 파일 사용)
while true; do
  mysql --defaults-file=~/.my.cnf -N -e \
    "SELECT NOW(), COUNT FROM information_schema.INNODB_METRICS WHERE NAME='trx_rseg_history_len';" \
    >> /var/tmp/hll_trend.tsv
  sleep 60
done
```

| 관찰 패턴 | 가능한 해석 | 다음 확인 |
|---|---|---|
| 평소 수준에서 오르내림 | 정상적인 퍼지 사이클 | 기준선으로 기록 |
| 특정 시각 이후 계속 증가 | 그 시각 즈음 시작된 장기 트랜잭션 | 열린 트랜잭션 조회 |
| 증가 후 트랜잭션 종료와 함께 급감 | 장기 트랜잭션이 원인이었고 퍼지가 따라잡음 | 재발 방지 점검 |
| 트랜잭션이 없는데도 증가 | 퍼지 처리량 부족 또는 쓰기량 폭증 | 퍼지 스레드·I/O 점검 |

## 오래 열린 트랜잭션을 찾는 쿼리

HLL이 늘고 있다면 가장 먼저 열려 있는 트랜잭션을 시작 시각 순으로 봅니다. `information_schema.INNODB_TRX`는 InnoDB 안에서 현재 실행 중인 트랜잭션을 보여 줍니다. 앞서 기반 기술에서 설명했듯 트랜잭션이 "열려 있다"는 것은 아직 커밋이나 롤백하지 않았다는 뜻이고, 쿼리를 실행하지 않고 가만히 있는 `Sleep` 상태의 세션도 포함됩니다. 오히려 이런 유휴 세션이 가장 흔한 범인입니다.

```sql
-- 오래된 트랜잭션 순서로 나열하고 세션 정보와 합친다
SELECT
  t.trx_id,
  t.trx_state,
  t.trx_started,
  TIMESTAMPDIFF(SECOND, t.trx_started, NOW()) AS open_seconds,
  t.trx_rows_modified,
  t.trx_mysql_thread_id AS processlist_id,
  p.USER, p.HOST, p.DB, p.COMMAND, p.TIME AS idle_or_run_seconds,
  LEFT(p.INFO, 80) AS current_sql
FROM information_schema.INNODB_TRX t
LEFT JOIN information_schema.PROCESSLIST p
  ON p.ID = t.trx_mysql_thread_id
ORDER BY t.trx_started
LIMIT 10;
```

결과에서 `open_seconds`가 큰 행을 보고 `COMMAND`가 `Sleep`인지 확인합니다. `Sleep`이면서 트랜잭션이 열려 있다면 애플리케이션이 `COMMIT` 없이 연결을 쥐고 있다는 뜻입니다. `PROCESSLIST` 뷰는 사용 중단 예고가 있는 환경도 있으므로, 버전에 따라 `performance_schema.threads`로 대체하세요.

```sql
-- performance_schema 기반 대체 조회 (MySQL 8.0 이상)
SELECT
  t.trx_id,
  TIMESTAMPDIFF(SECOND, t.trx_started, NOW()) AS open_seconds,
  th.PROCESSLIST_USER, th.PROCESSLIST_HOST, th.PROCESSLIST_DB,
  th.PROCESSLIST_COMMAND, th.PROCESSLIST_TIME
FROM information_schema.INNODB_TRX t
JOIN performance_schema.threads th
  ON th.PROCESSLIST_ID = t.trx_mysql_thread_id
ORDER BY t.trx_started
LIMIT 10;
```

| 흔한 원인 | 증상 | 예방 방향 |
|---|---|---|
| 트랜잭션 안에서 외부 API 호출 대기 | `Sleep` 상태, 열린 시간 길다 | 외부 호출은 트랜잭션 밖으로 |
| 커넥션 풀이 `autocommit=0`인데 커밋 누락 | 풀 반납 후에도 트랜잭션 유지 | 풀 설정·반납 시 롤백 확인 |
| 대용량 배치가 한 트랜잭션 | `trx_rows_modified` 매우 큼 | 청크 단위 커밋 |
| 분석가의 콘솔 세션이 열린 채 방치 | 이름 모를 `HOST`, `Sleep` | 읽기 전용 복제본 사용, 세션 타임아웃 |
| 백업 도구의 일관된 스냅샷 | 백업 시간 동안 유지 | 백업 시간대 조정, 복제본에서 백업 |

## 퍼지 지연이 일으키는 증상

퍼지가 오래 밀리면 세 가지 증상이 겹쳐서 나타납니다. 첫째는 **읽기 지연**입니다. 갱신이 잦은 행을 읽을 때 최신 버전이 내 읽기 뷰에서 보이지 않으면 언두 체인을 한 단계씩 거슬러 올라야 하는데, 이력이 길수록 한 번의 조회에서 따라가야 할 단계가 늘어납니다. 둘째는 **삭제 표시 행의 잔존**입니다. 퍼지되지 못한 삭제 표시 행이 인덱스에 그대로 남아 범위 스캔이 불필요한 항목을 읽습니다. 셋째는 **언두 공간 증가**입니다. 언두 테이블스페이스 파일이 커지고, 한 번 커진 파일은 자동으로 작아지지 않습니다.

```sql
-- 언두 테이블스페이스 파일 크기 확인 (MySQL 8.0 이상)
SELECT TABLESPACE_NAME, FILE_NAME,
       ROUND(TOTAL_EXTENTS * EXTENT_SIZE / 1024 / 1024) AS approx_mb
FROM information_schema.FILES
WHERE FILE_TYPE = 'UNDO LOG';

-- 언두 테이블스페이스 상태 확인
SELECT NAME, STATE, SPACE_TYPE
FROM information_schema.INNODB_TABLESPACES
WHERE SPACE_TYPE = 'Undo';
```

위 쿼리의 컬럼 구성은 버전마다 다를 수 있으니, 컬럼 오류가 나면 `DESC information_schema.FILES;`로 확인해 맞추세요. 파일 크기는 "한 번이라도 커졌던 최댓값 근처"를 반영하기 때문에, HLL이 정상으로 돌아온 뒤에도 파일은 큰 채로 남을 수 있습니다.

| 증상 | 원리 | 확인 지표 |
|---|---|---|
| 읽기 지연 | 이력 체인을 길게 따라감 | 같은 쿼리의 응답 시간 추세, HLL |
| 인덱스 스캔 비효율 | 삭제 표시 행이 정리되지 않음 | 쿼리별 읽은 행 수 대비 반환 행 수 |
| 언두 파일 증가 | 정리되지 않은 이력이 계속 쌓임 | 언두 테이블스페이스 크기 추세 |
| 쓰기 지연(설정 시) | `innodb_max_purge_lag`가 DML을 늦춤 | 쓰기 응답 시간 급증 시점과 HLL 비교 |

## 언두 테이블스페이스 크기 관리

언두 파일이 커졌을 때 쓰는 도구가 **언두 테이블스페이스 축소(truncate)**입니다. MySQL 8.0부터 `innodb_undo_log_truncate`를 켜면 언두 테이블스페이스가 `innodb_max_undo_log_size`를 넘을 때 퍼지 스레드가 자동으로 비우고 줄이는 절차를 시작할 수 있습니다. 이 절차는 테이블스페이스가 둘 이상 있어야 동작하는데, 하나를 비우는 동안 다른 하나가 계속 쓰이기 때문입니다.

```sql
-- 현재 설정 확인
SHOW VARIABLES LIKE 'innodb_undo%';

-- 자동 축소 켜기 예시 (임계값은 환경에 맞게 정한다)
SET GLOBAL innodb_undo_log_truncate = ON;
SET GLOBAL innodb_max_undo_log_size = 1073741824;  -- 1GiB 예시

-- 언두 테이블스페이스 추가 (8.0 이상, 파일 경로는 환경에 맞게)
CREATE UNDO TABLESPACE undo_003 ADD DATAFILE 'undo_003.ibu';
```

중요한 한계가 하나 있습니다. 축소는 해당 테이블스페이스의 언두를 더 이상 쓰는 읽기 뷰가 없을 때만 끝낼 수 있습니다. 즉 오래 열린 트랜잭션이 남아 있으면 축소도 진행되지 못합니다. 파일을 줄이는 것보다 먼저 막고 있는 트랜잭션을 정리하는 것이 순서입니다.

```ini
# my.cnf 예시: 언두 관련 설정 (값은 가상의 시작점이며 직접 검증하세요)
[mysqld]
innodb_undo_log_truncate = ON
innodb_max_undo_log_size = 1G
innodb_purge_threads     = 4
```

| 대응 수단 | 해결하는 문제 | 해결하지 못하는 문제 |
|---|---|---|
| 장기 트랜잭션 종료 | 퍼지 차단의 원인 | 이미 커진 파일 크기 |
| `innodb_undo_log_truncate` | 커진 언두 파일 축소 | 새 장기 트랜잭션의 재발 |
| `innodb_purge_threads` 증가 | 퍼지 처리량 부족 | 읽기 뷰가 막고 있는 이력 |
| `innodb_max_purge_lag` | 쓰기 폭증 시 따라잡기 | 근본 원인, 쓰기 지연 부작용 |
| 읽기 전용 복제본에서 장시간 조회 | 원본의 읽기 뷰 장기화 | 복제본 자체의 이력 관리 |

## 장애 대응 순서: HLL이 계속 커질 때

HLL 경고가 울렸다고 가정하고, 영향이 작은 단계부터 순서대로 따라갈 수 있는 점검 흐름을 정리합니다. 이 순서는 공식 문서의 동작 원리에 근거한 제안이며, 직접 장애를 처리한 경험담이 아닙니다.

1. **추세 확인**: 지금 값이 평소 대비 얼마인지, 증가가 시작된 시각은 언제인지 기록한 수집 데이터로 확인합니다.
2. **가장 오래된 트랜잭션 확인**: 앞의 `INNODB_TRX` 조회로 `trx_started`가 가장 오래된 행의 세션·계정·마지막 쿼리를 봅니다.
3. **정상 여부 판단**: 의도된 배치나 백업인지, 방치된 세션인지 담당 팀에 확인합니다.
4. **방치 세션이면 종료 검토**: `KILL <processlist_id>`는 그 세션의 트랜잭션을 롤백시킵니다. 변경이 많았다면 롤백 자체가 오래 걸릴 수 있으니 `trx_rows_modified`를 먼저 보세요.
5. **퍼지 진행 확인**: 트랜잭션 종료 후 HLL이 줄어드는지 몇 분 간격으로 확인합니다.
6. **재발 방지**: 세션 타임아웃, 풀 설정, 배치 청크 크기, 장시간 조회의 복제본 이전을 점검합니다.

```sql
-- 4단계 직전 확인: 종료하려는 세션이 롤백할 변경량
SELECT trx_mysql_thread_id, trx_rows_modified, trx_started
FROM information_schema.INNODB_TRX
WHERE trx_mysql_thread_id = 12345;   -- 12345는 예시 번호

-- 종료는 신중하게. 롤백에 시간이 걸릴 수 있다
KILL 12345;
```

세션을 강제 종료하는 일은 서비스에 영향을 줄 수 있으므로, 운영에서는 담당자와 합의한 뒤 수행하세요. 변경 행이 매우 많은 트랜잭션을 `KILL`하면 롤백이 몇 분 이상 걸릴 수 있고, 그동안 그 세션의 락은 유지된다는 점도 고려해야 합니다.

## 버전 체인은 어떻게 이어지는가: 행 헤더의 숨은 필드

앞서 기반 기술의 「언두 로그와 롤백 세그먼트」에서 행이 언두 기록을 가리키는 포인터를 갖는다고 했습니다. 공식 문서에 따르면 InnoDB는 클러스터형 인덱스의 각 행에 숨은 필드를 붙입니다. 마지막으로 그 행을 삽입하거나 갱신한 트랜잭션의 번호를 담는 필드(`DB_TRX_ID`)와, 언두 로그 레코드를 가리키는 롤백 포인터(`DB_ROLL_PTR`)입니다. 그래서 행을 갱신할 때마다 "새 값은 인덱스의 행에, 이전 값은 언두에" 놓이고, 행에서 출발해 언두 레코드를 따라가면 과거 버전들이 줄줄이 이어집니다. 이것이 버전 체인입니다.

읽기 쿼리는 행을 만나면 먼저 `DB_TRX_ID`를 자기 읽기 뷰와 비교합니다. 그 트랜잭션이 읽기 뷰 기준선보다 먼저 커밋됐다면 현재 행을 그대로 보여 주고, 아니라면 롤백 포인터를 따라 한 칸 과거 버전으로 이동해 같은 비교를 반복합니다. 갱신이 많은 행일수록, 그리고 읽기 뷰가 오래될수록 이 이동 횟수가 늘어납니다. 이것이 앞 절 「퍼지 지연이 일으키는 증상」에서 말한 읽기 지연의 실체입니다.

```text
인덱스의 행(최신)           언두 레코드 1             언두 레코드 2
 balance=700                 balance=800               balance=1000
 DB_TRX_ID=T30   ─롤백포인터→ (T20이 바꾸기 전 값) ─→  (T10이 바꾸기 전 값)

읽기 뷰 기준선: "T15까지 커밋된 것만 보임"
 1) T30 > T15 → 보이지 않음 → 포인터를 따라 이동
 2) T20 > T15 → 보이지 않음 → 포인터를 따라 이동
 3) T10 <= T15 → 이 버전(balance=1000)을 반환
```

위 도식의 숫자는 개념 설명용 가상의 값입니다. 이 체인 중 T15 시점의 읽기 뷰가 필요로 하는 것은 가장 아래 버전까지입니다. 그 읽기 뷰가 닫히기 전에는 이 세 버전 모두 지울 수 없고, 그 사이 같은 행이 열 번 더 갱신되면 체인은 열 칸 더 길어집니다. 반대로 어떤 읽기 뷰도 T30보다 오래되지 않았다면 언두 레코드 1과 2는 퍼지 대상이 됩니다.

### 격리 수준별로 읽기 뷰가 달라지는 모습 비교

두 격리 수준에서 같은 오래 열린 세션이 퍼지에 미치는 영향이 어떻게 다른지 표로 비교합니다. 이 표는 공식 문서의 동작 설명에 근거한 개념 비교입니다.

| 항목 | REPEATABLE READ(기본) | READ COMMITTED |
|---|---|---|
| 읽기 뷰 생성 시점 | 트랜잭션의 첫 일관된 읽기 | 매 문장마다 새로 생성 |
| 유휴 세션이 퍼지를 막는 정도 | 트랜잭션이 끝날 때까지 기준선 고정 | 문장 사이에는 기준선이 고정되지 않음 |
| 같은 쿼리를 두 번 읽을 때 | 같은 결과 보장 | 중간 커밋이 반영될 수 있음 |
| 선택 시 고려할 점 | 일관성 높음, 이력 보존 비용 큼 | 이력 보존 부담은 작지만 애플리케이션 영향 검토 필요 |

```sql
-- 세션 단위로 격리 수준을 바꿔 시험하는 예 (운영에서는 영향 범위를 먼저 확인)
SET SESSION TRANSACTION ISOLATION LEVEL READ COMMITTED;
START TRANSACTION;
SELECT COUNT(*) FROM orders;   -- 이 문장의 읽기 뷰는 문장이 끝나면 의미를 잃는다
-- ... 외부 처리 ...
COMMIT;
```

다만 `READ COMMITTED`여도 트랜잭션 자체를 닫지 않고 방치하면 그 세션이 쥔 락과 다른 자원은 그대로입니다. 격리 수준은 완화책일 뿐이고, 가장 확실한 예방은 트랜잭션을 짧게 끝내는 습관입니다.

### 트랜잭션을 짧게 쓰는 애플리케이션 패턴

실무에서 가장 효과가 큰 예방은 코드 수준에서 나옵니다. 외부 호출을 트랜잭션 밖으로 빼고, 읽기만 하는 조회는 트랜잭션 없이 자동 커밋으로 처리하며, 대량 작업은 청크로 나누는 것입니다. 아래는 개념을 보여 주는 의사 코드 수준의 파이썬 예시이고, 라이브러리 이름과 시그니처는 본인 환경에 맞게 바꿔야 합니다.

```python
# 대량 삭제를 청크 단위로 커밋하는 예: 한 번에 수만 행씩만 묶는다
def purge_old_rows(conn, cutoff, chunk=5000):
    while True:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM audit_log WHERE created_at < %s LIMIT %s",
                (cutoff, chunk),
            )
            affected = cur.rowcount
        conn.commit()            # 청크마다 커밋해서 이력 보존 기간을 짧게
        if affected < chunk:
            break
```

이렇게 하면 한 트랜잭션이 만드는 언두 양과 유지 시간이 작아지고, 중간에 실패해도 롤백해야 할 범위가 작습니다. 단, 청크 사이에 다른 트랜잭션이 끼어들 수 있으므로 업무 규칙상 전체가 원자적이어야 하는 작업에는 쓰면 안 됩니다. 이 부분은 업무 요구를 먼저 확인하세요.

## 업무 예시: 야간 정산 조회가 낮 시간 응답을 늦춘 시나리오

다음은 이해를 돕기 위한 **가상 시나리오**이며 실제 운영 사례가 아닙니다. 주문 서비스가 `orders` 테이블에 하루 종일 상태 갱신을 쏟아붓고, 경영지원팀이 BI 도구로 "오늘 주문 전체를 한 번에 읽는" 정산 조회를 낮에 실행한다고 합시다. BI 도구가 `REPEATABLE READ` 트랜잭션을 열고 두 시간 동안 결과를 가공하는 동안 닫지 않으면, 두 시간치 갱신 이력이 퍼지되지 못합니다.

```sql
-- 증상 점검 1: 추세
SELECT NAME, COUNT FROM information_schema.INNODB_METRICS
WHERE NAME = 'trx_rseg_history_len';
-- 예시 출력(가상): 3200000

-- 증상 점검 2: 범인 후보
SELECT trx_id, trx_started,
       TIMESTAMPDIFF(MINUTE, trx_started, NOW()) AS open_min,
       trx_mysql_thread_id
FROM information_schema.INNODB_TRX
ORDER BY trx_started LIMIT 3;
-- 예시 출력(가상): open_min = 118, BI 서비스 계정의 세션
```

이 시나리오의 대응은 "BI 조회를 읽기 전용 복제본으로 옮기고, 원본에는 `innodb_max_purge_lag`보다 먼저 세션 타임아웃과 트랜잭션 길이 알림을 두는 것"입니다. 복제본으로 옮겨도 복제본에서의 장기 읽기는 복제본의 퍼지를 막으므로, 복제본에서도 같은 지표를 별도로 보아야 합니다. 이 구성이 실제로 효과가 있는지는 본인 환경에서 같은 쿼리로 HLL을 비교해 확인하세요.

## 진단 쿼리 모음

운영 점검표로 쓸 수 있도록 앞에서 나온 쿼리를 용도별로 모았습니다. 컬럼 이름은 8.0/8.4 기준이며, 버전 차이가 있으면 `DESC`로 확인하세요.

```sql
-- 1) HLL 현재 값
SELECT COUNT FROM information_schema.INNODB_METRICS
WHERE NAME = 'trx_rseg_history_len';

-- 2) 가장 오래된 트랜잭션 5개
SELECT trx_id, trx_state, trx_started, trx_rows_modified, trx_mysql_thread_id
FROM information_schema.INNODB_TRX
ORDER BY trx_started LIMIT 5;

-- 3) 퍼지 관련 변수 한눈에 보기
SHOW VARIABLES WHERE Variable_name IN
 ('innodb_purge_threads','innodb_purge_batch_size',
  'innodb_max_purge_lag','innodb_max_purge_lag_delay',
  'innodb_undo_log_truncate','innodb_max_undo_log_size',
  'transaction_isolation');

-- 4) 언두 테이블스페이스 목록
SELECT NAME, STATE, SPACE_TYPE FROM information_schema.INNODB_TABLESPACES
WHERE SPACE_TYPE = 'Undo';
```

## 적용 전 점검 체크리스트

- 평소 HLL 값과 일·주 단위 추세를 먼저 기록했는가
- 장기 트랜잭션 알림(예: 일정 분 이상 열린 트랜잭션)을 모니터링에 추가했는가
- 애플리케이션 커넥션 풀이 반납 시 열린 트랜잭션을 정리하는지 확인했는가
- 배치·마이그레이션이 청크 단위로 커밋하는가
- 분석·백업 용도의 장시간 조회가 원본 대신 복제본을 쓰는가
- 언두 테이블스페이스가 둘 이상이고 자동 축소 설정이 목적에 맞는가
- `KILL` 전에 롤백 비용(`trx_rows_modified`)을 확인하는 절차가 있는가

## 한계와 적용 기준 Q&A

### Q. HLL이 높으면 항상 문제인가요?

아닙니다. 쓰기가 많은 서비스에서는 평소에도 높을 수 있고, 일시적인 급증 후 스스로 내려오면 정상 범위인 경우가 많습니다. 문제는 "줄지 않고 계속 증가"하는 패턴이며, 이때가 장기 트랜잭션이나 퍼지 처리량 부족을 의심할 시점입니다.

### Q. `READ COMMITTED`로 바꾸면 해결되나요?

부분적으로 완화됩니다. 문장마다 읽기 뷰를 새로 만들어 장기 세션이 퍼지를 막는 정도가 줄어듭니다. 하지만 반복 읽기 보장이 사라지고 락 동작(갭 락 사용 여부 등)이 달라지므로, 애플리케이션 영향 검토 없이 HLL 때문에만 바꾸지 마세요.

### Q. 퍼지 스레드를 늘리면 항상 빨라지나요?

그렇지 않습니다. 퍼지가 못 지우는 원인이 "가장 오래된 읽기 뷰"라면 스레드가 많아도 소용이 없습니다. 반대로 읽기 뷰는 정상인데 쓰기량이 퍼지 처리량을 넘는 경우에는 스레드·배치 크기 조정이 도움이 될 수 있습니다. 어느 경우인지 먼저 구분하세요.

### Q. 언두 파일이 커졌는데 HLL은 정상입니다. 왜죠?

한 번 커진 파일은 HLL이 내려와도 자동으로 줄지 않기 때문입니다. 자동 축소 설정과 언두 테이블스페이스 개수를 확인하세요. 축소는 해당 파일의 언두를 쓰는 읽기 뷰가 없을 때만 끝나므로, 설정 직후 바로 줄지 않아도 이상한 것은 아닙니다.

### Q. 복제 환경에서도 같은 문제가 생기나요?

생깁니다. 복제본에서 오래 도는 조회는 복제본의 퍼지를 막고 언두를 키웁니다. 원본과 복제본 각각에서 HLL과 장기 트랜잭션을 따로 모니터링해야 합니다. 복제 지연 자체는 별도 주제이므로 기존 글 「MySQL 복제 GTID와 지연 진단」을 함께 참고하세요.

### Q. 이 글의 내용으로 운영 임계값을 정해도 되나요?

안 됩니다. 이 글에는 직접 실행한 측정값이 없고, 예시 숫자는 설명용입니다. 임계값은 본인 서비스의 평상시 HLL, 쓰기량, 허용 지연을 기준으로 정하고, 변경은 테스트 환경에서 먼저 검증하세요.

<h3 class="references-heading">참고 자료</h3>

- [MySQL 8.4 Reference Manual: InnoDB Undo Logs](https://dev.mysql.com/doc/refman/8.4/en/innodb-undo-logs.html)
- [MySQL 8.4 Reference Manual: InnoDB Multi-Versioning](https://dev.mysql.com/doc/refman/8.4/en/innodb-multi-versioning.html)
- [MySQL 8.4 Reference Manual: Purge Configuration](https://dev.mysql.com/doc/refman/8.4/en/innodb-purge-configuration.html)
- [MySQL 8.4 Reference Manual: Undo Tablespaces](https://dev.mysql.com/doc/refman/8.4/en/innodb-undo-tablespaces.html)
- [MySQL 8.4 Reference Manual: The INFORMATION_SCHEMA INNODB_TRX Table](https://dev.mysql.com/doc/refman/8.4/en/information-schema-innodb-trx-table.html)
- [MySQL 8.4 Reference Manual: The INFORMATION_SCHEMA INNODB_METRICS Table](https://dev.mysql.com/doc/refman/8.4/en/information-schema-innodb-metrics-table.html)
