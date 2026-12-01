---
layout: post
title: "MySQL 비동기 복제 구조와 GTID: 릴레이 로그·병렬 적용·복제 지연 진단 가이드"
categories: [DBA]
tags: [dba, mysql, replication, gtid, binary-log, relay-log, replication-lag, semi-sync, performance-schema]
description: "MySQL 소스-레플리카 복제가 바이너리 로그와 릴레이 로그를 거쳐 동작하는 원리를 설명합니다. GTID와 파일 위치 방식의 차이, 멀티스레드 적용, 반동기 복제, Performance Schema 기반 복제 지연 진단 쿼리와 지연 원인별 대응 기준을 정리합니다."
---

## 먼저 답하기

### Q. MySQL 복제란 무엇이고, 왜 쓰나요?

A. 복제(replication)는 한 MySQL 서버(소스, source)에서 일어난 데이터 변경을 다른 MySQL 서버(레플리카, replica)가 따라서 적용하게 하는 기능입니다. 읽기 부하를 나누고, 서버 한 대가 멈췄을 때 대체 서버를 준비하고, 백업이나 분석 쿼리를 운영 서버와 분리하려고 씁니다. 기본 복제는 **비동기(asynchronous)** 입니다. 소스는 트랜잭션을 커밋한 뒤 레플리카의 반영 여부를 기다리지 않으므로, 레플리카는 항상 소스보다 조금 늦을 수 있습니다. 이 "조금 늦음"이 복제 지연(replication lag)이며, 이 글의 진단 주제입니다.

### Q. 복제가 있으면 백업이나 시점 복구는 필요 없나요?

A. 필요합니다. 복제는 변경을 그대로 따라 하기 때문에 실수로 지운 데이터의 삭제도 레플리카에 똑같이 적용됩니다. 복제는 가용성과 읽기 분산을 위한 도구이고, 과거 시점으로 되돌리는 일은 백업과 바이너리 로그 기반 시점 복구의 몫입니다. 이미 게시한 글 「MySQL 시점 복구」에서 다룬 내용과 역할이 다르므로, 이 글에서는 복구가 아니라 복제 자체의 동작과 지연 진단에 집중합니다.

### Q. 복제 지연은 `Seconds_Behind_Source` 값 하나로 판단해도 되나요?

A. 권하지 않습니다. 이 값은 이벤트의 타임스탬프를 기준으로 계산하는 근사치라서, 장시간 트랜잭션이나 병렬 적용, 일시적인 연결 끊김 상황에서 실제 상황과 다르게 보일 수 있습니다. 이 글에서는 수신(I/O)·대기·적용 세 구간으로 나누고, GTID 집합의 차이와 Performance Schema의 시각 정보를 함께 보는 방법을 소개합니다.

## 먼저 알아둘 기반 기술

이 절은 본문을 읽는 데 필요한 사전 개념을 아래에서 위로 쌓습니다. 먼저 모든 변경의 원본이 되는 바이너리 로그를 이해하고, 로그에 무엇을 어떤 형식으로 남기는지, 트랜잭션을 구별하는 GTID, 레플리카가 로그를 받아 쓰는 스레드 구조, 병렬 적용의 의존성, 마지막으로 "지연"이 무엇의 차이인지 순서대로 정리합니다. 이 순서대로 읽으면 본문의 설정과 진단 쿼리가 각각 어느 개념을 확인하는 것인지 연결됩니다.

### 트랜잭션과 바이너리 로그

**트랜잭션(transaction)** 은 "전부 반영되거나 전부 취소되는" 작업 묶음입니다. 계좌 이체에서 출금과 입금이 한 묶음으로 처리되는 것이 대표적인 예입니다. MySQL은 커밋(COMMIT) 전까지의 변경을 InnoDB 내부 로그로 보호하고, 서버 계층에서는 커밋된 변경을 **바이너리 로그(binary log, binlog)** 에 순서대로 기록합니다. 바이너리 로그는 "어떤 행이 어떻게 바뀌었는가"를 시간순으로 적은 장부이고, 복제는 이 장부를 다른 서버가 읽어서 같은 순서로 따라 하는 방식입니다.

이 개념을 모르면 복제가 왜 "파일을 복사하는 일"이 아니라 "변경 이력을 다시 실행하는 일"인지 이해하기 어렵습니다. 소스에서 바이너리 로그가 꺼져 있거나 보존 기간이 지나 삭제되면 레플리카는 이어서 받을 수 없습니다. 이 개념은 아래 「복제의 구성과 동작」 절에서 소스가 로그를 내보내는 첫 단계로, 「복제 설정 순서」 절에서 필수 설정으로 이어집니다.

### 바이너리 로그 형식: 문장 기반과 행 기반

바이너리 로그에는 SQL 문장을 그대로 적는 **문장 기반(statement)** 과 바뀐 행의 이전·이후 값을 적는 **행 기반(row)** 방식이 있습니다. 문장 기반은 로그가 작지만 `NOW()`나 `RAND()`처럼 실행할 때마다 값이 달라지는 함수가 있으면 소스와 레플리카의 결과가 어긋날 수 있습니다. 행 기반은 로그가 커지지만 결과가 결정적이어서 현재 MySQL의 기본값이며, 대부분의 운영 환경에서 권장됩니다. 행 기반에서는 한 문장이 100만 행을 바꾸면 100만 행의 변경이 로그에 남는다는 점도 기억해야 합니다.

