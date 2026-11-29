---
layout: post
title: "Oracle 성능 진단의 출발점: DB Time·대기 이벤트·Active Session History로 느린 시간 추적하기"
categories: [DBA]
tags: [dba, oracle, ash, active-session-history, wait-event, db-time, awr, performance-diagnosis]
description: "Oracle Database가 느릴 때 어디서 시간이 쓰이는지 DB Time, 대기 이벤트와 대기 클래스, Active Session History(ASH) 표본으로 좁혀 가는 방법을 설명합니다. 조회 쿼리, 잠금 대기 재현 실습, ASH와 AWR 보고서, 라이선스와 표본 한계까지 정리합니다."
---

## 먼저 답하기

### Q. "데이터베이스가 느려요"라는 신고를 받으면 무엇부터 봐야 하나요?

A. CPU 사용률이나 특정 SQL을 짐작으로 고르기 전에, 데이터베이스가 **시간을 어디에 쓰고 있는지** 부터 봐야 합니다. Oracle은 사용자 요청을 처리하느라 세션이 소비한 시간을 **DB Time** 이라는 하나의 단위로 모으고, 이 시간이 "CPU를 쓴 시간"과 "무언가를 기다린 시간(대기 이벤트)"으로 나뉜다고 설명합니다. 그래서 느린 시간대의 DB Time이 CPU 쪽에 몰려 있는지, 디스크 읽기를 기다리는지, 잠금을 기다리는지, 커밋(commit, 변경 확정)을 기다리는지를 가르면 조사 방향이 크게 줄어듭니다. 이 글은 그 가르는 도구로 대기 이벤트와 **Active Session History(ASH, 활성 세션 이력)** 뷰를 설명합니다. 이 글의 SQL은 Oracle 공식 문서의 뷰 정의를 바탕으로 작성한 예시이며, 제가 특정 운영 데이터베이스에 직접 실행해 얻은 결과가 아닙니다. 출력 예시는 형식을 보여 주기 위한 가상의 값입니다.

### Q. ASH와 AWR 같은 기능은 누구나 마음대로 조회해도 되나요?

A. 그렇지 않습니다. ASH와 AWR(Automatic Workload Repository, 자동 작업 부하 저장소) 관련 뷰는 Oracle의 유료 옵션인 Diagnostics Pack 라이선스가 있어야 조회할 수 있는 기능으로 문서화되어 있습니다. 라이선스 없이 이 뷰를 조회하면 계약 위반이 될 수 있으므로, 먼저 라이선스 보유 여부와 관련 초기화 파라미터 설정을 확인해야 합니다. 라이선스가 없는 환경에서는 `V$SESSION`, `V$SYSTEM_EVENT` 같은 기본 동적 성능 뷰와 별도 도구를 쓰는 방법이 대안입니다. 이 글은 두 경우를 모두 다루되, ASH를 쓸 수 있는지 확인하는 방법을 먼저 제시합니다.

## 먼저 알아둘 기반 기술

이 절은 본문을 읽는 데 필요한 사전 개념을 가장 기초적인 것부터 쌓습니다. 데이터베이스 서버에서 세션이 일하는 방식(세션·프로세스·CPU 사용과 대기), 대기 이벤트와 대기 클래스라는 분류, 시간을 합산하는 DB Time과 평균 활성 세션, 동적 성능 뷰와 누적 통계의 한계, 표본 추출이라는 관측 방식, 마지막으로 잠금과 차단 세션의 개념 순서입니다. 각 소절 끝에는 본문의 어느 절로 이어지는지 적었고, 절 마지막에 연결 지도를 표로 정리했습니다.

### 세션, CPU 사용과 대기

Oracle에 접속하면 **세션(session)** 이 만들어지고, 세션이 보낸 SQL은 서버 프로세스가 처리합니다. 프로세스는 한 순간에 둘 중 한 상태에 있습니다. 하나는 CPU(Central Processing Unit, 중앙처리장치) 위에서 실제로 계산을 하는 상태이고, 다른 하나는 CPU가 아닌 무언가가 끝나기를 **기다리는** 상태입니다. 식당 주방장에 비유하면 직접 칼질을 하는 시간이 CPU 사용이고, 재료가 도착하길 기다리거나 다른 요리사가 쓰는 화구가 비기를 기다리는 시간이 대기입니다. 요리가 오래 걸릴 때 칼질이 느린 것인지 기다림이 긴 것인지 구분해야 대책이 달라집니다.

데이터베이스의 기다림에는 디스크에서 데이터 블록을 읽어 오기, 로그 파일에 변경 기록을 쓰기, 다른 세션이 잡은 행 잠금이 풀리길 기다리기 등이 있습니다. 이 구분을 모르면 본문에서 "CPU가 높지 않은데 왜 느린가"라는 질문에 답할 수 없습니다. 이 개념은 아래 「DB Time: 시간을 CPU와 대기로 나누기」 절에서 시간 분해의 바탕으로 쓰입니다.

### 대기 이벤트와 대기 클래스

Oracle은 세션이 기다리는 이유를 이름으로 분류해 **대기 이벤트(wait event)** 라고 부릅니다. 예를 들어 `db file sequential read` 는 디스크에서 데이터 블록을 한 개씩 읽는 동안의 대기이고, `log file sync` 는 커밋할 때 변경 기록이 로그 파일에 안전하게 기록되길 기다리는 대기이며, `enq: TX - row lock contention` 은 다른 트랜잭션이 잡은 행 잠금이 풀리길 기다리는 대기입니다. 이벤트는 수백 가지이므로 이를 비슷한 성격끼리 묶은 상위 분류가 **대기 클래스(wait class)** 이며, User I/O, Commit, Concurrency, Application, Configuration, Network, Idle 등이 있습니다. 병원에서 증상을 진료과로 먼저 나누고 그 안에서 세부 진단으로 들어가는 것과 같습니다.

이 개념을 모르면 뷰에 나오는 이벤트 이름이 암호처럼 보이고, 수백 개를 하나하나 외워야 한다고 오해하기 쉽습니다. 실제로는 클래스로 방향을 잡고 상위 몇 개 이벤트만 이해하면 대부분의 첫 진단이 가능합니다. 또 **유휴(Idle) 이벤트** 는 세션이 일을 기다리는 것이 아니라 사용자의 다음 요청을 기다리는 상태(예: `SQL*Net message from client`)여서 성능 문제가 아니므로 DB Time 분석에서 제외합니다. 이 개념은 아래 「대기 이벤트와 대기 클래스 읽는 법」 절에서 이벤트 해석표로 쓰입니다.

### DB Time과 평균 활성 세션(AAS)