이 차이는 복제 지연 원인을 볼 때 직접 연결됩니다. 큰 테이블에 인덱스 없이 일괄 갱신을 하면 소스에서는 한 문장이지만 레플리카는 행마다 찾아 갱신해야 해서 훨씬 오래 걸릴 수 있습니다. 이 개념은 아래 「지연 원인 분류와 대응」 절의 대량 변경 항목에서 쓰입니다.

### 서버 식별자와 GTID

복제에서는 "이 변경이 어느 서버에서 만들어졌는가"를 구별해야 합니다. 그래서 서버마다 `server_id`라는 고유 번호를 설정합니다. 여기에 한 단계 더해, **GTID(Global Transaction Identifier, 전역 트랜잭션 식별자)** 는 커밋된 트랜잭션 하나하나에 `소스서버UUID:순번`(예: `3E11FA47-71CA-11E1-9E33-C80AA9429562:23`) 형태의 이름을 붙입니다. 택배 송장 번호처럼, 어느 서버에서 만들어진 몇 번째 트랜잭션인지가 이름에 들어 있어 레플리카가 "이미 받은 것"과 "아직 못 받은 것"을 집합 연산으로 계산할 수 있습니다.

GTID 이전에는 "바이너리 로그 파일 이름과 파일 안 위치"(예: `mysql-bin.000123`, 위치 4521)로 이어 받을 지점을 지정했습니다. 소스가 바뀌면 이 위치가 서버마다 달라서 승격(failover) 후 사람이 위치를 맞춰야 했습니다. GTID를 쓰면 `SOURCE_AUTO_POSITION=1` 하나로 레플리카가 자신이 적용한 집합을 소스에 알려 주고, 소스가 부족한 것만 보냅니다. 이 개념은 아래 「GTID와 파일 위치 방식 비교」 절과 「GTID 점검: 어디까지 적용했는가」 절로 이어집니다.

### 복제 스레드와 릴레이 로그

레플리카 안에는 하는 일이 다른 스레드가 있습니다. **I/O 스레드(receiver)** 는 소스에 접속해 바이너리 로그를 받아 레플리카 로컬의 **릴레이 로그(relay log)** 파일에 저장합니다. **SQL 스레드(applier)** 는 릴레이 로그를 읽어 실제로 데이터에 반영합니다. 받는 일과 적용하는 일을 분리해 둔 덕분에 레플리카가 느리게 적용하는 동안에도 소스의 로그를 먼저 받아 둘 수 있고, 소스가 잠깐 멈춰도 이미 받은 로그는 계속 적용할 수 있습니다.

이 구조를 알아야 "복제가 느리다"는 말이 수신이 느린 것인지, 적용이 느린 것인지 갈라 볼 수 있습니다. 수신 구간은 네트워크와 소스 쪽, 적용 구간은 레플리카의 CPU·디스크·잠금과 관련되므로 대응이 완전히 다릅니다. 이 개념은 아래 「복제의 구성과 동작」 절의 그림과 「복제 상태 점검 쿼리」 절의 두 구간 확인으로 이어집니다.

### 병렬 적용과 트랜잭션 의존성

소스에서는 수백 개의 세션이 동시에 트랜잭션을 실행하는데, 레플리카의 적용 스레드가 하나뿐이면 한 줄로 처리해야 해서 뒤처지기 쉽습니다. 그래서 MySQL은 여러 **워커(worker) 스레드** 가 서로 충돌하지 않는 트랜잭션을 동시에 적용하게 합니다. 은행 창구 여러 개가 서로 다른 고객의 업무를 동시에 처리하는 것과 비슷하지만, 같은 계좌를 건드리는 업무는 순서를 지켜야 합니다. 이처럼 같은 행을 바꾸는 트랜잭션은 소스에서의 커밋 순서대로 적용해야 하며, 이 순서 제약을 **의존성(dependency)** 이라고 합니다.

이 개념을 모르면 워커 수를 늘려도 지연이 줄지 않는 경우가 이해되지 않습니다. 소스에서 한 행을 계속 갱신하는 업무(카운터, 재고 등)는 서로 의존하므로 병렬로 적용할 수 없기 때문입니다. 이 개념은 아래 「멀티스레드 적용 설정」 절의 `LOGICAL_CLOCK`과 `WRITESET` 설명으로 이어집니다.

### 비동기와 반동기, 그리고 복제 지연의 정의

**비동기 복제** 에서 소스는 레플리카의 확인을 기다리지 않고 커밋을 끝냅니다. 빠르지만 소스가 갑자기 죽으면 아직 레플리카에 전달되지 않은 커밋이 사라질 수 있습니다. **반동기 복제(semi-synchronous replication)** 는 소스가 커밋을 응답하기 전에 최소 한 대의 레플리카가 "로그를 받았다"고 확인할 때까지 기다리는 방식으로, 데이터 유실 가능성을 줄이는 대신 커밋 지연이 늘어납니다. 두 방식 모두 "적용 완료"를 기다리지는 않는다는 점이 중요합니다.

복제 지연은 한마디로 "소스에서 커밋된 시각과 레플리카에 적용 완료된 시각의 차이"입니다. 이 차이는 수신 지연(받기까지), 대기 지연(적용 스레드가 순서를 기다리는 시간), 적용 지연(실제로 반영하는 시간)의 합으로 볼 수 있습니다. 이 개념은 아래 「반동기 복제로 유실 위험 줄이기」 절과 「복제 상태 점검 쿼리」 절의 지연 구간 분해로 이어집니다.

### 기반 개념과 본문 연결 지도

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
|---|---|---|
| 트랜잭션과 바이너리 로그 | 복제의 구성과 동작, 복제 설정 순서 | 복제의 원본 이력과 필수 소스 설정 이해 |
| 행 기반·문장 기반 형식 | 지연 원인 분류와 대응 | 대량 변경이 레플리카에서 느려지는 이유 |
| 서버 식별자와 GTID | GTID와 파일 위치 방식 비교, GTID 점검: 어디까지 적용했는가 | 이어 받을 지점을 집합으로 계산 |
| 복제 스레드와 릴레이 로그 | 복제의 구성과 동작, 복제 상태 점검 쿼리 | 수신 구간과 적용 구간 분리 진단 |
| 병렬 적용과 의존성 | 멀티스레드 적용 설정 | 워커 수와 병렬화 한계 판단 |
| 비동기·반동기와 지연의 정의 | 반동기 복제로 유실 위험 줄이기, 복제 상태 점검 쿼리 | 보장 수준 선택과 지연 구간 분해 |

## GTID와 파일 위치 방식 비교

복제 지점을 지정하는 방식은 크게 파일 위치 방식과 GTID 방식입니다. 이미 게시한 글 「MySQL 시점 복구」에서 복구 출발점 관점으로 한 번 짚었으므로, 여기서는 레플리카 운영 관점에서 어떻게 달라지는지 비교합니다.

| 비교 항목 | 파일 위치 방식 | GTID 방식 |
|---|---|---|
| 이어 받을 지점 | 로그 파일명과 위치를 사람이 지정 | 레플리카가 적용한 GTID 집합으로 자동 계산 |
| 승격·소스 교체 | 서버마다 위치가 달라 수동 계산 필요 | `SOURCE_AUTO_POSITION=1`로 새 소스에서 이어 받기 |
| 중복·누락 점검 | 위치 비교로 추정 | 집합 차이로 확인 가능 |
| 사전 조건 | 낮음 | 모든 서버에서 GTID 모드 활성화, 일관성 제약 준수 |
| 제약 | 거의 없음 | 일부 문장(비트랜잭션 테이블 혼용, 임시 테이블 생성 등) 제한 |
| 적합한 경우 | 단순 구성, 기존 환경 유지 | 서버가 여럿이고 승격·재구성이 잦은 환경 |

GTID가 항상 정답은 아닙니다. 켜려면 `enforce_gtid_consistency`로 일부 문장을 막아야 하고, 이미 운영 중인 복제를 GTID로 바꾸는 절차는 순서를 지켜야 합니다. 그래도 서버 대수가 늘고 장애 시 소스를 교체하는 일이 있다면, 사람이 위치를 계산하다 생기는 실수를 줄여 주므로 GTID를 우선 검토할 만합니다.

## 복제의 구성과 동작

아래 그림은 소스에서 커밋된 트랜잭션이 레플리카에 적용되기까지의 경로와, 지연이 생길 수 있는 세 지점을 보여 줍니다. 앞서 기반 기술에서 본 I/O 스레드와 릴레이 로그, 워커의 병렬 적용이 각각 그림의 어느 칸인지 대응해서 읽어 보세요.

<figure class="article-figure"><img src="{{ '/assets/images/mysql-replication-gtid-flow.svg' | relative_url }}" alt="소스의 바이너리 로그를 레플리카 I/O 스레드가 받아 릴레이 로그에 저장하고, 코디네이터가 여러 워커 스레드에 트랜잭션을 배분해 적용하는 MySQL 복제 흐름과 지연 지점 세 곳"><figcaption>그림. 소스의 바이너리 로그가 레플리카의 릴레이 로그를 거쳐 워커 스레드로 적용되는 흐름과 지연이 생기는 세 지점(수신·대기·적용). 이미지 출처: 직접 제작</figcaption></figure>

동작을 단계로 풀면 이렇습니다. 먼저 소스에서 트랜잭션이 커밋되면 GTID가 붙어 바이너리 로그에 기록됩니다. 레플리카의 I/O 스레드는 소스에 일반 클라이언트처럼 접속한 뒤 "이 GTID 집합 이후의 로그를 달라"고 요청해 받은 내용을 릴레이 로그에 씁니다. 코디네이터 스레드는 릴레이 로그를 읽어 의존성을 판단하고, 서로 충돌하지 않는 트랜잭션을 워커에 나눠 줍니다. 워커는 각자 트랜잭션을 적용하고, 설정에 따라 소스에서의 커밋 순서를 유지하며 커밋합니다.

여기서 중요한 점은 레플리카도 자기 바이너리 로그를 만들 수 있다는 것입니다. `log_replica_updates`(8.0 기본 켜짐)가 켜져 있으면 레플리카에서 적용한 변경도 자기 바이너리 로그에 기록되어, 레플리카 아래에 또 다른 레플리카를 연결하는 연쇄 구성이나 승격 후 새 소스로 쓰는 일이 가능합니다.

## 복제 설정 순서

아래는 GTID 방식의 소스-레플리카를 새로 구성할 때의 핵심 설정과 명령 예시입니다. 설정 변수 이름은 MySQL 8.0.26 이후의 `source`/`replica` 용어 기준이며, 이전 버전에서는 `master`/`slave` 이름을 쓰므로 운영 중인 버전의 공식 문서를 먼저 확인하세요. 이 글의 예시는 공식 문서의 문법과 동작 설명을 바탕으로 구성한 것이며, 제가 특정 운영 환경에서 직접 실행해 측정한 결과가 아닙니다.