**DB Time** 은 사용자 호출을 처리하느라 포어그라운드(foreground, 사용자 요청을 직접 처리하는) 세션이 쓴 시간의 합으로, 대략 `CPU 시간 + 비유휴 대기 시간` 입니다. 1분 동안 세션 3개가 각각 내내 일했다면 DB Time은 3분입니다. 이를 경과한 실제 시간으로 나누면 **평균 활성 세션(AAS, Average Active Sessions)** 이 됩니다. 위 예에서 3분 ÷ 1분 = 3, 즉 평균 3개의 세션이 항상 일하고 있었다는 뜻입니다. 계산대가 3개인 마트에서 평균 3명이 항상 결제 중이라면 계산대가 포화에 가깝다고 읽는 것과 같습니다.

AAS를 서버의 CPU 개수와 비교하면 부하의 크기를 가늠할 수 있습니다. 다만 AAS가 CPU 개수보다 크더라도 그것이 모두 CPU 때문인 것은 아니고, 대기로 쌓인 세션이 포함될 수 있으므로 AAS를 CPU와 대기로 다시 쪼개야 합니다. 이 개념은 아래 「DB Time: 시간을 CPU와 대기로 나누기」 절에서 시스템 수준 측정으로, 「ASH로 시간대별 부하 보기」 절에서 표본 기반 AAS 계산으로 쓰입니다.

### 동적 성능 뷰와 누적 통계의 한계

Oracle은 내부 상태를 **동적 성능 뷰(dynamic performance view)** 로 노출하며 이름이 `V$` 로 시작합니다. `V$SESSION` 은 지금 접속한 세션의 현재 상태를, `V$SYSTEM_EVENT` 는 인스턴스가 시작된 이후 이벤트별 대기를 **누적** 해서 보여 줍니다. 누적 값은 자동차의 총 주행 거리계와 같아서, 지금 이 순간 속도가 얼마인지, 어제 오후 3시에 무슨 일이 있었는지는 알려 주지 못합니다. 인스턴스가 한 달 동안 켜져 있었다면 오늘 한 시간의 문제는 한 달 평균에 묻혀 보이지 않습니다.

그래서 두 시점의 누적 값을 빼서 구간을 보거나, 구간별 이력을 따로 저장하는 장치가 필요합니다. 그 장치가 AWR 스냅샷과 ASH입니다. 이 개념을 모르면 `V$SYSTEM_EVENT` 에서 합계가 큰 이벤트가 곧 지금의 문제라고 오해할 수 있습니다. 이 개념은 아래 「누적 통계로 큰 그림 보기: V$SYSTEM_EVENT와 시간 모델」 절에서 한계와 함께 다루고, 「ASH로 시간대별 부하 보기」 절에서 해결책으로 이어집니다.

### 표본 추출: 계속 재지 않고 자주 들여다보기

모든 사건의 시작과 끝을 기록하면 정확하지만 기록 자체가 부하가 됩니다. **표본 추출(sampling)** 은 일정한 간격으로 "지금 무엇을 하고 있나"를 찍어 두고, 찍힌 횟수 비율로 전체를 추정하는 방식입니다. 교차로에 카메라가 1초마다 한 장씩 사진을 찍어 놓으면, 100장 중 70장에 정차한 차가 보인다면 시간의 대략 70%가 정체였다고 추정할 수 있고, 1초보다 짧게 지나간 차는 사진에 안 찍힐 수 있습니다. ASH가 정확히 이런 방식입니다.

표본 방식의 장점은 부하가 작고 "무엇이 시간의 큰 몫을 차지하는가"를 잘 보여 준다는 것이며, 한계는 짧은 사건을 놓치고 표본 수가 적으면 오차가 크다는 것입니다. 이 개념은 아래 「Active Session History: 매초 찍는 활성 세션 사진」 절에서 ASH의 동작 원리로, 「한계와 적용 기준 Q&A」 절에서 해석상 주의점으로 쓰입니다.

### 잠금과 차단 세션

여러 트랜잭션이 같은 데이터를 동시에 바꾸려 할 때 데이터 정합성을 지키기 위해 **잠금(lock)** 을 씁니다. Oracle은 한 행을 수정하면 그 행에 잠금을 걸고 트랜잭션이 커밋되거나 롤백될 때까지 유지하며, 같은 행을 바꾸려는 다른 세션은 기다립니다. 이때 기다리는 세션이 **대기 세션**, 잠금을 쥐고 있는 세션이 **차단 세션(blocker)** 입니다. 화장실에 한 사람이 들어가 문을 잠그고 오래 나오지 않으면 뒤 사람들이 줄을 서는 것과 같습니다. 줄 선 사람들을 아무리 관찰해도 해결되지 않고 문을 잠근 사람을 찾아야 합니다.

잠금 문제에서는 대기 세션의 SQL이 아니라 차단 세션과 그 트랜잭션이 핵심입니다. 이 개념은 아래 「실습: 행 잠금 대기를 만들고 추적하기」 절에서 차단 세션 추적으로, 「차단 세션과 대기 사슬 찾기」 절에서 쿼리로 쓰입니다.

### 기반 개념과 본문 연결 지도

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
|---|---|---|
| 세션과 CPU·대기 | DB Time: 시간을 CPU와 대기로 나누기 | 시간 분해의 기본 구분 |
| 대기 이벤트와 클래스 | 대기 이벤트와 대기 클래스 읽는 법 | 이벤트 이름으로 원인 영역 좁히기 |
| DB Time과 AAS | DB Time: 시간을 CPU와 대기로 나누기, ASH로 시간대별 부하 보기 | 부하 크기와 구성 측정 |
| 동적 성능 뷰와 누적 통계 | 누적 통계로 큰 그림 보기: V$SYSTEM_EVENT와 시간 모델 | 누적 값의 용도와 한계 |
| 표본 추출 | Active Session History: 매초 찍는 활성 세션 사진, 한계와 적용 기준 Q&A | ASH의 원리와 해석 주의 |
| 잠금과 차단 세션 | 실습: 행 잠금 대기를 만들고 추적하기, 차단 세션과 대기 사슬 찾기 | 잠금 대기 사슬의 뿌리 찾기 |

## 진단의 순서: 증상에서 원인 후보로 좁히기

성능 진단은 도구 이름부터 외우기보다 질문의 순서를 정하는 것이 중요합니다. 일반적인 흐름은 네 단계입니다. 첫째, **언제, 어느 범위에서** 느렸는지 정합니다(특정 시간대인지, 특정 업무인지, 전체인지). 둘째, 그 구간의 DB Time이 CPU와 대기 중 어디에 몰려 있는지 봅니다. 셋째, 대기라면 어떤 클래스와 이벤트인지, 그 시간을 누가(SQL·모듈·세션) 쓰는지 좁힙니다. 넷째, 원인 후보에 맞는 근거(실행 계획, 잠금 사슬, 로그 쓰기 지연 등)를 확인하고 조치한 뒤 같은 지표로 효과를 검증합니다.

이 순서를 건너뛰고 "인덱스가 없는 것 같다"며 바로 인덱스를 만드는 것을 흔히 보는데, 만약 실제 원인이 커밋 대기나 잠금 대기라면 인덱스는 문제를 해결하지 못하고 쓰기 비용만 늘립니다. 아래는 각 질문에 쓸 수 있는 도구를 정리한 표입니다. 앞서 기반 기술에서 본 누적 통계와 표본 방식을 함께 비교합니다.