```ini
# 소스 서버 my.cnf (구조 예시)
[mysqld]
server_id                = 101
log_bin                  = mysql-bin
binlog_format            = ROW
gtid_mode                = ON
enforce_gtid_consistency = ON
sync_binlog              = 1
innodb_flush_log_at_trx_commit = 1
binlog_expire_logs_seconds = 604800   # 7일. 레플리카가 이 안에 따라잡을 수 있어야 함
```

```ini
# 레플리카 서버 my.cnf (구조 예시)
[mysqld]
server_id                = 102          # 소스와 반드시 달라야 함
gtid_mode                = ON
enforce_gtid_consistency = ON
read_only                = ON
super_read_only          = ON           # 관리자 계정의 실수 쓰기도 차단
relay_log_recovery       = ON           # 비정상 종료 후 릴레이 로그를 버리고 소스에서 다시 받음
```

소스에는 복제 전용 계정을 만들고, 레플리카에서 소스를 지정한 뒤 시작합니다. 비밀번호는 예시 문구이며 실제 값은 비밀 관리 도구로 주입해야 합니다.

```sql
-- 소스에서: 복제 전용 최소 권한 계정
CREATE USER 'repl'@'10.0.%' IDENTIFIED BY '<<비밀번호는 비밀 저장소에서>>';
GRANT REPLICATION SLAVE ON *.* TO 'repl'@'10.0.%';

-- 레플리카에서: 소스 지정과 시작 (GTID 자동 위치)
CHANGE REPLICATION SOURCE TO
  SOURCE_HOST = '10.0.1.11',
  SOURCE_PORT = 3306,
  SOURCE_USER = 'repl',
  SOURCE_PASSWORD = '<<비밀번호는 비밀 저장소에서>>',
  SOURCE_AUTO_POSITION = 1,
  SOURCE_SSL = 1;
START REPLICA;
```

새 레플리카를 만들 때는 소스의 전체 백업을 레플리카에 복원한 뒤 `START REPLICA`를 실행하는 것이 일반적입니다. 백업 안에 포함된 GTID 집합(`gtid_purged`)이 올바르게 설정되어 있어야 이미 포함된 트랜잭션을 다시 받지 않습니다. 백업 도구가 이 정보를 자동으로 처리하는지, 수동으로 `SET @@GLOBAL.gtid_purged`를 지정해야 하는지 사용하는 도구의 문서로 확인하세요.

## 복제 상태 점검 쿼리

복제 상태를 볼 때 가장 먼저 쓰는 명령은 `SHOW REPLICA STATUS`입니다. 다만 출력이 길고 필드가 섞여 있어, 수신과 적용을 분리해 보려면 Performance Schema의 복제 테이블이 더 명확합니다. 먼저 빠른 확인입니다.

```sql
-- 레플리카에서: 핵심 필드만 눈으로 확인 (세로 출력)
SHOW REPLICA STATUS\G
-- 먼저 볼 필드
--   Replica_IO_Running / Replica_SQL_Running : 둘 다 Yes 여야 정상
--   Seconds_Behind_Source                    : 근사치. 단독 판단 금지
--   Last_IO_Error / Last_SQL_Error           : 정지 원인
--   Retrieved_Gtid_Set / Executed_Gtid_Set   : 받은 집합과 적용한 집합
```

수신이 막혔는지부터 확인합니다. 아래 쿼리는 I/O 스레드의 연결 상태와 마지막으로 큐에 넣은 트랜잭션을 보여 줍니다.

```sql
SELECT SERVICE_STATE, LAST_ERROR_MESSAGE, LAST_HEARTBEAT_TIMESTAMP,
       RECEIVED_TRANSACTION_SET
  FROM performance_schema.replication_connection_status;
```

다음은 적용 구간입니다. 워커별로 마지막에 적용한 트랜잭션의 원본 커밋 시각, 레플리카 도착 시각, 적용 종료 시각이 기록되어 있어, 이 값들의 차이로 "어디서 시간이 걸렸는지"를 분해해 볼 수 있습니다.

```sql
SELECT WORKER_ID, SERVICE_STATE,
       LAST_APPLIED_TRANSACTION AS last_gtid,
       TIMESTAMPDIFF(MICROSECOND,
         LAST_APPLIED_TRANSACTION_ORIGINAL_COMMIT_TIMESTAMP,
         LAST_APPLIED_TRANSACTION_END_APPLY_TIMESTAMP)  / 1000 AS total_lag_ms,
       TIMESTAMPDIFF(MICROSECOND,
         LAST_APPLIED_TRANSACTION_IMMEDIATE_COMMIT_TIMESTAMP,
         LAST_APPLIED_TRANSACTION_END_APPLY_TIMESTAMP)  / 1000 AS applier_side_ms,
       LAST_ERROR_MESSAGE
  FROM performance_schema.replication_applier_status_by_worker
 ORDER BY WORKER_ID;
```