| 질문 | 쓸 수 있는 근거 | 장점 | 한계 |
|---|---|---|---|
| 지금 이 순간 무슨 일이? | `V$SESSION` 현재 상태 | 라이선스 부담 없이 즉시 확인 | 순간 사진 한 장, 과거는 모름 |
| 인스턴스 전체로 시간이 어디에? | `V$SYSTEM_EVENT`, `V$SYS_TIME_MODEL` | 큰 그림, 기본 뷰 | 시작 이후 누적이라 구간 분리 어려움 |
| 방금 15분간 누가 무엇을 기다렸나? | `V$ACTIVE_SESSION_HISTORY` | 이벤트·SQL·세션 단위로 최근 구간 분석 | 메모리 버퍼 크기만큼만 보관, 표본 |
| 어제 오후에 무슨 일이? | `DBA_HIST_ACTIVE_SESS_HISTORY`, AWR 보고서 | 과거 구간 비교 | 약 10초 간격 표본, 스냅샷 보존 설정에 의존 |

## DB Time: 시간을 CPU와 대기로 나누기

가장 먼저 해볼 일은 인스턴스가 시간을 어디에 쓰는지 큰 그림을 보는 것입니다. `V$SYS_TIME_MODEL` 은 시간 모델(time model) 통계를 보여 주며 `DB time`, `DB CPU` 같은 항목이 마이크로초(100만분의 1초) 단위 누적값으로 들어 있습니다. 앞서 기반 기술에서 본 대로 누적값이므로 의미 있게 쓰려면 두 시점을 빼야 하며, 아래 쿼리는 현재 누적 비율을 보는 가장 단순한 형태입니다.

```sql
-- 시간 모델 누적값(시작 이후): DB 시간 중 CPU 비중 확인
SELECT stat_name,
       ROUND(value / 1000000, 1) AS seconds
FROM   v$sys_time_model
WHERE  stat_name IN ('DB time', 'DB CPU', 'sql execute elapsed time',
                     'parse time elapsed', 'background elapsed time')
ORDER  BY value DESC;
```

```text
STAT_NAME                       SECONDS
------------------------------ --------
DB time                         98765.4
sql execute elapsed time        91000.2
DB CPU                          42000.7
parse time elapsed               3100.9
```

위 숫자는 형식을 보여 주기 위한 가상의 값입니다. 이런 결과에서 `DB CPU` 가 `DB time` 의 절반 가까이이면 나머지 절반은 대기라는 의미로 읽을 수 있고, 그 대기가 어떤 이벤트인지는 다음 단계에서 봅니다. 구간을 보려면 같은 쿼리를 두 번 실행해 차이를 구해야 합니다. 아래는 간단한 구간 측정 방법입니다.

```sql
-- 1) 시작 시점 값을 임시 테이블에 저장
CREATE TABLE tmp_time_model_t0 AS
SELECT stat_name, value, SYSTIMESTAMP AS captured_at FROM v$sys_time_model;

-- (측정할 업무 시간 동안 대기)

-- 2) 종료 시점과의 차이 계산
SELECT t1.stat_name,
       ROUND((t1.value - t0.value) / 1000000, 1) AS delta_seconds
FROM   v$sys_time_model t1
JOIN   tmp_time_model_t0 t0 ON t0.stat_name = t1.stat_name
WHERE  t1.stat_name IN ('DB time', 'DB CPU')
ORDER  BY t1.value - t0.value DESC;
```

AAS는 이 `DB time` 차이를 경과 초로 나누면 됩니다. 예를 들어 600초 동안 `DB time` 이 증가분 2,400초라면 AAS는 4입니다. 이를 서버의 CPU 개수와 비교하되, 앞서 말한 대로 AAS 4가 모두 CPU가 아닐 수 있으므로 대기 이벤트를 이어서 봅니다. 임시 테이블 방식은 학습용이며, 운영 환경에서는 쓰기 권한이 필요하지 않은 AWR 보고서나 ASH 조회를 쓰는 편이 안전합니다.

## 대기 이벤트와 대기 클래스 읽는 법

`V$SYSTEM_EVENT` 는 인스턴스 시작 이후 이벤트별 대기 횟수와 대기 시간을 누적한 뷰입니다. 앞서 기반 기술에서 본 것처럼 유휴 클래스는 제외하고 시간이 큰 것부터 보는 것이 기본입니다. 이 결과는 "지금의 문제"가 아니라 "누적된 경향"이므로 문제 시간대를 특정할 수 없을 때 방향을 잡는 용도로 씁니다.

```sql
-- 비유휴 대기 상위 10개: 대기 클래스와 평균 대기 시간(밀리초)
SELECT *
FROM  (SELECT event,
              wait_class,
              total_waits,
              ROUND(time_waited_micro / 1000000, 1)                  AS time_waited_sec,
              ROUND(time_waited_micro / NULLIF(total_waits, 0) / 1000, 2) AS avg_ms
       FROM   v$system_event
       WHERE  wait_class <> 'Idle'
       ORDER  BY time_waited_micro DESC)
WHERE  ROWNUM <= 10;
```

```text
EVENT                              WAIT_CLASS    TOTAL_WAITS TIME_WAITED_SEC AVG_MS
---------------------------------- ------------- ----------- --------------- ------
db file sequential read            User I/O          5310022         25800.4   4.86
log file sync                      Commit            1204010          6100.8   5.07
db file scattered read             User I/O           210322          3300.1  15.69
enq: TX - row lock contention      Application          3120          2900.0 929.49
```

위 값은 가상 예시입니다. 평균 대기 시간(`avg_ms`)이 함께 있어야 합니다. 횟수가 많아 총합이 큰 것과 한 번 한 번이 느린 것은 원인이 다릅니다. 같은 `db file sequential read` 라도 평균이 1~2ms인지 20ms인지에 따라 스토리지 지연 문제인지 단지 읽기 횟수가 많은 문제인지 구분이 달라집니다. 구체적으로 몇 ms부터 문제인지는 스토리지 사양과 업무 목표에 따라 다르므로 정답처럼 외우지 말고 우리 시스템의 정상 시기 기준값을 먼저 기록해 두고 비교해야 합니다.

평균만으로는 분포가 가려지므로, 대기 시간이 어느 구간에 몰리는지는 `V$EVENT_HISTOGRAM` 으로 확인할 수 있습니다. 예를 들어 평균은 5ms인데 일부가 수백 ms로 튀는 상황은 평균에서 숨겨집니다.

```sql
SELECT event, wait_time_milli, wait_count
FROM   v$event_histogram
WHERE  event = 'log file sync'
ORDER  BY wait_time_milli;
```

대표적인 이벤트와 처음 의심해 볼 방향을 표로 정리하면 다음과 같습니다. 이는 출발점이지 결론이 아니며, 반드시 아래 절에서 다룰 근거(SQL, 세션, 객체)로 확인해야 합니다.