해석 방법은 다음과 같습니다. `total_lag_ms`는 소스에서 커밋된 때부터 레플리카에서 적용이 끝난 때까지의 전체 지연이고, `applier_side_ms`는 이 중 레플리카 쪽에서 쓴 시간입니다. 전체가 큰데 레플리카 쪽이 작다면 수신이나 소스 쪽 대기가 원인일 가능성이 있고, 레플리카 쪽이 크다면 적용 자체(디스크, 잠금, 인덱스 없음)를 의심합니다. 이 컬럼들은 MySQL 8.0 이후 버전에서 제공되며, 사용하는 버전의 컬럼 존재 여부를 `DESCRIBE performance_schema.replication_applier_status_by_worker;`로 확인하세요. 아래는 이 쿼리가 반환할 수 있는 값의 모양을 보여 주는 가상의 출력입니다.

```text
+-----------+--------------+------------------------------------------+--------------+-----------------+
| WORKER_ID | SERVICE_STATE| last_gtid                                | total_lag_ms | applier_side_ms |
+-----------+--------------+------------------------------------------+--------------+-----------------+
|         1 | ON           | 3E11FA47-71CA-11E1-9E33-C80AA9429562:910 |         42.1 |            38.0 |
|         2 | ON           | 3E11FA47-71CA-11E1-9E33-C80AA9429562:911 |       5120.7 |          5101.3 |
|         3 | ON           | 3E11FA47-71CA-11E1-9E33-C80AA9429562:908 |         40.5 |            37.2 |
|         4 | ON           | 3E11FA47-71CA-11E1-9E33-C80AA9429562:909 |         41.0 |            36.9 |
+-----------+--------------+------------------------------------------+--------------+-----------------+
(위 값은 설명용으로 만든 가상의 예시이며 실제 측정 결과가 아닙니다)
```

가상의 예시처럼 한 워커만 수 초가 걸린다면, 그 워커가 큰 트랜잭션 하나를 적용하는 중일 가능성이 있습니다. 이럴 때는 `SHOW PROCESSLIST` 또는 `performance_schema.events_stages_current`로 해당 워커 스레드가 무엇을 기다리는지 이어서 확인합니다.

## GTID 점검: 어디까지 적용했는가

GTID를 쓰면 "소스가 가진 것 중 레플리카에 아직 없는 것"을 집합 뺄셈으로 계산할 수 있습니다. 반대로 레플리카에만 있는 트랜잭션(소스에 없는 변경)이 있으면 승격 시 문제가 되므로 이를 찾는 것도 같은 방식입니다.

```sql
-- 소스에서 실행한 gtid_executed 값을 변수에 붙여 넣고, 레플리카에서 비교 (값은 예시)
SET @source_set = '3E11FA47-71CA-11E1-9E33-C80AA9429562:1-950';

-- 레플리카가 아직 적용하지 못한 트랜잭션
SELECT GTID_SUBTRACT(@source_set, @@GLOBAL.gtid_executed) AS not_applied_yet;

-- 레플리카에만 있는 트랜잭션(errant transaction) 점검
SELECT GTID_SUBTRACT(@@GLOBAL.gtid_executed, @source_set) AS errant_candidate;
```

`errant_candidate` 가 비어 있지 않다면 레플리카에 직접 쓰기가 일어난 것입니다. `read_only`와 `super_read_only`를 켜 두는 이유가 이 상황을 예방하기 위해서입니다. 이미 생긴 오류 트랜잭션을 처리하는 방법은 상황마다 다르므로, 소스에서 같은 GTID를 빈 트랜잭션으로 주입하는 방식 같은 우회를 쓸 때는 공식 문서의 절차와 영향 범위를 확인하고 비운영 환경에서 먼저 시험해야 합니다. 운영 중인 서버에 바로 시도하지 마세요.

## 멀티스레드 적용 설정

레플리카의 적용 스레드를 여러 개로 늘리는 설정은 아래와 같습니다. MySQL 8.0.26 이후 이름이며, 이전에는 `slave_parallel_workers` 같은 이름을 썼습니다. 기본값은 버전에 따라 다르므로 현재 값을 먼저 확인합니다.

```sql
SHOW VARIABLES WHERE Variable_name IN (
  'replica_parallel_workers', 'replica_parallel_type',
  'replica_preserve_commit_order', 'binlog_transaction_dependency_tracking');
```

```ini
# 레플리카 (구조 예시, 값은 워크로드에 맞춰 시험 후 결정)
replica_parallel_workers      = 8
replica_preserve_commit_order = ON

# 소스: 병렬화 가능 범위를 넓히는 의존성 추적 방식
binlog_transaction_dependency_tracking = WRITESET
```

`replica_parallel_type`의 기본값인 `LOGICAL_CLOCK`은 8.4 문서에서 이미 더 이상 권장되지 않는(deprecated) 변수로 표시되어 있어, 새 설정 예시에서는 명시하지 않았습니다. 현재 값은 위 조회로 확인하세요. `LOGICAL_CLOCK`은 소스에서 같은 시점에 함께 커밋 준비 중이던 트랜잭션을 병렬 적용 후보로 보는 방식입니다. `WRITESET`은 한 걸음 더 나아가, 트랜잭션이 바꾼 행의 식별 값(writeset)이 서로 겹치지 않으면 시간상 떨어져 있어도 병렬로 적용할 수 있게 해 병렬화 폭을 넓힙니다. `replica_preserve_commit_order`를 켜면 레플리카에서도 소스와 같은 커밋 순서가 보존되어, 읽기 부하가 붙은 레플리카가 소스에서는 없던 "중간 상태"를 보는 일을 줄여 줍니다. 대신 순서를 맞추느라 대기가 늘 수 있습니다.