| 대기 클래스 | 대표 이벤트 | 의미 | 처음 확인할 것 |
|---|---|---|---|
| User I/O | `db file sequential read` | 데이터 블록을 한 개씩 읽는 대기(주로 인덱스 접근) | 읽기 횟수가 많은 SQL, 인덱스 효율, 스토리지 지연 |
| User I/O | `db file scattered read` | 여러 블록을 한 번에 읽는 대기(주로 전체 테이블 스캔) | 실행 계획의 전체 스캔 여부, 통계 |
| User I/O | `direct path read` | 버퍼 캐시를 거치지 않고 읽음(대용량 스캔 등) | 큰 스캔 작업, 병렬 처리 |
| Commit | `log file sync` | 커밋 후 로그 기록 완료를 기다림 | 커밋 빈도, 로그 쓰기 장치 지연 |
| Application | `enq: TX - row lock contention` | 다른 트랜잭션의 행 잠금 대기 | 차단 세션, 긴 트랜잭션, 업무 로직 |
| Concurrency | `library cache` 계열, `buffer busy waits` | 내부 구조에 대한 동시 접근 경합 | 하드 파싱 폭증, 핫 블록 |
| Network | `SQL*Net more data to client` 등 | 결과 전송 대기 | 대량 조회, 네트워크 |
| Idle | `SQL*Net message from client` | 사용자의 다음 요청을 기다림 | 분석에서 제외 |

## Active Session History: 매초 찍는 활성 세션 사진

앞서 기반 기술에서 본 표본 추출을 Oracle이 실제로 하는 것이 ASH입니다. 데이터베이스는 **매초 한 번씩 활성 세션을 찍어** 그 순간의 상태(CPU 사용인지 대기인지, 어떤 이벤트인지, 어떤 SQL인지, 누구에게 막혀 있는지)를 행으로 저장합니다. 이 표본은 SGA(System Global Area, 인스턴스 공유 메모리) 안의 순환 버퍼에 쌓이고, 이를 조회하는 뷰가 `V$ACTIVE_SESSION_HISTORY` 입니다. 버퍼가 차면 오래된 표본부터 덮어쓰므로 부하가 클수록 더 짧은 시간만 남습니다. 그 표본 가운데 열 개 중 하나가 AWR 스냅샷 시점에 저장소에 옮겨져 `DBA_HIST_ACTIVE_SESS_HISTORY` 에서 조회됩니다. 아래 그림이 이 구조입니다.

<figure class="article-figure"><img src="{{ '/assets/images/oracle-ash-db-time-sampling.svg' | relative_url }}" alt="활성 세션의 CPU와 대기 상태가 DB Time을 이루고 ASH가 매초 표본을 메모리 버퍼에 저장한 뒤 AWR로 열 개 중 하나를 보관하며 이벤트, SQL, 차단 세션 기준으로 집계하는 구조"><figcaption>그림. 활성 세션의 CPU·대기 시간이 DB Time을 이루고, ASH가 매초 표본을 메모리에 저장해 AWR로 일부를 옮기며 이벤트·SQL·차단 세션 기준으로 집계하는 구조. 이미지 출처: 직접 제작</figcaption></figure>

ASH의 중요한 열은 다음과 같습니다. 정확한 열 목록과 의미는 사용하는 버전의 공식 문서로 확인해야 합니다.

| 열 | 의미 |
|---|---|
| `SAMPLE_TIME` | 표본을 찍은 시각 |
| `SESSION_ID`, `SESSION_SERIAL#` | 세션 식별자 |
| `SESSION_TYPE` | `FOREGROUND`(사용자 요청 처리)와 `BACKGROUND`(백그라운드 프로세스) |
| `SESSION_STATE` | `ON CPU` 또는 `WAITING` |
| `EVENT`, `WAIT_CLASS` | 대기 중이던 이벤트와 클래스(CPU 사용 중이면 비어 있음) |
| `SQL_ID` | 당시 실행 중이던 SQL 식별자 |
| `BLOCKING_SESSION` | 이 세션을 막고 있던 세션 |
| `MODULE`, `ACTION` | 애플리케이션이 설정한 모듈·작업 이름 |
| `CURRENT_OBJ#` | 접근 중이던 객체 번호 |

사용하기 전에 라이선스와 설정부터 확인합니다. Oracle은 `CONTROL_MANAGEMENT_PACK_ACCESS` 초기화 파라미터로 관리 팩 접근을 제어합니다. 이 값이 `DIAGNOSTIC+TUNING` 이나 `DIAGNOSTIC` 이면 Diagnostics Pack 기능이 활성화된 상태이고, `NONE` 이면 비활성화된 상태입니다. 다만 이 파라미터의 값은 기능의 **기술적 활성화 여부** 이고 **라이선스 보유 증명이 아니라는** 점이 중요합니다. 활성화되어 있다는 이유만으로 조회가 허용되는 것은 아니므로, 계약 상태는 별도로 확인해야 합니다.

```sql
-- 관리 팩 접근 파라미터 확인 (기술적 활성화 여부, 라이선스 보유 증명은 아님)
SHOW PARAMETER control_management_pack_access

-- 인스턴스 버전과 에디션 확인
SELECT banner FROM v$version;
```

## ASH로 시간대별 부하 보기

ASH의 가장 기본 용법은 "최근 구간에서 시간을 가장 많이 쓴 것"을 세어 보는 것입니다. 표본 1행이 활성 세션이 약 1초 있었다는 추정이므로 행 수가 곧 DB Time의 근사치입니다. 아래 쿼리는 최근 15분 동안 포어그라운드 세션의 표본을 CPU와 대기 이벤트별로 세어 비율을 보여 줍니다. 열 이름을 `wait_class` 로 하면 큰 분류가 되고 `event` 로 하면 세부 이벤트가 됩니다.

```sql
-- 최근 15분: CPU와 대기 이벤트별 표본 수와 비율
SELECT NVL(event, 'ON CPU') AS event,
       NVL(wait_class, 'CPU') AS wait_class,
       COUNT(*)               AS samples,
       ROUND(100 * RATIO_TO_REPORT(COUNT(*)) OVER (), 1) AS pct
FROM   v$active_session_history
WHERE  sample_time > SYSTIMESTAMP - INTERVAL '15' MINUTE
AND    session_type = 'FOREGROUND'
GROUP  BY event, wait_class
ORDER  BY samples DESC
FETCH FIRST 10 ROWS ONLY;
```

```text
EVENT                          WAIT_CLASS     SAMPLES   PCT
------------------------------ ------------ --------- -----
ON CPU                         CPU               5200  41.3
db file sequential read        User I/O          3900  31.0
enq: TX - row lock contention  Application       2100  16.7
log file sync                  Commit              800   6.3
```