| 설정 | 기대 효과 | 주의할 점 |
|---|---|---|
| `replica_parallel_workers` 증가 | 서로 독립적인 트랜잭션을 동시에 적용 | CPU·I/O 여유가 있어야 하며, 같은 행을 갱신하는 업무는 병렬화되지 않음 |
| `LOGICAL_CLOCK` | 소스에서 동시에 커밋한 묶음 병렬화 | 소스의 동시성이 낮으면 효과 작음 |
| `WRITESET` 의존성 추적 | 겹치지 않는 변경은 시간 간격이 있어도 병렬화 | 소스 쪽 추가 메모리·CPU 사용, 버전별 제약 확인 |
| `replica_preserve_commit_order=ON` | 소스와 같은 커밋 순서 보장 | 일부 상황에서 지연이 소폭 늘 수 있음 |

워커 수는 "많을수록 좋다"가 아닙니다. 한 행을 계속 갱신하는 카운터형 업무가 대부분이라면 병렬화가 거의 안 되고, 반대로 서로 다른 고객의 주문을 넣는 업무라면 큰 효과가 있을 수 있습니다. 적용해 보기 전에 `replication_applier_status_by_worker`에서 워커들이 고르게 일하는지, 한 워커에만 몰리는지 먼저 관찰하세요.

## 반동기 복제로 유실 위험 줄이기

반동기 복제는 소스가 커밋 응답 전에 레플리카 한 대 이상이 로그를 받았다는 확인(acknowledge)을 기다리게 합니다. 소스가 갑자기 죽어도, 확인을 받은 트랜잭션은 최소 한 레플리카에 이미 도착해 있어 승격 후 유실될 가능성이 줄어듭니다. 그러나 "적용"까지 기다리는 것은 아니며, 응답이 늦거나 오지 않으면 타임아웃 후 비동기로 되돌아가는 동작이 있어 보장이 절대적이지 않습니다.

```sql
-- 소스 (MySQL 8.0.26 이후 플러그인 이름 기준, 버전별 문서 확인)
INSTALL PLUGIN rpl_semi_sync_source SONAME 'semisync_source.so';
SET GLOBAL rpl_semi_sync_source_enabled = 1;
SET GLOBAL rpl_semi_sync_source_wait_for_replica_count = 1;
SET GLOBAL rpl_semi_sync_source_timeout = 1000;   -- 밀리초. 초과하면 비동기로 전환

-- 레플리카
INSTALL PLUGIN rpl_semi_sync_replica SONAME 'semisync_replica.so';
SET GLOBAL rpl_semi_sync_replica_enabled = 1;
STOP REPLICA IO_THREAD; START REPLICA IO_THREAD;  -- 적용을 위해 I/O 스레드 재시작

-- 상태 확인
SHOW STATUS LIKE 'Rpl_semi_sync_source_%';
```

| 선택지 | 유실 가능성 | 커밋 지연 | 적합한 경우 |
|---|---|---|---|
| 비동기 | 소스 장애 시 미전달 커밋이 사라질 수 있음 | 가장 작음 | 읽기 분산 중심, 약간의 유실을 감수할 수 있는 업무 |
| 반동기 | 수신 확인된 커밋은 레플리카에 존재 | 왕복 시간만큼 증가 | 주문·결제처럼 유실을 줄여야 하는 업무 |
| 그룹 기반(Group Replication, Galera 등) | 합의·인증 기반으로 더 강한 일관성 | 쓰기 경로에 합의 비용 | 자동 장애 전환과 일관성이 최우선인 구성 |

다른 구조인 Galera 클러스터는 이미 게시한 글 「MariaDB Galera Cluster」에서 다루었으므로, 여기서는 비교 목적으로만 표에 넣었습니다. 반동기 복제의 타임아웃을 너무 짧게 잡으면 사실상 비동기와 같아지고, 너무 길게 잡으면 레플리카 장애가 소스의 쓰기 지연으로 번집니다. 이 값은 네트워크 왕복 시간과 업무가 허용하는 커밋 지연을 근거로 정해야 합니다.

## 지연 원인 분류와 대응

복제 지연은 하나의 원인이 아니라 여러 원인이 겹칠 수 있습니다. 아래 표처럼 "어느 구간이 늘었는가"로 먼저 분류하면 엉뚱한 곳에 설정을 바꾸는 일을 줄일 수 있습니다.

| 늘어난 구간 | 의심되는 원인 | 확인 방법 | 대응 방향 |
|---|---|---|---|
| ① 수신 | 네트워크 대역폭·왕복 지연, 소스의 대용량 로그 | `replication_connection_status` 상태, 네트워크 모니터링 | 네트워크 점검, 대량 변경을 작은 배치로 분할, 로그 압축 사용 검토 |
| ② 대기 | 한 행을 반복 갱신하는 의존성, 코디네이터 병목, 커밋 순서 대기 | 워커별 적용 분포, 병렬 설정 확인 | 의존성 추적 방식 조정, 갱신 패턴을 업무 차원에서 분산 |
| ③ 적용 | 레플리카의 디스크 쓰기 한계, 인덱스 없는 대량 갱신, 레플리카에서 도는 무거운 조회와의 잠금 경쟁 | 워커 스레드의 대기 상태, 디스크·CPU 지표, 실행 계획 | 기본 키 확보, 레플리카 사양 점검, 무거운 조회 분리 |