위 출력은 형식을 보여 주는 가상의 값입니다. 이런 결과라면 "시간의 약 41%는 CPU, 31%는 단일 블록 읽기, 17%는 행 잠금 대기"라고 읽고, 가장 큰 몫부터 이어서 파고들 수 있습니다. 평균 활성 세션은 표본 수를 구간 초로 나눠 구합니다. 15분이 900초이므로 위 표본 합계 12,000을 900으로 나누면 AAS는 약 13.3입니다. 이를 CPU 개수와 비교하되 그 안에 대기가 많다는 것을 위 비율로 확인합니다.

시간 축으로 쪼개면 "언제부터" 나빠졌는지 보입니다. 아래는 1분 단위로 대기 클래스별 AAS를 구하는 쿼리입니다.

```sql
-- 1분 단위, 대기 클래스별 AAS (표본 수 / 60초)
SELECT TO_CHAR(TRUNC(sample_time, 'MI'), 'HH24:MI')    AS minute,
       NVL(wait_class, 'CPU')                          AS wait_class,
       ROUND(COUNT(*) / 60, 2)                         AS aas
FROM   v$active_session_history
WHERE  sample_time > SYSTIMESTAMP - INTERVAL '30' MINUTE
AND    session_type = 'FOREGROUND'
GROUP  BY TRUNC(sample_time, 'MI'), wait_class
ORDER  BY 1, 3 DESC;
```

시각별 값이 갑자기 늘어난 클래스를 찾으면 그 시점의 배포, 배치, 백업, 통계 수집 같은 이벤트와 맞춰 볼 수 있습니다. 또 시간이 지난 구간은 메모리 버퍼에서 사라졌을 수 있으므로 `DBA_HIST_ACTIVE_SESS_HISTORY` 를 같은 방식으로 조회하되, 이 뷰는 약 10초 간격의 표본이므로 행 수 하나가 약 10초를 뜻합니다. 그래서 AAS를 구할 때는 표본 수에 10을 곱한 뒤 구간 초로 나누는 식으로 보정합니다.

```sql
-- 어제 14:00~15:00 구간 (AWR 장기 표본: 1행 ≈ 10초)
SELECT NVL(event, 'ON CPU') AS event,
       COUNT(*) * 10        AS approx_db_time_sec,
       ROUND(COUNT(*) * 10 / 3600, 2) AS approx_aas
FROM   dba_hist_active_sess_history
WHERE  sample_time >= TO_TIMESTAMP('2026-11-29 14:00:00', 'YYYY-MM-DD HH24:MI:SS')
AND    sample_time <  TO_TIMESTAMP('2026-11-29 15:00:00', 'YYYY-MM-DD HH24:MI:SS')
AND    session_type = 'FOREGROUND'
GROUP  BY event
ORDER  BY approx_db_time_sec DESC
FETCH FIRST 10 ROWS ONLY;
```

## 시간을 많이 쓴 SQL과 업무 찾기

이벤트가 큰 몫을 차지하는 것을 확인했다면(앞서 기반 기술에서 본 표본 추출의 비율 해석입니다) 다음 질문은 "누가 그 시간을 쓰는가"입니다. ASH는 표본마다 `SQL_ID` 와 `MODULE` 이 있으므로 같은 방식으로 세어 상위 SQL을 찾을 수 있습니다. 특정 이벤트에 한정하면 더 정확합니다. 예를 들어 `db file sequential read` 가 문제라면 그 이벤트의 표본만 모아 SQL별로 셉니다.

```sql
-- 최근 30분 상위 SQL (전체 시간)과 가장 큰 대기 이벤트
SELECT sql_id,
       COUNT(*) AS samples,
       ROUND(100 * RATIO_TO_REPORT(COUNT(*)) OVER (), 1) AS pct,
       MAX(module) KEEP (DENSE_RANK LAST ORDER BY sample_time) AS module
FROM   v$active_session_history
WHERE  sample_time > SYSTIMESTAMP - INTERVAL '30' MINUTE
AND    session_type = 'FOREGROUND'
AND    sql_id IS NOT NULL
GROUP  BY sql_id
ORDER  BY samples DESC
FETCH FIRST 10 ROWS ONLY;

-- 특정 이벤트를 만든 SQL만 보기
SELECT sql_id, COUNT(*) AS samples
FROM   v$active_session_history
WHERE  sample_time > SYSTIMESTAMP - INTERVAL '30' MINUTE
AND    event = 'db file sequential read'
GROUP  BY sql_id
ORDER  BY samples DESC
FETCH FIRST 5 ROWS ONLY;
```

`SQL_ID` 를 얻으면 SQL 텍스트와 실행 계획으로 넘어갑니다. SQL 텍스트는 `V$SQL` 에서, 메모리에 남아 있는 실제 실행 계획은 `DBMS_XPLAN.DISPLAY_CURSOR` 로 조회합니다. 이후 인덱스 설계, 통계 정보, 조인 방식 같은 조치는 SQL 튜닝의 영역이며, 이 글 범위를 넘기 때문에 여기서는 어떤 SQL을 먼저 볼지 정하는 단계까지를 다룹니다. 계획 안정화나 통계는 별도 글에서 다룬 주제와 이어집니다.

```sql
-- SQL 텍스트와 누적 실행 지표
SELECT sql_id, executions,
       ROUND(elapsed_time / 1000000, 1) AS elapsed_sec,
       ROUND(cpu_time / 1000000, 1)     AS cpu_sec,
       buffer_gets, disk_reads,
       SUBSTR(sql_text, 1, 100) AS sql_text
FROM   v$sql
WHERE  sql_id = '&sql_id';

-- 메모리에 남은 실행 계획
SELECT * FROM TABLE(DBMS_XPLAN.DISPLAY_CURSOR('&sql_id', NULL, 'TYPICAL'));
```

한 가지 주의할 점은 ASH의 상위 SQL이 반드시 "나쁜 SQL"은 아니라는 것입니다. 하루 종일 쉬지 않고 자주 호출되는 짧은 SQL은 호출당 시간이 짧아도 표본에 많이 잡힙니다. 이 경우 문제는 SQL 하나의 효율이 아니라 호출 횟수(애플리케이션의 반복 호출 설계)일 수 있습니다. 반대로 한 번에 오래 걸리지만 하루 한 번 도는 배치는 표본 수가 많아도 업무상 허용될 수 있습니다. 숫자는 우선순위를 정하는 근거이고, 판단은 업무 맥락과 함께 해야 합니다.

## 실습: 행 잠금 대기를 만들고 추적하기

개념은 직접 재현해 볼 때 가장 잘 남습니다. 아래는 개인 학습용 데이터베이스에서만 실행해야 하는 실습입니다. 운영 환경이나 공용 환경에서는 실행하지 마세요. 두 개의 세션을 열어, 한 세션이 행을 수정하고 커밋하지 않은 상태에서 다른 세션이 같은 행을 수정하면 행 잠금 대기가 발생합니다. 아래 스크립트는 제가 이 글을 위해 Oracle 데이터베이스에서 실행한 것이 아니며, 일반적인 잠금 동작을 따르는 학습용 예시입니다. 환경에 따라 사용자 권한과 뷰 조회 권한이 필요합니다.