특히 행 기반 로그에서 **기본 키(primary key)가 없는 테이블** 은 레플리카가 변경 대상 행을 찾으려고 테이블 전체를 훑을 수 있어 적용이 매우 느려질 수 있습니다. 복제 대상 테이블에 기본 키가 있는지 점검하는 쿼리를 남깁니다.

```sql
-- 기본 키가 없는 일반 테이블 찾기 (복제 적용 지연 위험 후보)
SELECT t.TABLE_SCHEMA, t.TABLE_NAME
  FROM information_schema.TABLES t
  LEFT JOIN information_schema.TABLE_CONSTRAINTS c
    ON c.TABLE_SCHEMA = t.TABLE_SCHEMA
   AND c.TABLE_NAME   = t.TABLE_NAME
   AND c.CONSTRAINT_TYPE = 'PRIMARY KEY'
 WHERE t.TABLE_TYPE = 'BASE TABLE'
   AND t.TABLE_SCHEMA NOT IN ('mysql','sys','information_schema','performance_schema')
   AND c.CONSTRAINT_NAME IS NULL;
```

대량 변경은 소스에서 한 번에 수백만 행을 갱신하지 않고 1만 행 내외로 나눠 커밋하면 레플리카의 적용 단위가 작아집니다. 단위 크기는 업무와 서버 사양에 따라 달라지므로 비운영 환경에서 지연 변화를 관찰하며 정해야 합니다.

```sql
-- 배치 갱신 예: 조건과 LIMIT으로 나눠 반복 (애플리케이션 또는 프로시저에서 반복 호출)
UPDATE orders
   SET status = 'ARCHIVED'
 WHERE status = 'DONE' AND created_at < '2026-01-01'
 LIMIT 10000;
-- 영향 행이 0이 될 때까지 반복하며, 반복 사이에 복제 지연을 확인
```

복제 지연은 한 번 고쳤다고 끝나지 않습니다. 업무가 바뀌면 병렬화 가능성도 바뀝니다. 예를 들어 새 기능이 모든 주문에서 하나의 통계 행을 갱신하도록 바뀌면, 이전에는 잘 병렬화되던 워크로드가 갑자기 한 줄로 서게 됩니다. 그래서 배포 후 평소와 다른 지연 패턴이 나타나면 코드 변경 이력과 함께 워커별 적용 분포를 비교하는 습관이 필요하고, 새 기능의 갱신 패턴을 설계 단계에서 레플리카 관점으로 한 번 더 검토하는 것이 좋습니다.

## 지연을 알림으로 만들기

지연을 숫자 하나로 알림 걸면 순간적인 튐에 자주 울립니다. "N분 동안 임곗값을 초과한 상태가 지속되면 알림"처럼 지속 시간을 조건에 넣고, 복제 스레드가 멈춘 상태(`SERVICE_STATE`가 OFF)는 지연 알림과 구분해 즉시 알리는 편이 좋습니다. 아래는 모니터링 시스템에 주기 수집을 시킬 수 있는 점검 쿼리 예시입니다.

```sql
-- 스레드 정지·오류 여부 (즉시 알림 대상)
SELECT 'io' AS part, SERVICE_STATE, LAST_ERROR_MESSAGE
  FROM performance_schema.replication_connection_status
UNION ALL
SELECT CONCAT('worker-', WORKER_ID), SERVICE_STATE, LAST_ERROR_MESSAGE
  FROM performance_schema.replication_applier_status_by_worker
 WHERE SERVICE_STATE <> 'ON' OR LAST_ERROR_NUMBER <> 0;
```

알림 임곗값은 업무가 허용하는 데이터 신선도에서 거꾸로 정합니다. 예를 들어 "읽기 전용 화면이 최대 몇 초 오래된 데이터를 보여도 되는가"가 정해지면, 그 값을 넘는 상태가 일정 시간 지속될 때 알립니다. 그 기준이 없다면 먼저 평상시 지연의 분포를 일정 기간 수집해 기준선을 만드는 것이 좋습니다.

## 업무 예시: 읽기 화면이 옛 데이터를 보여 줄 때

온라인 주문 서비스에서 주문을 소스에 쓰고, 주문 내역 화면은 레플리카에서 읽는다고 가정해 보겠습니다. 고객이 주문한 직후 내역 화면을 열었는데 방금 주문이 보이지 않는다는 문의가 들어왔습니다. 이것은 가상의 시나리오이며, 확인 순서의 예시입니다.

먼저 복제 스레드가 둘 다 `ON`인지 확인해 정지 문제를 배제합니다. 다음으로 워커별 `total_lag_ms`를 보고 전체가 고르게 큰지, 특정 워커만 큰지 구분합니다. 특정 워커만 길다면 큰 트랜잭션 하나를 적용 중일 가능성이 있어, 같은 시각에 소스에서 대량 갱신 작업(예: 배치 정산)이 있었는지 작업 일정과 대조합니다. 고르게 크다면 수신 구간이나 레플리카의 자원 부족을 의심해 네트워크와 디스크 지표를 봅니다.