```sql
-- 준비 (학습용 계정에서)
CREATE TABLE lab_account (id NUMBER PRIMARY KEY, balance NUMBER);
INSERT INTO lab_account VALUES (1, 1000);
COMMIT;

-- [세션 A] 행을 수정하고 커밋하지 않음 -> 행 잠금 보유
UPDATE lab_account SET balance = balance - 100 WHERE id = 1;
-- (커밋하지 않고 그대로 둠)

-- [세션 B] 같은 행을 수정 -> A가 끝나길 기다리며 멈춤
UPDATE lab_account SET balance = balance + 100 WHERE id = 1;
```

세션 B가 멈춘 상태에서 세 번째 세션(관리 권한이 있는 세션 C)으로 현재 상태를 봅니다. 먼저 라이선스 부담이 없는 `V$SESSION` 으로 확인합니다. `BLOCKING_SESSION` 은 직접 막고 있는 세션이고, `FINAL_BLOCKING_SESSION` 은 사슬의 맨 처음 뿌리입니다.

```sql
SELECT sid, serial#, username, status, event, wait_class,
       seconds_in_wait, blocking_session, final_blocking_session, sql_id
FROM   v$session
WHERE  username IS NOT NULL
AND    (blocking_session IS NOT NULL OR sid IN (SELECT blocking_session FROM v$session WHERE blocking_session IS NOT NULL));
```

```text
SID SERIAL# USERNAME STATUS   EVENT                          WAIT_CLASS  SECONDS_IN_WAIT BLOCKING FINAL_BLOCKING
--- ------- -------- -------- ------------------------------ ----------- --------------- -------- --------------
 21    4012 LABUSER  INACTIVE SQL*Net message from client    Idle                    240
 35   11873 LABUSER  ACTIVE   enq: TX - row lock contention  Application              57       21             21
```

위는 가상의 출력입니다. 세션 21(세션 A)은 커밋하지 않고 가만히 있어 `INACTIVE` 이고 유휴 이벤트에 있으며, 세션 35(세션 B)는 `enq: TX - row lock contention` 에서 21을 기다리고 있습니다. 이것이 앞서 기반 기술에서 본 "문을 잠근 사람"과 "줄 선 사람"의 구조입니다. 대기 세션의 SQL을 아무리 튜닝해도 소용이 없고, 세션 A의 트랜잭션이 왜 열려 있는지를 봐야 합니다. 세션 A는 사용자가 확인 화면에서 멈춘 것일 수도 있고, 애플리케이션이 커밋을 빼먹었을 수도 있고, 배치가 오래 도는 중일 수도 있습니다.

세션 B가 몇 분 동안 기다린 뒤에는 ASH에도 그 흔적이 표본으로 남습니다. 아래 쿼리는 이 대기가 어느 세션 때문이었는지를 사후에도 추적할 수 있게 해 줍니다. 이것이 `V$SESSION` 이 현재 순간만 보여 주는 한계를 ASH가 메우는 대표적인 예입니다.

```sql
-- 최근 10분간 행 잠금 대기 표본: 누가 누구에게 막혔나
SELECT session_id          AS waiter_sid,
       blocking_session    AS blocker_sid,
       sql_id,
       COUNT(*)            AS samples
FROM   v$active_session_history
WHERE  sample_time > SYSTIMESTAMP - INTERVAL '10' MINUTE
AND    event = 'enq: TX - row lock contention'
GROUP  BY session_id, blocking_session, sql_id
ORDER  BY samples DESC;
```

실습이 끝나면 세션 A에서 `ROLLBACK;` 으로 잠금을 풀고, 세션 B도 `ROLLBACK;` 한 뒤 `DROP TABLE lab_account PURGE;` 로 정리합니다. 운영에서 차단 세션을 강제로 종료(`ALTER SYSTEM KILL SESSION`)하는 일은 해당 트랜잭션이 롤백되는 영향이 있으므로 업무 담당자와 확인한 뒤 해야 합니다.

## 차단 세션과 대기 사슬 찾기

운영 중에는 대기 세션이 수십 개에 달하고 서로 사슬처럼 얽혀 있는 경우가 있습니다. A가 B를, B가 C를 막고 있다면 맨 끝 A가 뿌리입니다. 많은 세션이 같은 뿌리 하나 때문에 줄 서 있다면 그 뿌리를 해결하는 것이 가장 효과가 큽니다. `V$SESSION` 의 `FINAL_BLOCKING_SESSION` 열을 이용하면 사슬을 따라가지 않고도 뿌리별로 대기자 수를 셀 수 있습니다.

```sql
-- 뿌리 차단 세션별 대기자 수와 최장 대기 시간
SELECT final_blocking_session AS root_blocker,
       COUNT(*)               AS waiters,
       MAX(seconds_in_wait)   AS max_wait_sec
FROM   v$session
WHERE  final_blocking_session IS NOT NULL
GROUP  BY final_blocking_session
ORDER  BY waiters DESC;

-- 뿌리 세션이 무엇을 하고 있는지
SELECT s.sid, s.serial#, s.username, s.status, s.module, s.machine,
       s.sql_id, s.prev_sql_id, t.start_time AS tx_start
FROM   v$session s
LEFT   JOIN v$transaction t ON t.addr = s.taddr
WHERE  s.sid = &root_sid;
```

뿌리 세션이 `INACTIVE` 인데 트랜잭션 시작 시각이 오래전이라면 커밋·롤백 없이 방치된 트랜잭션일 가능성이 큽니다. `PREV_SQL_ID` 는 직전에 실행한 SQL이므로 그 세션이 마지막으로 무엇을 했는지 힌트가 됩니다. 해결은 애플리케이션 쪽에서 트랜잭션 범위를 줄이고 커밋 시점을 정리하는 것이 근본 대책이고, 급할 때의 세션 종료는 임시 조치입니다. 대기 세션 쪽 타임아웃과 재시도 정책도 함께 점검합니다.

## 누적 통계로 큰 그림 보기: V$SYSTEM_EVENT와 시간 모델

앞에서 `V$SYSTEM_EVENT` 와 시간 모델을 이미 썼지만, 이 뷰들의 용도와 한계를 정리해 두면 다른 도구와 헷갈리지 않습니다. 누적 뷰는 라이선스 팩 없이 조회할 수 있고 가볍기 때문에, 문제 시간대를 모를 때 "이 시스템의 시간이 대체로 어디에 쓰이는가"를 파악하는 데 좋습니다. 반면 누적 시작 시점이 인스턴스 기동 시각이므로 장기 가동된 시스템에서는 최근의 변화가 희석됩니다. 가동 시각은 `V$INSTANCE` 의 `STARTUP_TIME` 으로 확인합니다.

```sql
SELECT instance_name, startup_time,
       ROUND(SYSDATE - startup_time, 1) AS uptime_days
FROM   v$instance;
```

구간 비교가 필요하다면 두 시점의 누적 값을 직접 저장해 빼거나, AWR 스냅샷 사이의 차이를 이용하는 AWR 보고서를 씁니다. 라이선스가 없는 환경에서는 Statspack 같은 별도 도구로 스냅샷 방식을 구성할 수 있지만, ASH 수준의 표본 기반 세션 이력은 제공하지 않는 점을 알아 두어야 합니다. 제공 기능은 버전에 따라 다르므로 공식 문서로 확인합니다.

## ASH 보고서와 AWR 보고서

쿼리를 직접 짜지 않아도 Oracle은 보고서 스크립트를 제공합니다. ASH 보고서는 특정 시간 구간을 지정하면 상위 이벤트, 상위 SQL, 상위 세션, 차단 세션 등을 한 번에 정리해 줍니다. AWR 보고서는 두 스냅샷 사이의 인스턴스 전체 성능을 요약합니다. 두 보고서 모두 `$ORACLE_HOME/rdbms/admin` 에 스크립트가 있고, SQL*Plus에서 대화식으로 실행하면 형식과 시간 구간을 묻습니다. 아래는 일반적인 실행 형태이며 환경에 따라 경로와 권한이 다를 수 있습니다.

```sql
-- SQL*Plus에서 (Diagnostics Pack 라이선스 필요)
@?/rdbms/admin/ashrpt.sql      -- 시간 구간 단위의 ASH 보고서
@?/rdbms/admin/awrrpt.sql      -- 두 스냅샷 사이의 AWR 보고서

-- 스냅샷 목록 확인과 수동 스냅샷 생성
SELECT snap_id, begin_interval_time, end_interval_time
FROM   dba_hist_snapshot
ORDER  BY snap_id DESC
FETCH FIRST 10 ROWS ONLY;

EXEC DBMS_WORKLOAD_REPOSITORY.CREATE_SNAPSHOT;
```

AWR 스냅샷은 기본적으로 정해진 간격으로 자동 생성되고 일정 기간 보존되며, 간격과 보존 기간은 설정으로 바꿀 수 있습니다. 문제가 생긴 구간이 스냅샷 하나 안에 길게 포함되면 짧은 순간의 급증이 평균에 묻히므로, 장애 분석이 필요하다면 간격을 줄이는 것을 검토할 수 있고, 그 대신 저장 공간과 오버헤드가 늘어나는 점을 같이 봅니다. 구체적인 기본값은 버전에 따라 다를 수 있으니 사용 중인 버전의 `DBMS_WORKLOAD_REPOSITORY` 문서로 확인하세요.

보고서를 읽는 순서도 앞서 정한 진단 순서와 같고, 보고서 속 숫자 역시 앞서 기반 기술에서 본 DB Time과 AAS, 대기 클래스 개념으로 해석합니다. 먼저 보고 구간의 길이와 DB Time, AAS를 확인해 부하의 크기를 이해하고, 상위 대기 이벤트로 시간이 어디에 쓰였는지 보고, 상위 SQL 목록에서 해당 이벤트와 관련된 SQL을 골라 SQL_ID로 계획을 확인합니다. 보고서의 숫자 하나하나를 외우기보다 "시간이 많이 쓰인 곳에서 시작한다"는 원칙을 지키는 것이 중요합니다.

## 업무 예시: 월말 정산 배치 지연 점검

다음은 가상의 상황입니다. 월말 정산 배치가 평소 20분에 끝나는데 어제는 1시간 넘게 걸렸다는 신고를 받았다고 합시다. 이 사례는 진단 흐름을 설명하기 위한 가정이며 실제 장애 대응 경험을 서술하는 것이 아닙니다.

1. 범위 정하기: 배치가 실행된 시간 구간(예: 어제 22:00~23:10)을 확인하고, 업무 모듈 이름이 `SETTLEMENT_BATCH` 로 설정되어 있다면 ASH의 `MODULE` 열로 해당 배치의 표본만 필터링합니다.
2. 시간 분해: 같은 구간의 표본을 이벤트별로 세어, 평소 구간(예: 지난주 같은 요일)과 비교합니다. 평소에는 `ON CPU` 가 대부분이었는데 어제는 `enq: TX - row lock contention` 비중이 늘었다면 잠금 대기를 의심합니다.
3. 원인 좁히기: 해당 이벤트의 표본에서 `BLOCKING_SESSION` 과 `SQL_ID` 를 확인합니다. 배치가 업데이트하려는 행을 다른 온라인 업무 세션이 오래 잡고 있었다면 뿌리 세션의 모듈과 트랜잭션 시작 시각을 확인합니다.
4. 조치와 검증: 온라인 업무의 트랜잭션 범위를 줄이거나 배치 시간대를 조정하는 등의 조치를 하고, 다음 월말에 같은 지표(이벤트별 표본 비율)로 개선 여부를 확인합니다.

이 흐름은 앞서 기반 기술에서 본 잠금과 차단 세션, DB Time 분해를 그대로 적용한 것입니다. 여기서 SQL 튜닝이 필요 없었다는 점이 중요합니다. 증상은 "배치가 느림"이었지만 원인은 SQL의 효율이 아니라 다른 세션과의 잠금 경합이었습니다. 시간을 분해하지 않고 SQL부터 건드렸다면 헛수고가 되었을 것입니다.

## 안전한 운영 기준

성능 진단 쿼리도 운영 데이터베이스에 부하를 줄 수 있으므로 몇 가지 기준을 둡니다.

- 라이선스: ASH·AWR 관련 뷰와 보고서는 Diagnostics Pack 보유 여부를 먼저 확인하고, 조직 정책을 따릅니다. 확인 전에는 `V$SESSION`, `V$SYSTEM_EVENT` 같은 기본 뷰로 대체합니다.
- 권한: 조회에는 `SELECT_CATALOG_ROLE` 같은 권한이 필요한 경우가 많고, 최소 권한 원칙을 따라 진단 전용 계정을 쓰는 것이 좋습니다.
- 부하: 큰 구간을 무겁게 집계하는 쿼리를 사용량이 많은 시간대에 반복 실행하지 않습니다. 필요한 시간 구간과 열로 좁혀 조회합니다.
- 증거 보존: 장애 시 ASH 버퍼의 표본은 덮어써지므로, 문제 시간대의 결과를 별도 테이블이나 보고서로 즉시 저장해 둡니다.
- 정리: 진단 중 만든 임시 테이블·스크립트는 정리하고, 개인정보가 담긴 SQL 텍스트나 바인드 값이 보고서에 들어갈 수 있으므로 공유 범위를 확인합니다.
- 조치의 분리: 진단 결과로 얻은 가설을 곧바로 운영에 적용하지 않고, 변경 관리 절차와 검증 환경을 거칩니다.

## 한계와 적용 기준 Q&A

### Q. ASH 표본 수가 적으면 믿어도 되나요?