대응은 두 갈래입니다. 근본 대응은 위에서 본 대량 변경 분할이나 기본 키 보강 같은 원인 제거이고, 애플리케이션 차원의 대응은 "방금 쓴 사용자의 직후 조회는 소스에서 읽는다"처럼 읽기 일관성이 필요한 경로를 분리하는 것입니다. MySQL에는 특정 GTID가 적용될 때까지 레플리카에서 기다리는 `WAIT_FOR_EXECUTED_GTID_SET()` 함수도 있어, 쓰기 직후 반환된 GTID를 이용해 일관성이 필요한 조회만 기다리게 하는 설계를 검토할 수 있습니다. 다만 기다리는 시간만큼 응답이 늦어지므로 타임아웃을 두고 소스로 되돌아가는 경로를 함께 설계해야 합니다.

## 한계와 적용 기준 Q&A

### Q. 레플리카를 늘리면 쓰기 성능도 좋아지나요?

A. 아닙니다. 모든 쓰기는 소스에서 처리되고 레플리카는 같은 변경을 따라 적용할 뿐입니다. 레플리카는 읽기를 분산하는 데 도움이 되지만, 쓰기 병목은 소스의 구조(트랜잭션 설계, 인덱스, 샤딩 같은 분할)로 풀어야 합니다. 오히려 레플리카가 늘면 소스가 로그를 보내는 부담이 조금씩 늘어납니다.

### Q. 반동기 복제를 켜면 데이터를 절대 잃지 않나요?

A. 절대적이지 않습니다. 확인 대기가 타임아웃되면 비동기로 전환되고, 확인은 "적용 완료"가 아니라 "수신"까지입니다. 유실을 최소화하려면 반동기와 함께 소스의 `sync_binlog=1`, `innodb_flush_log_at_trx_commit=1` 같은 영속성 설정, 정기적인 승격 연습이 필요합니다. 더 강한 보장이 필요하면 그룹 기반 복제를 비교 검토하세요.

### Q. 기존에 파일 위치로 운영 중인 복제를 GTID로 바꿔야 하나요?

A. 승격과 서버 교체가 잦거나 서버 대수가 많아 위치 계산 실수가 걱정된다면 검토할 만하지만, 단순한 한 쌍 구성이라면 급할 이유는 없습니다. 전환은 서버를 한 대씩 순서대로 모드를 바꾸는 절차가 필요하고, 일관성 제약 때문에 애플리케이션이 쓰는 일부 문장이 막힐 수 있습니다. 비운영 환경에서 전체 절차를 먼저 시험하세요.

### Q. 레플리카에서 잘못 쓴 데이터 때문에 복제가 멈췄습니다. 건너뛰면 되나요?

A. 건너뛰는 것은 두 서버의 데이터가 서로 달라지는 선택입니다. 오류 내용(중복 키, 존재하지 않는 행 등)을 읽어 원인을 먼저 파악하고, 데이터를 맞춘 뒤 재시작하거나 재구축하는 편이 안전합니다. 건너뛰기가 불가피하다면 어떤 트랜잭션을 왜 건너뛰었는지 기록하고, 이후 두 서버의 데이터 일치 여부를 별도 도구로 검증해야 합니다.

### Q. 이 글의 설정값을 그대로 써도 되나요?

A. 값은 구조를 보여 주는 예시입니다. 워커 수, 반동기 타임아웃, 로그 보존 기간은 업무 패턴, 하드웨어, 네트워크, MySQL 버전과 배포판(MariaDB 포함)에 따라 달라지며, MariaDB는 변수 이름과 GTID 형식이 MySQL과 다릅니다. 적용 전에 사용 중인 제품과 버전의 공식 문서를 확인하고, 운영과 비슷한 비운영 환경에서 지연 변화를 관찰한 뒤 단계적으로 적용하세요.

## 정리

MySQL 복제는 소스의 바이너리 로그를 레플리카가 릴레이 로그로 받아 적용하는 구조이고, 그 사이 수신·대기·적용 세 구간에서 지연이 생깁니다. GTID는 이어 받을 지점을 집합으로 다루게 해 승격과 점검을 쉽게 하고, 멀티스레드 적용은 독립적인 트랜잭션을 병렬로 처리해 적용 구간을 줄이며, 반동기 복제는 유실 위험을 줄이는 대신 커밋 지연을 감수하는 선택입니다. `Seconds_Behind_Source` 하나에 의존하지 말고, Performance Schema의 시각 정보와 GTID 집합 차이로 구간을 분해하는 습관을 들이면, 설정을 바꾸기 전에 원인을 정확히 가려낼 수 있습니다.

<h3 class="references-heading">참고 자료</h3>

- [MySQL 8.4 Reference Manual: Replication](https://dev.mysql.com/doc/refman/8.4/en/replication.html)
- [MySQL 8.4: Replication with Global Transaction Identifiers](https://dev.mysql.com/doc/refman/8.4/en/replication-gtids.html)
- [MySQL 8.4: GTID Concepts](https://dev.mysql.com/doc/refman/8.4/en/replication-gtids-concepts.html)
- [MySQL 8.4: Semisynchronous Replication](https://dev.mysql.com/doc/refman/8.4/en/replication-semisync.html)
- [MySQL 8.4: Replication Threads](https://dev.mysql.com/doc/refman/8.4/en/replication-threads.html)
- [MySQL 8.4: Replica Server Options and Variables](https://dev.mysql.com/doc/refman/8.4/en/replication-options-replica.html)
- [MySQL 8.4: Performance Schema Replication Tables](https://dev.mysql.com/doc/refman/8.4/en/performance-schema-replication-tables.html)
- [MySQL 8.4: Setting Up Binary Log File Position Based Replication](https://dev.mysql.com/doc/refman/8.4/en/replication-howto.html)