A. 표본 수가 적으면 오차가 커서 순위가 뒤바뀔 수 있습니다. 앞서 기반 기술에서 본 대로 ASH는 초당 한 번의 사진이므로 1초 미만으로 끝나는 짧은 대기는 놓칠 수 있고, 몇 행 안 되는 결과는 우연일 수 있습니다. 비율이 비슷한 두 후보를 놓고 순위를 정하기보다, 압도적으로 큰 몫을 차지하는 항목과 지속 시간이 긴 사건에 집중하고, 필요하면 SQL 실행 통계나 추적(trace) 같은 더 정밀한 방법으로 확인합니다.

### Q. 평균 활성 세션이 CPU 개수를 넘으면 CPU가 부족한 건가요?

A. 그렇게 단정할 수 없습니다. AAS에는 CPU를 쓰는 세션뿐 아니라 대기 중인 세션도 포함되므로, 대기 비중이 큰 상황에서는 CPU를 늘려도 해결되지 않습니다. 반대로 대부분이 `ON CPU` 이고 AAS가 CPU 개수를 넘는다면 CPU 자원 경쟁이 의심됩니다. 이때도 불필요한 CPU 소모(비효율적인 SQL, 과도한 파싱)를 먼저 줄일 수 있는지 봐야 합니다. 판단은 시간 분해 결과와 함께 하세요.

### Q. 대기 이벤트가 `db file sequential read` 인데 인덱스를 추가하면 되나요?

A. 이 이벤트는 인덱스를 통한 블록 접근에서 흔하게 보이는 정상적인 대기이므로 이름만으로 "인덱스 문제"라고 하기 어렵습니다. 읽기 횟수가 너무 많은지(SQL이 불필요하게 많은 행을 읽는지), 한 번의 읽기가 느린지(스토리지 지연), 캐시 적중률이 낮은지에 따라 대책이 다릅니다. 상위 SQL의 실행 계획과 읽기 횟수, 평균 대기 시간을 함께 보고 결정합니다.

### Q. ASH에서 보이지 않는 문제는 없나요?

A. 있습니다. ASH는 활성 세션만 표본으로 저장하므로 접속이 거부되거나 접속 자체가 오래 걸리는 문제, 아예 시작되지 않은 요청, 짧게 반복되는 이상 같은 것은 놓칠 수 있습니다. 또 데이터베이스 바깥(애플리케이션 서버, 네트워크, 클라이언트)에서 생긴 지연은 DB Time에 나타나지 않으므로, 사용자가 느끼는 응답 시간과 DB Time이 다르면 데이터베이스 바깥도 의심합니다.

### Q. 라이선스가 없을 때는 어떻게 하나요?

A. `V$SESSION` 으로 순간 상태를 반복 확인하고, `V$SYSTEM_EVENT`·`V$SYS_TIME_MODEL` 의 두 시점 차이를 직접 계산하며, 필요하면 Statspack 같은 도구나 애플리케이션 수준의 로깅·APM(Application Performance Monitoring, 애플리케이션 성능 모니터링)을 병행합니다. 정확도와 편의는 ASH보다 떨어지지만 라이선스 문제를 피할 수 있습니다. 어떤 방식이 허용되는지는 계약과 조직 정책을 확인해야 합니다.

### Q. 클라우드 관리형 Oracle에서도 같은가요?

A. 관리형 서비스는 제공 기능과 접근 가능한 뷰·권한이 다를 수 있습니다. 같은 뷰가 있더라도 라이선스 정책이 다를 수 있으므로 해당 서비스의 문서를 확인해야 합니다. 이 글은 일반적인 Oracle Database 19c 문서를 기준으로 했으며, 버전 차이가 있을 수 있습니다.

## 마무리

성능 진단은 "느리다 -> 인덱스" 같은 반사적 연결이 아니라 "시간이 어디에 쓰였는가"라는 질문에서 출발해야 합니다. DB Time을 CPU와 대기로 나누고, 대기 클래스와 이벤트로 영역을 좁히고, ASH 표본으로 누가(SQL·모듈·세션) 그 시간을 썼는지 찾는 순서를 익히면, 잠금·I/O·커밋·CPU 경합 중 어디를 먼저 봐야 할지가 선명해집니다. 다만 ASH는 표본이고 라이선스가 필요하며, 보이지 않는 영역도 있다는 한계를 알고 다른 근거와 함께 판단하는 것이 안전합니다.

<h3 class="references-heading">참고 자료</h3>

- [Oracle Database 19c 데이터베이스 참조: V$ACTIVE_SESSION_HISTORY](https://docs.oracle.com/en/database/oracle/oracle-database/19/refrn/V-ACTIVE_SESSION_HISTORY.html)
- [Oracle Database 19c 데이터베이스 참조: DBA_HIST_ACTIVE_SESS_HISTORY](https://docs.oracle.com/en/database/oracle/oracle-database/19/refrn/DBA_HIST_ACTIVE_SESS_HISTORY.html)
- [Oracle Database 19c 데이터베이스 참조: Descriptions of Wait Events](https://docs.oracle.com/en/database/oracle/oracle-database/19/refrn/descriptions-of-wait-events.html)
- [Oracle Database 19c 데이터베이스 참조: V$SESSION](https://docs.oracle.com/en/database/oracle/oracle-database/19/refrn/V-SESSION.html)
- [Oracle Database 19c 데이터베이스 참조: V$SYSTEM_EVENT](https://docs.oracle.com/en/database/oracle/oracle-database/19/refrn/V-SYSTEM_EVENT.html)
- [Oracle Database 19c 데이터베이스 참조: V$SYS_TIME_MODEL](https://docs.oracle.com/en/database/oracle/oracle-database/19/refrn/V-SYS_TIME_MODEL.html)
- [Oracle Database 19c 데이터베이스 참조: V$EVENT_HISTOGRAM](https://docs.oracle.com/en/database/oracle/oracle-database/19/refrn/V-EVENT_HISTOGRAM.html)
- [Oracle Database 19c 데이터베이스 참조: CONTROL_MANAGEMENT_PACK_ACCESS](https://docs.oracle.com/en/database/oracle/oracle-database/19/refrn/CONTROL_MANAGEMENT_PACK_ACCESS.html)
- [Oracle Database 19c Performance Tuning Guide: Measuring Database Performance](https://docs.oracle.com/en/database/oracle/oracle-database/19/tgdba/measuring-database-performance.html)
- [Oracle Database 19c Performance Tuning Guide: Instance Tuning Using Performance Views](https://docs.oracle.com/en/database/oracle/oracle-database/19/tgdba/instance-tuning-using-performance-views.html)
- [Oracle Database 19c PL/SQL Packages Reference: DBMS_WORKLOAD_REPOSITORY](https://docs.oracle.com/en/database/oracle/oracle-database/19/arpls/DBMS_WORKLOAD_REPOSITORY.html)
- [Oracle Database 19c Licensing Information User Manual](https://docs.oracle.com/en/database/oracle/oracle-database/19/dblic/Licensing-Information.html)
