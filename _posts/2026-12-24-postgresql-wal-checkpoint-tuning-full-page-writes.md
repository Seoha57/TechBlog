---
layout: post
title: "PostgreSQL WAL과 체크포인트 튜닝: max_wal_size·checkpoint_timeout·풀 페이지 쓰기와 WAL 폭증 진단"
categories: [DBA]
tags: [dba, postgresql, wal, checkpoint, max-wal-size, checkpoint-timeout, full-page-writes, wal-compression, pg-stat-bgwriter, pg-waldump]
description: "PostgreSQL이 커밋을 WAL로 먼저 남기고 데이터 파일은 체크포인트로 나중에 따라잡는 구조를 정리합니다. 체크포인트가 시작되는 조건, max_wal_size·checkpoint_timeout·checkpoint_completion_target의 역할, 체크포인트 직후 WAL이 불어나는 풀 페이지 쓰기와 wal_compression의 효과, log_checkpoints·pg_stat_bgwriter·pg_stat_wal·pg_waldump 기반 진단 쿼리를 PostgreSQL 16 실습 출력과 함께 제공합니다."
---

## 먼저 답하기

### Q. WAL과 체크포인트는 무엇이고, 왜 함께 튜닝하나요?

WAL(Write-Ahead Log, 선행 기록 로그)은 데이터 파일을 고치기 전에 "무엇을 어떻게 바꿨는지"를 먼저 순서대로 적어 두는 일지입니다. PostgreSQL은 커밋 요청이 오면 데이터 파일이 아니라 이 일지를 디스크에 안전하게 쓴 뒤에 "커밋 완료"를 알립니다. 실제 테이블과 인덱스 파일은 나중에 모아서 고칩니다. 그 "나중에 모아서 고치는 일"의 기준점이 체크포인트(checkpoint)입니다. 체크포인트는 메모리에서 이미 고쳐졌지만 아직 디스크 데이터 파일에는 반영되지 않은 페이지(더티 페이지)를 모두 내려쓰고, "여기까지는 데이터 파일에 반영되었다"는 표식을 남기는 작업입니다.

둘을 함께 튜닝하는 이유는 서로 맞물려 있기 때문입니다. 체크포인트가 자주 일어나면 데이터 파일 쓰기가 잦아져 I/O가 출렁이고, 체크포인트 직후에는 풀 페이지 쓰기 때문에 WAL이 부풀어 오릅니다. 반대로 체크포인트 간격을 늘리면 WAL이 더 많이 쌓이고 크래시 복구 시간이 길어질 수 있습니다. 한쪽만 만지면 다른 쪽에서 비용이 튀어나옵니다.

### Q. 어떤 설정을 가장 먼저 봐야 하나요?

가장 먼저 `max_wal_size`와 `checkpoint_timeout`, 두 값이 실제로 체크포인트를 "시간 때문에" 시작시키는지 "WAL 양 때문에" 시작시키는지를 확인하세요. 통계 뷰에서 `checkpoints_timed`(시간 기준)와 `checkpoints_req`(요청 기준, 대부분 WAL이 `max_wal_size`에 가까워서 발생)를 비교하면 됩니다. 요청 기준 체크포인트가 대부분이면 `max_wal_size`가 워크로드에 비해 작다는 신호이고, 이 글에서 그 판단 쿼리와 조정 순서를 다룹니다.

### Q. 이 글을 읽으면 무엇을 할 수 있나요?

체크포인트 로그(`log_checkpoints`)의 한 줄을 읽고 "왜 시작됐고, 얼마나 썼고, 얼마나 걸렸는지"를 설명할 수 있게 됩니다. `pg_stat_bgwriter`, `pg_stat_wal`, `pg_ls_waldir()`, `pg_waldump`로 WAL 생성량과 풀 페이지 이미지(FPI) 비중을 조회하는 쿼리를 그대로 가져다 쓸 수 있습니다. 또 설정을 바꾸기 전에 어떤 숫자를 먼저 기록하고, 바꾼 뒤 무엇을 비교해야 하는지 순서를 갖게 됩니다.

### Q. 이 글의 실행 결과는 직접 돌려 본 것인가요?

네. 이 글의 출력 예시는 작성 시점에 PostgreSQL 16 패키지를 임시 클러스터로 띄우고 `pgbench`(PostgreSQL 기본 부하 도구) 스케일 10 데이터로 직접 실행한 것입니다. 다만 격리된 작은 샌드박스에서 각 조건을 20초씩 한 번만 돌린 값이므로, 절대 수치를 운영 환경의 기준으로 삼으면 안 됩니다. 숫자는 "어떤 열을 어떻게 읽는가"를 보이기 위한 예시이고, 어떤 운영 시스템에서 튜닝 효과를 검증했다는 뜻이 아닙니다.

## 먼저 알아둘 기반 기술

이 절은 본문을 읽는 데 필요한 개념을 아래에서 위로 쌓습니다. 디스크에서 데이터가 페이지 단위로 읽히고 쓰이는 방식, 메모리 버퍼가 만드는 더티 페이지, 순차 쓰기와 랜덤 쓰기의 비용 차이와 fsync, 그 위에 올라가는 WAL과 크래시 복구 순서를 차례로 설명합니다. 마지막 표에서 각 개념이 본문 어느 절로 이어지는지 확인할 수 있습니다.

### 페이지와 shared buffers: 데이터는 8KB 덩어리로 오간다

PostgreSQL은 테이블과 인덱스를 8KB 크기의 페이지(page, 블록이라고도 합니다)로 나누어 파일에 저장합니다. 행 하나를 고치려 해도 그 행이 든 8KB 페이지 전체를 읽어 와서 고치고 다시 써야 합니다. 책으로 비유하면 한 단어를 고치려고 해당 쪽 전체를 복사해 다시 인쇄하는 셈입니다. 디스크에서 읽은 페이지는 `shared_buffers`라는 공유 메모리 구역에 올려 두고 여러 세션이 함께 씁니다.

메모리 버퍼에서 페이지가 고쳐지면 그 페이지는 디스크의 내용과 달라진 더티 페이지(dirty page)가 됩니다. 더티 페이지를 바로 디스크에 쓰지 않는 이유는, 같은 페이지가 짧은 시간에 여러 번 고쳐지는 경우가 흔해서 모아서 한 번 쓰는 편이 훨씬 싸기 때문입니다. 그런데 이 덕분에 "커밋은 끝났는데 데이터 파일에는 아직 반영되지 않은 변경"이 메모리에만 존재하는 시간이 생기고, 그 틈을 메우는 장치가 WAL입니다. 이 개념은 아래 「체크포인트가 하는 일과 시작되는 조건」 절에서 "내려쓸 대상이 무엇인가"를 설명할 때 그대로 쓰입니다.

### 순차 쓰기와 랜덤 쓰기, 그리고 fsync

디스크 입출력은 파일의 연속된 위치를 이어서 쓰는 순차 쓰기가 흩어진 위치를 오가며 쓰는 랜덤 쓰기보다 일반적으로 훨씬 빠릅니다. 회전 디스크에서는 헤드 이동 때문에 차이가 크고, SSD에서도 작은 랜덤 쓰기는 내부 관리 비용 때문에 불리합니다. 일지를 맨 끝에 한 줄씩 이어 적는 일은 순차 쓰기이고, 여러 테이블 파일의 이곳저곳 페이지를 고치는 일은 랜덤 쓰기에 가깝습니다.

또 하나 알아야 할 것이 fsync입니다. 운영체제는 `write()`로 받은 내용을 일단 자기 메모리(페이지 캐시)에 두고 나중에 디스크로 내려보내는데, 전원이 나가면 그 내용이 사라집니다. `fsync`는 "지금까지 쓴 내용을 실제 저장 장치에 확정하라"고 요구하는 호출이며 느린 대신 내구성을 보장합니다. 커밋이 "디스크에 안전하다"고 말하려면 WAL을 쓴 뒤 fsync까지 끝나야 합니다. 이 두 가지 사실은 아래 「커밋 한 번이 디스크에 닿는 길」 절에서 왜 WAL이 데이터 파일보다 먼저, 순차적으로 쓰이는지 설명하는 근거가 됩니다.

### WAL과 LSN: 변경 사항을 번호 붙은 일지로 남기기

WAL(Write-Ahead Logging)은 "데이터 페이지를 디스크에 쓰기 전에, 그 변경을 설명하는 로그 레코드를 먼저 디스크에 쓴다"는 규칙입니다. 로그 레코드는 "어느 파일의 어느 페이지에 무엇을 넣었다" 같은 정보를 담고, 한 번 쓰이면 앞 내용을 고치지 않고 뒤로만 이어 붙입니다. 그래서 순차 쓰기 한 번이면 커밋이 안전해지고, 랜덤 쓰기가 필요한 데이터 파일 반영은 미룰 수 있습니다.

모든 WAL 레코드에는 LSN(Log Sequence Number, 로그 순서 번호)이라는 위치 번호가 붙습니다. `0/162CBF90`처럼 16진수 두 덩어리로 표시되며 WAL 스트림의 바이트 위치를 뜻합니다. 두 LSN의 차이가 곧 그 사이에 생성된 WAL의 바이트 수이므로 `pg_wal_lsn_diff()` 함수로 "WAL이 얼마나 생겼는가"를 잴 수 있습니다. 페이지 헤더에도 마지막으로 그 페이지를 고친 WAL의 LSN이 적혀 있어서, 복구할 때 "이 레코드를 이미 반영했는가"를 비교하는 데 쓰입니다. 이 개념은 아래 「진단 쿼리 모음」 절의 LSN 차이 계산과 「풀 페이지 쓰기와 체크포인트 직후 WAL 폭증」 절의 설명에서 쓰입니다.

### 크래시 복구와 redo: 일지를 다시 재생한다

서버가 갑자기 꺼지면 메모리의 더티 페이지는 사라지고 데이터 파일은 어정쩡한 상태로 남습니다. 재시작할 때 PostgreSQL은 마지막 체크포인트가 기록해 둔 redo 시작 지점부터 WAL을 읽으며 변경을 순서대로 다시 적용(redo, 재실행)합니다. 이미 반영된 변경은 페이지 LSN을 보고 건너뛰고, 아직 반영되지 않은 변경만 적용하므로 결과적으로 커밋된 내용이 모두 복원됩니다.

여기서 중요한 사실은 "재생할 WAL의 길이"가 복구 시간을 좌우한다는 점입니다. 체크포인트 간격이 길수록 마지막 체크포인트 이후 쌓인 WAL이 많아서 재생할 분량이 늘고, 복구가 오래 걸릴 수 있습니다. 체크포인트 튜닝이 성능 문제이면서 동시에 복구 시간 문제인 이유입니다. 이 관점은 아래 「max_wal_size와 checkpoint_timeout 정하기」 절에서 "간격을 늘릴 때의 대가"로 다시 나옵니다.

### 기반 개념 연결 지도

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
|---|---|---|
| 페이지와 shared buffers(더티 페이지) | 체크포인트가 하는 일과 시작되는 조건 | 체크포인트가 내려쓰는 대상이 더티 페이지임을 설명 |
| 순차 쓰기·랜덤 쓰기·fsync | 커밋 한 번이 디스크에 닿는 길 | WAL을 먼저 쓰는 이유와 커밋 지연의 원인 |
| 순차 쓰기·랜덤 쓰기·fsync | WAL 버퍼·압축·동기 커밋 설정 | wal_buffers·synchronous_commit이 fsync 횟수에 미치는 영향 |
| WAL과 LSN | 진단 쿼리 모음 | LSN 차이로 WAL 생성량 계산 |
| WAL과 LSN(페이지 LSN) | 풀 페이지 쓰기와 체크포인트 직후 WAL 폭증 | 페이지 첫 수정 때 전체 이미지가 기록되는 조건 |
| 크래시 복구와 redo | max_wal_size와 checkpoint_timeout 정하기 | 간격을 늘릴 때 복구 시간이 늘어나는 이유 |
| 페이지·shared buffers | 체크포인트 로그와 통계 읽기 | buffers_checkpoint·buffers_backend 열 해석 |

## 실습 환경과 읽는 법

이 글의 SQL과 명령어는 PostgreSQL 16 기준입니다. 통계 뷰 구성은 버전마다 다릅니다. 16까지는 체크포인트 통계가 `pg_stat_bgwriter`에 함께 들어 있고, 17부터는 체크포인트 전용 뷰 `pg_stat_checkpointer`가 새로 생겨 열 이름이 일부 달라집니다. 본문에서는 16 기준으로 쓰고, 17 이상에서는 뷰 이름을 바꿔 읽으라고 표시하겠습니다. 이 글을 쓰며 확인한 16에서는 `SELECT * FROM pg_stat_checkpointer`가 "relation does not exist" 오류를 냈습니다.

실습용 클러스터는 별도 디렉터리에 만드는 것을 권합니다. 운영 중인 인스턴스의 설정을 시험 삼아 바꾸지 마세요. 아래는 일회용 클러스터를 만들고 체크포인트 로그를 켠 채 띄우는 예시입니다. `checkpoint_timeout`을 30초로 줄인 것은 짧은 실습에서 체크포인트를 자주 관찰하려는 용도일 뿐, 운영 권장값이 아닙니다.

```bash
# 일회용 클러스터 생성과 기동 (postgres OS 사용자로 실행)
initdb -D /tmp/pgx/data
pg_ctl -D /tmp/pgx/data \
  -o "-p 5499 -c unix_socket_directories=/tmp/pgx -c log_checkpoints=on -c checkpoint_timeout=30s" \
  -l /tmp/pgx/log -w start

# 부하 데이터 준비: pgbench 스케일 10 (accounts 약 100만 행)
pgbench -h /tmp/pgx -p 5499 -i -s 10 postgres
```

먼저 현재 설정을 조회합니다. 이 글에서 다루는 핵심 설정 열 개를 한 번에 봅니다.

```sql
SELECT name, setting, unit
FROM pg_settings
WHERE name IN ('checkpoint_timeout','max_wal_size','min_wal_size',
               'checkpoint_completion_target','full_page_writes',
               'wal_compression','wal_buffers','checkpoint_warning',
               'synchronous_commit','wal_level')
ORDER BY name;
```

```text
             name             | setting | unit
------------------------------+---------+------
 checkpoint_completion_target | 0.9     |
 checkpoint_timeout           | 30      | s
 checkpoint_warning           | 30      | s
 full_page_writes             | on      |
 max_wal_size                 | 1024    | MB
 min_wal_size                 | 80      | MB
 synchronous_commit           | on      |
 wal_buffers                  | 512     | 8kB
 wal_compression              | off     |
 wal_level                    | replica |
```

`checkpoint_timeout`이 30초인 것은 위 실습 기동 옵션 때문이고, 기본값은 5분입니다. `max_wal_size` 1024MB(1GB), `min_wal_size` 80MB, `checkpoint_completion_target` 0.9, `wal_compression` off는 16의 기본값 그대로입니다. 설정 단위가 `wal_buffers`는 8kB 블록 수로 나오는 점에 주의하세요. 512는 4MB를 뜻합니다.

## 커밋 한 번이 디스크에 닿는 길

트랜잭션이 `UPDATE`를 실행하면 순서는 이렇습니다. 먼저 대상 페이지를 `shared_buffers`에 올리고(이미 있으면 그대로 씁니다), 메모리 안에서 페이지를 고쳐 더티로 만듭니다. 이때 같은 변경을 설명하는 WAL 레코드를 WAL 버퍼에 적습니다. 그리고 `COMMIT`이 오면 커밋 레코드까지 포함해 WAL 버퍼의 내용을 WAL 파일(`pg_wal` 디렉터리의 16MB짜리 세그먼트 파일들)에 쓰고 fsync로 확정합니다. 이 fsync가 끝나는 순간이 클라이언트에게 "커밋 성공"이 돌아가는 시점입니다. 앞서 기반 기술에서 본 것처럼 WAL은 순차 쓰기라서 이 경로가 비교적 빠릅니다.

<figure class="article-figure"><img src="{{ '/assets/images/postgresql-wal-checkpoint-flow.svg' | relative_url }}" alt="트랜잭션이 shared buffers 페이지를 고치고 WAL 버퍼와 WAL 파일에 먼저 기록하며, 체크포인터가 더티 페이지를 데이터 파일로 내려쓰는 흐름도"><figcaption>그림. 커밋은 WAL 파일의 fsync로 완료되고, 데이터 파일 반영은 체크포인트가 나중에 맡는다. 이미지 출처: 직접 제작</figcaption></figure>

데이터 파일의 쓰기는 이 경로 어디에도 없습니다. 더티 페이지는 세 가지 방식 중 하나로 데이터 파일에 내려갑니다. 첫째는 체크포인터(checkpointer) 프로세스가 체크포인트 때 모아서 쓰는 것, 둘째는 백그라운드 라이터(background writer)가 평소에 조금씩 미리 쓰는 것, 셋째는 백엔드(사용자 세션)가 새 페이지를 올릴 공간이 없어서 어쩔 수 없이 더티 페이지를 직접 쓰는 것입니다. 셋째는 사용자 쿼리 지연으로 곧바로 이어지므로 많을수록 좋지 않은 신호입니다.

이 구조의 장점은 "커밋 지연"과 "데이터 파일 I/O"가 분리된다는 점입니다. 커밋은 WAL 순차 쓰기에만 묶이고, 흩어진 랜덤 쓰기는 한꺼번에 모아서 천천히 합니다. 반면 약점은 데이터 파일이 항상 최신보다 뒤처져 있고, 그 격차를 줄이는 시점과 속도를 정하는 것이 체크포인트 설정이라는 점입니다. 격차를 한 번에 줄이면 I/O가 몰려서 출렁이고, 너무 드물게 줄이면 WAL이 쌓이고 복구가 길어집니다.

## 체크포인트가 하는 일과 시작되는 조건

체크포인트가 시작되면 PostgreSQL은 먼저 "지금 시점의 WAL 위치"를 redo 시작 지점으로 정해 기록해 둡니다. 그다음 그 시점에 더티였던 모든 페이지를 데이터 파일에 쓰고, 운영체제 캐시까지 fsync로 확정합니다. 마지막으로 체크포인트 레코드를 WAL에 남기고 `pg_control` 파일에 "마지막 체크포인트의 위치"를 갱신합니다. 이 갱신이 끝나면 redo 시작 지점보다 오래된 WAL 파일은 더 이상 크래시 복구에 필요 없으므로 재활용하거나 지울 수 있습니다. 이 때문에 체크포인트는 WAL 디렉터리의 크기를 줄이는 청소 기준점이기도 합니다.

체크포인트가 시작되는 조건은 크게 네 가지입니다.

- `checkpoint_timeout`이 지났을 때(시간 기준, 기본 5분). 이때는 `checkpoints_timed`가 늘어납니다.
- 마지막 체크포인트 이후 WAL 생성량이 `max_wal_size`에 가까워질 때. `checkpoints_req`가 늘어납니다.
- 사용자가 `CHECKPOINT` 명령을 실행했을 때, 또는 `pg_basebackup` 시작, 서버의 정상 종료, 데이터베이스 생성·삭제 같은 작업이 체크포인트를 요청할 때. 이것도 요청 기준으로 집계됩니다.
- `pg_start_backup`류 백업 시작 같은 내부 이벤트.

이 중 운영자가 튜닝으로 줄일 수 있는 것은 두 번째입니다. WAL 양 때문에 강제로 시작되는 체크포인트가 많다는 것은 "원하는 간격(`checkpoint_timeout`)보다 훨씬 자주 체크포인트가 돈다"는 뜻입니다. 앞서 기반 기술에서 본 더티 페이지와 연결해 보면, 쓰기 부하가 큰 시간대에 WAL 생성량이 빨라지고, 그만큼 짧은 간격으로 더티 페이지를 쏟아내게 되므로 I/O 스파이크가 반복됩니다. 로그에는 시작 이유가 남습니다. 아래는 실습 중 로그에 찍힌 체크포인트 완료 줄입니다.

```text
LOG:  checkpoint starting: time
LOG:  checkpoint complete: wrote 14284 buffers (87.2%); 0 WAL file(s) added, 0 removed, 10 recycled;
      write=0.099 s, sync=0.033 s, total=0.136 s; sync files=15, longest=0.027 s, average=0.003 s;
      distance=172861 kB, estimate=178073 kB; lsn=0/20B9B7C8, redo lsn=0/20B9B790
```

`checkpoint starting: time`은 시간 기준, `wal`이라고 나오면 WAL 양 기준입니다(수동 요청은 `immediate force wait` 같은 표시가 붙습니다). 완료 줄에서는 몇 개의 버퍼를 썼는지(`wrote 14284 buffers`), WAL 파일을 새로 만들었는지·재활용했는지, 쓰기 시간(`write`)과 fsync 시간(`sync`), 이전 체크포인트와의 WAL 거리(`distance`)를 읽습니다. 이 예시에서 `write=0.099 s`로 짧은 것은 데이터가 작아 `shared_buffers`에 거의 다 들어가고 저장 장치가 빠르기 때문일 가능성이 큽니다. 실제 운영 시스템에서는 훨씬 길게 나올 수 있습니다.

## 체크포인트 로그와 통계 읽기

설정을 바꾸기 전에 지금 상태를 숫자로 남겨야 합니다. 먼저 체크포인트 통계입니다. PostgreSQL 16까지는 `pg_stat_bgwriter`에 있습니다.

```sql
SELECT checkpoints_timed,
       checkpoints_req,
       round(100.0 * checkpoints_req
             / NULLIF(checkpoints_timed + checkpoints_req, 0), 1) AS req_pct,
       buffers_checkpoint,
       buffers_clean,
       buffers_backend,
       checkpoint_write_time,
       checkpoint_sync_time,
       stats_reset
FROM pg_stat_bgwriter;
```

각 열의 의미는 이렇습니다. `checkpoints_timed`와 `checkpoints_req`는 앞서 본 두 종류의 횟수입니다. `buffers_checkpoint`는 체크포인트가 쓴 버퍼 수, `buffers_clean`은 백그라운드 라이터가 쓴 버퍼 수, `buffers_backend`는 백엔드가 직접 쓴 버퍼 수입니다. `checkpoint_write_time`과 `checkpoint_sync_time`은 체크포인트의 쓰기·fsync에 쓴 누적 밀리초입니다. 실습 마지막에 조회한 값은 다음과 같았습니다.

```text
 checkpoints_timed | checkpoints_req | buffers_checkpoint | buffers_backend
-------------------+-----------------+--------------------+-----------------
                 1 |               3 |              48838 |           61741
```

여기서 `checkpoints_req`가 3인 이유는 실습 중에 제가 측정 구간을 맞추려고 `CHECKPOINT` 명령을 직접 세 번 실행했기 때문입니다. 즉 수동 체크포인트도 요청 기준으로 집계되므로, 요청 기준 비율이 높다고 곧바로 `max_wal_size`가 작다고 단정하면 안 됩니다. 그리고 이 실습에서는 `buffers_backend`(61741)가 `buffers_checkpoint`(48838)보다 큽니다. 데이터가 `shared_buffers` 기본값 128MB를 넘어서는 스케일에서 백엔드가 공간을 직접 비우느라 더티 페이지를 쓴 결과일 수 있습니다. 운영에서 이 값이 지속적으로 크면 `shared_buffers`, 백그라운드 라이터 설정, 체크포인트 간격을 함께 살펴볼 이유가 됩니다. 단, 17 이상에서는 체크포인트 관련 열이 `pg_stat_checkpointer`로 이동하고(`num_timed`, `num_requested`, `buffers_written` 등), 백엔드 쓰기 통계는 `pg_stat_io` 뷰에서 봅니다. 열 이름이 다르므로 버전에 맞는 공식 문서를 확인하세요.

통계는 서버 시작 이후, 혹은 마지막 리셋 이후의 누적값입니다. 하루 중 어느 시간대의 문제인지 알려면 두 시점의 값을 저장해 차이를 구해야 합니다. 간단한 방법은 임시 테이블에 스냅샷을 남기는 것입니다.

```sql
-- 측정 시작 시점 스냅샷
CREATE TEMP TABLE ckpt_snap AS
SELECT now() AS ts, checkpoints_timed, checkpoints_req,
       buffers_checkpoint, buffers_backend,
       checkpoint_write_time, checkpoint_sync_time
FROM pg_stat_bgwriter;

-- ... 부하 구간 이후 비교
SELECT b.checkpoints_timed - s.checkpoints_timed AS d_timed,
       b.checkpoints_req   - s.checkpoints_req   AS d_req,
       b.buffers_checkpoint - s.buffers_checkpoint AS d_buf_ckpt,
       b.buffers_backend    - s.buffers_backend    AS d_buf_backend,
       (b.checkpoint_write_time - s.checkpoint_write_time) / 1000.0 AS d_write_sec,
       now() - s.ts AS elapsed
FROM pg_stat_bgwriter b, ckpt_snap s;
```

`CREATE TEMP TABLE`은 현재 세션에서만 보이므로 같은 세션을 유지해야 합니다. 장기 관찰이 필요하면 별도 모니터링 도구가 주기적으로 이 뷰를 수집하게 하는 편이 낫습니다.

## max_wal_size와 checkpoint_timeout 정하기

`checkpoint_timeout`은 체크포인트 사이의 최대 시간입니다. 기본 5분이고 허용 범위는 30초에서 1일입니다. `max_wal_size`는 "자동 체크포인트 사이에 WAL이 커질 수 있는 한도의 목표치"입니다. 이 값은 하드 리밋이 아니라 소프트 한도입니다. 복제 슬롯이 WAL을 붙잡고 있거나 `archive_command` 실패로 보관 대기 파일이 쌓이는 등의 경우 실제 디렉터리 크기가 이 값을 넘을 수 있습니다. `min_wal_size`는 반대로 WAL 파일을 지우지 않고 재활용하려고 남겨 두는 하한입니다.

공식 문서의 설명을 풀어 쓰면, 시간 간격이 `checkpoint_timeout`이고 양 한도가 `max_wal_size`이며 둘 중 먼저 오는 쪽이 체크포인트를 일으킵니다. 따라서 목표는 "평소 부하에서는 시간 기준(`timed`)으로 체크포인트가 돌고, WAL 양 기준(`req`)은 예외적인 폭주 때만 발생하게" 하는 것입니다. 이를 위한 조정 순서는 다음과 같이 잡을 수 있습니다.

1. 현재 `checkpoints_timed`와 `checkpoints_req` 증가량, 로그의 `distance` 값을 일정 기간 기록합니다.
2. `req` 비율이 높고 로그의 시작 사유가 대부분 `wal`이면, 체크포인트 간격 동안 생기는 WAL 양(`distance`)보다 `max_wal_size`가 작다는 뜻이므로 한도를 키웁니다. 대략 `checkpoint_timeout` 동안 생기는 WAL 양의 1.5배에서 2배를 후보로 두고 디스크 여유와 함께 검토합니다. 이 배수는 제가 정한 출발점일 뿐 공식 권장 공식이 아닙니다.
3. 그다음에야 `checkpoint_timeout`을 늘릴지 판단합니다. 간격을 늘리면 체크포인트 횟수가 줄어 I/O가 완만해지고 풀 페이지 쓰기도 줄지만, 크래시 후 재생할 WAL이 늘어 복구 시간이 늘어납니다.
4. 변경은 한 번에 한 가지씩 하고, 같은 부하 시간대의 지표를 다시 비교합니다.

복구 시간 측면에서는 이렇게 생각합니다. WAL 재생 속도는 환경마다 다르므로, 허용 가능한 복구 시간(RTO, Recovery Time Objective: 장애 후 서비스를 되살리기까지 허용되는 시간)에서 거꾸로 계산하려면 실제 복구 리허설로 "WAL 1GB를 재생하는 데 몇 초가 걸리는가"를 측정해야 합니다. 저는 그런 운영 측정을 이 글에서 수행하지 않았으므로 일반적인 수치를 제시하지 않습니다. 앞서 기반 기술의 크래시 복구에서 본 것처럼 간격이 길수록 재생량이 늘어난다는 방향만 확실합니다.

`checkpoint_completion_target`은 체크포인트의 쓰기를 간격의 몇 퍼센트 시간에 걸쳐 퍼뜨릴지를 정합니다. 기본값 0.9(PostgreSQL 14부터)는 "간격의 90%에 걸쳐 천천히 쓰라"는 뜻이어서, 체크포인트가 I/O를 한꺼번에 쏟지 않고 완만하게 쓰게 합니다. 예전 기본값은 0.5였습니다. 이 값을 높이면 쓰기가 완만해지지만 끝나는 시점이 늦어지므로 다음 체크포인트와의 간격이 충분해야 합니다.

| 설정 | 늘리면 | 줄이면 | 함께 볼 지표 |
|---|---|---|---|
| `max_wal_size` | WAL 기준 체크포인트 감소, 디스크 사용 증가 | 요청 체크포인트 증가, I/O 출렁임 | `checkpoints_req`, 로그 `distance`, `pg_ls_waldir()` |
| `checkpoint_timeout` | 체크포인트 횟수 감소, 풀 페이지 쓰기 감소, 복구 시간 증가 | 복구 시간 단축, 체크포인트 쓰기와 WAL 증가 | `checkpoints_timed`, `wal_fpi`, 복구 리허설 시간 |
| `checkpoint_completion_target` | 쓰기가 완만하게 퍼짐 | 쓰기가 간격 초반에 몰림 | 로그 `write`, I/O 대기 |
| `min_wal_size` | WAL 파일 재활용 증가, 파일 생성 비용 감소 | 한가한 때 WAL 디렉터리 축소 | 로그의 `added`/`removed`/`recycled` |

## 풀 페이지 쓰기와 체크포인트 직후 WAL 폭증

여기서부터가 이 글에서 가장 헷갈리는 부분입니다. 체크포인트를 자주 하면 WAL이 늘어난다는 사실입니다. 이유는 풀 페이지 쓰기(full-page writes)입니다. 운영체제는 보통 4KB 단위로, PostgreSQL 페이지는 8KB 단위로 쓰기 때문에, 전원이 나가는 순간 8KB 페이지의 절반만 디스크에 반영되는 찢어진 페이지(torn page)가 생길 수 있습니다. 그러면 페이지가 반쯤 새것이고 반쯤 옛것이어서, WAL 레코드("이 위치에 이 값을 넣어라")만으로는 복구할 수 없습니다.

그래서 PostgreSQL은 `full_page_writes`가 켜져 있으면(기본값 on), 체크포인트 이후 어떤 페이지를 처음 고칠 때 그 페이지의 전체 내용(FPI, Full Page Image)을 WAL에 함께 기록합니다. 복구할 때는 이 전체 이미지로 페이지를 통째로 되살린 뒤 이후의 작은 변경 레코드를 이어서 적용하면 됩니다. 앞서 기반 기술의 LSN 이야기와 이어 보면, "이 페이지가 마지막 체크포인트 이후 처음 수정되는가"는 페이지에 기록된 LSN과 체크포인트의 redo 지점을 비교해서 판단합니다.

이 때문에 체크포인트 직후에는 같은 양의 변경이라도 WAL이 훨씬 많이 생깁니다. 각 페이지의 첫 수정마다 8KB가 통째로 기록되기 때문입니다. 체크포인트 간격이 길면 같은 페이지가 간격 안에서 여러 번 고쳐져도 FPI는 한 번만 기록되므로 총 FPI 양이 줄어듭니다. 반대로 간격이 짧으면 체크포인트마다 FPI가 다시 쌓입니다. 그래서 "체크포인트를 너무 자주 하면 WAL이 부풀고 I/O가 불안정해진다"는 말이 나옵니다.

실제로 `pg_waldump`의 통계 모드로 WAL 파일 하나(16MB)의 레코드 종류별 크기를 보면 이 현상이 보입니다. 실습의 한 구간에서 나온 결과 일부입니다.

```text
Type                         N      (%)   Record size (%)    FPI size       (%)   Combined size (%)
Transaction/COMMIT       22401 (16.20)        761634 (8.35)          0   (0.00)         761634 (4.64)
Heap2/PRUNE              22921 (16.57)       1543057 (16.91)   6668811  (91.51)        8211868 (50.03)
Heap/INSERT              22260 (16.09)       1758540 (19.27)         0   (0.00)        1758540 (10.71)
Heap/HOT_UPDATE          67055 (48.48)       4843538 (53.08)     78085   (1.07)        4921623 (29.99)
Btree/INSERT_LEAF          145  (0.10)          8029  (0.09)    540450   (7.42)         548479  (3.34)
```

이 한 파일에서는 `Heap2/PRUNE` 레코드가 건수로는 16.6%인데 결합 크기로는 50%를 차지합니다. FPI 크기가 91.5%이기 때문입니다. 레코드 자체는 작지만 풀 페이지 이미지가 붙으면서 크기가 커진 것입니다. 이 한 파일은 체크포인트 직후 구간이라는 점을 감안해서 읽어야 합니다. 전체 WAL이 항상 이런 비율이라는 뜻은 아닙니다. 운영에서도 같은 방법으로 "WAL 크기를 키우는 주범이 FPI인가, 아니면 레코드 자체인가"를 구분할 수 있습니다.

`full_page_writes`를 끄면 이 비용이 사라지지만, 찢어진 페이지에서 복구에 실패할 위험을 떠안습니다. 파일시스템과 저장 장치가 8KB 쓰기를 원자적으로 보장하는 특별한 환경이 아니라면 끄지 않는 것이 기본 원칙이고, 공식 문서도 같은 경고를 합니다. 대신 `wal_compression`으로 FPI를 압축하는 방법이 훨씬 안전한 완화책입니다. 다음 절에서 이어서 다룹니다.

## WAL 버퍼·압축·동기 커밋 설정

`wal_compression`을 켜면 풀 페이지 이미지를 압축해 WAL에 기록합니다. PostgreSQL 15부터는 `pglz` 외에 `lz4`, `zstd`를 선택할 수 있으나, 빌드 옵션에 해당 라이브러리가 포함되어야 합니다. 대가는 CPU 사용량입니다. WAL을 쓸 때 압축하고 복구·복제 때 풀어야 하기 때문입니다. 이 글의 실습에서 `checkpoint_timeout`과 `wal_compression`을 바꿔 같은 `pgbench`(클라이언트 4개, 20초)를 돌린 결과는 다음과 같습니다. 각 행은 측정 직전에 `CHECKPOINT`를 실행하고 `pg_stat_wal`을 리셋한 뒤 한 번씩만 돌린 값입니다.

| 조건 | 생성된 WAL | FPI 수 | 처리량(tps) |
|---|---|---|---|
| timeout 30s, 압축 off | 169MB | 16,668 | 약 5,165 |
| timeout 15min, 압축 off | 168MB | 16,754 | 약 4,980 |
| timeout 15min, 압축 on(pglz) | 67MB | 17,897 | 약 5,641 |

이 표에서 읽을 수 있는 것은 두 가지입니다. 첫째, 이 작은 데이터셋에서는 `checkpoint_timeout`을 30초에서 15분으로 늘려도 WAL 양이 거의 같았습니다. 측정 직전에 수동 체크포인트를 실행했고 20초 구간 안에서는 어느 쪽도 추가 자동 체크포인트가 거의 없었기 때문에 이 설정 차이가 드러나지 않은 것입니다. 즉 이 실험은 "간격을 늘리면 WAL이 줄어든다"는 일반 주장을 증명하지 못합니다. 그 주장을 확인하려면 간격보다 충분히 긴 측정 구간과 `shared_buffers`보다 큰 데이터가 필요합니다. 둘째, 압축을 켜자 같은 부하에서 WAL이 169MB에서 67MB로 줄었습니다. FPI 수는 비슷한데 크기가 작아졌다는 뜻입니다. tps가 오히려 높게 나온 것은 한 번씩만 잰 샌드박스 값의 흔들림일 가능성이 크므로, "압축하면 빨라진다"고 해석하면 안 됩니다. CPU를 더 쓰는 대신 WAL I/O가 줄어드는 거래라는 정도로만 받아들이세요.

`wal_buffers`는 WAL 레코드를 파일에 쓰기 전에 모아 두는 공유 메모리입니다. 기본값 -1은 `shared_buffers`의 1/32(최대 한 WAL 세그먼트인 16MB)로 자동 결정됩니다. 실습 서버에서 512(8kB 단위) 즉 4MB로 나온 것이 128MB의 1/32입니다. 동시 쓰기 세션이 많아 WAL 버퍼가 가득 차서 세션이 직접 WAL을 써야 하는 일이 잦다면 `pg_stat_wal.wal_buffers_full` 값이 올라갑니다. 실습에서는 0이었으므로 이 환경에서는 버퍼가 병목이 아니었습니다.

`synchronous_commit`은 커밋 때 WAL fsync를 기다릴지 정합니다. 끄면(`off`) 커밋이 빨라지지만 서버가 비정상 종료될 때 최근 몇 개 커밋을 잃을 수 있습니다. 데이터가 깨지지는 않고 마지막 커밋 일부가 사라지는 정도의 위험인데, 그 허용 여부는 업무가 정해야 합니다. 조회·로그성 데이터에만 세션 단위(`SET LOCAL synchronous_commit = off`)로 쓰는 식으로 범위를 좁히는 것이 안전합니다. 이 설정은 위에서 본 fsync 횟수와 직결되므로, 앞서 기반 기술의 fsync 설명이 이 절의 판단 근거입니다.

## 진단 쿼리 모음

아래 쿼리는 읽기 전용이며 모두 PostgreSQL 16에서 확인한 형태입니다. 첫째는 WAL 생성량 통계입니다.

```sql
SELECT wal_records,
       wal_fpi,
       round(100.0 * wal_fpi / NULLIF(wal_records, 0), 2) AS fpi_per_100_records,
       pg_size_pretty(wal_bytes) AS wal_size,
       wal_buffers_full,
       wal_write,
       wal_sync,
       stats_reset
FROM pg_stat_wal;
```

```text
 wal_records | wal_fpi | wal_bytes | wal_buffers_full | wal_write | wal_sync
-------------+---------+-----------+------------------+-----------+----------
      698169 |   17897 |  68084903 |                0 |    100687 |   100674
```

`wal_fpi`가 `wal_records`에 비해 높고 `wal_bytes`가 큰 시스템은 풀 페이지 이미지가 WAL 크기를 키우고 있을 가능성이 큽니다. `wal_write`와 `wal_sync`가 비슷하게 높다는 것은 WAL을 쓸 때마다 fsync를 하고 있다는 뜻이며, 앞서 본 `synchronous_commit=on`의 일반적인 모습입니다. 둘째는 현재 WAL 디렉터리 크기입니다.

```sql
SELECT count(*) AS wal_files,
       pg_size_pretty(sum(size)) AS total
FROM pg_ls_waldir();
```

실습 끝 시점에는 22개 파일, 352MB였습니다. 이 값이 `max_wal_size`보다 지속적으로 크면 복제 슬롯이나 보관 실패로 WAL이 지워지지 못하고 있는지 의심해야 합니다. 이때는 다음 쿼리로 슬롯이 붙잡고 있는 WAL의 양을 확인합니다.

```sql
SELECT slot_name, slot_type, active,
       pg_size_pretty(pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn)) AS retained_wal
FROM pg_replication_slots
ORDER BY pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn) DESC;
```

셋째는 일정 구간의 WAL 생성량을 LSN 차이로 재는 방법입니다. 측정 구간의 앞뒤에서 `pg_current_wal_lsn()`을 기록하면 됩니다.

```sql
-- 구간 시작
SELECT pg_current_wal_lsn() AS start_lsn \gset
-- ... 업무 부하 구간 ...
SELECT pg_size_pretty(pg_wal_lsn_diff(pg_current_wal_lsn(), :'start_lsn')) AS wal_generated;
```

`\gset`은 `psql`의 메타 명령으로 쿼리 결과를 변수에 저장하고 `:'start_lsn'`으로 꺼내 씁니다. 실습에서 같은 방식으로 20초 구간의 WAL 생성량(예: 169MB)을 얻었습니다. 마지막으로 마지막 체크포인트 정보는 `pg_control_checkpoint()`로 조회합니다.

```sql
SELECT checkpoint_lsn, redo_lsn, timeline_id, full_page_writes, checkpoint_time
FROM pg_control_checkpoint();
```

`redo_lsn`이 크래시 복구가 시작될 위치입니다. 현재 LSN과 `redo_lsn`의 차이가 곧 지금 크래시가 나면 재생해야 할 WAL의 양에 가깝습니다. 이 값이 목표 복구 시간에 비해 크다면 체크포인트가 충분히 따라잡고 있는지 점검하세요. 위의 쿼리들은 `pg_monitor` 권한이나 슈퍼유저 권한이 필요한 항목이 있으니, 운영 계정으로 실행하기 전에 권한을 확인하세요.

## 업무 예시: 야간 배치 직후 응답이 출렁이는 상황의 점검 순서

가상의 상황입니다. 매일 새벽 대량 갱신 배치가 도는 PostgreSQL이 있고, 배치 중 또는 직후에 조회 응답 시간이 불규칙하게 튀며, 디스크 사용량이 아침에 평소보다 크다는 불만이 접수되었다고 가정하겠습니다. 이는 제가 겪은 장애가 아니라 점검 순서를 설명하기 위해 만든 시나리오입니다.

첫 단계는 증상을 숫자로 바꾸는 것입니다. 배치 시작 전과 종료 후에 `pg_stat_bgwriter`와 `pg_stat_wal`의 스냅샷을 남기고 차이를 구합니다. 같은 시간 동안 `log_checkpoints` 로그에서 체크포인트 시작 사유와 `distance`, `write`·`sync` 시간을 정리합니다. 이때 `checkpoints_req` 증가량이 `timed`보다 크고 로그 사유가 대부분 `wal`이면 배치 중 WAL 폭증이 한도를 넘겨 체크포인트가 연달아 일어났다는 가설이 섭니다.

두 번째 단계는 원인 분해입니다. `pg_stat_wal`의 `wal_fpi` 비중이 높은지, 로그의 `distance`가 `max_wal_size`와 비교해 얼마나 큰지 봅니다. FPI가 많다면 짧은 체크포인트 간격이 WAL을 부풀리는 구조이므로 `max_wal_size`와 `checkpoint_timeout`을 함께 늘리는 방향, 또는 `wal_compression` 검토가 후보입니다. 한편 배치가 `UPDATE` 한 번에 수백만 행을 고쳐 WAL이 부풀었다면, 배치를 나눠 커밋하거나 인덱스를 줄이는 것이 근본적인 해법일 수 있습니다. 설정 조정은 증상을 완화할 뿐 쓰기량 자체를 없애지 못합니다.

세 번째 단계는 변경과 검증입니다. 변경은 `ALTER SYSTEM SET max_wal_size = '...'` 후 `SELECT pg_reload_conf()`로 반영합니다. 이 두 설정은 재시작 없이 리로드로 적용됩니다. 한 번에 한 항목만 바꾸고, 같은 요일·같은 배치를 기준으로 다시 스냅샷을 비교합니다. 디스크 여유가 `max_wal_size`를 올린 만큼 충분한지, 복구 리허설에서 재생 시간이 목표 이내인지도 같이 확인합니다. 변경 전 값과 사유를 기록해 두면 되돌리기도 쉽습니다.

```sql
ALTER SYSTEM SET max_wal_size = '4GB';        -- 예시 값, 반드시 워크로드와 디스크로 산정
ALTER SYSTEM SET checkpoint_timeout = '15min'; -- 예시 값
SELECT pg_reload_conf();
SHOW max_wal_size;
```

## 한계와 적용 기준 Q&A

### Q. max_wal_size는 클수록 좋은가요?

아닙니다. 키우면 체크포인트가 덜 자주 일어나 I/O가 완만해지지만, 크래시 복구 때 재생할 WAL이 늘고, WAL 디렉터리가 차지하는 디스크도 늘며, 복제 지연이 있을 때 보관해야 할 양도 커집니다. 디스크가 가득 차면 서버가 멈추므로 `max_wal_size`는 디스크 여유와 복구 목표 시간 사이에서 정해야 합니다. 또 소프트 한도라서 설정값만 믿고 용량을 산정하면 안 됩니다.

### Q. checkpoints_req 비율이 높으면 항상 문제인가요?

그렇지 않습니다. 수동 `CHECKPOINT`, 백업 시작, 정상 종료도 요청으로 집계되기 때문입니다. 이 글의 실습에서도 제가 직접 실행한 수동 체크포인트 때문에 값이 올라갔습니다. 로그의 시작 사유가 `wal`인 비율과 `distance` 값을 함께 보고 판단하세요. 배치나 마이그레이션처럼 가끔 폭주하는 구간에서만 요청 기준이 늘어난다면 의도한 동작일 수 있습니다.

### Q. full_page_writes를 꺼서 WAL을 줄여도 되나요?

권하지 않습니다. 찢어진 페이지에서 복구가 실패하거나 조용히 데이터가 손상될 위험이 있습니다. 8KB 원자 쓰기를 보장한다고 검증된 스토리지·파일시스템 조합에서만 고려할 수 있고, 그 검증 책임은 운영자에게 있습니다. 대부분의 경우 `wal_compression`과 체크포인트 간격 조정이 더 안전한 대안입니다.

### Q. wal_compression은 켜두면 항상 이득인가요?

WAL I/O와 크기는 줄어들지만 CPU를 더 씁니다. CPU가 여유 있고 WAL 쓰기나 복제 대역폭이 병목일 때 유리하고, CPU가 이미 포화라면 오히려 손해일 수 있습니다. 이 글의 실습은 WAL이 169MB에서 67MB로 줄어든 것을 보였을 뿐 운영 환경의 이득을 보장하지 않습니다. 켜기 전후에 CPU 사용률과 `pg_stat_wal`을 함께 비교하세요.

### Q. 이 설정만으로 I/O 스파이크가 사라지나요?

아닙니다. 체크포인트 설정은 쓰기를 시간에 퍼뜨리는 도구일 뿐, 쓰기량을 줄이지는 못합니다. 불필요하게 큰 트랜잭션, 과도한 인덱스, 비효율적인 `UPDATE`가 근본 원인이면 쿼리와 스키마를 먼저 손봐야 합니다. 또 저장 장치 성능이 부족하면 설정으로 메울 수 없습니다.

### Q. Oracle이나 MySQL에도 같은 개념이 있나요?

비슷한 구조가 있습니다. Oracle은 Redo Log와 체크포인트, MySQL InnoDB는 Redo Log와 체크포인트(Fuzzy Checkpoint)를 씁니다. 큰 틀은 "변경 로그를 먼저 쓰고 데이터 파일은 나중에 반영한다"로 같지만, 풀 페이지 이미지를 WAL에 넣는 방식이나 파라미터 이름·동작은 제품마다 다릅니다. 이 글의 수치와 설정을 다른 제품에 그대로 옮기지 마세요.

## 마무리

PostgreSQL에서 WAL은 커밋을 빠르고 안전하게 만드는 순차 일지이고, 체크포인트는 그 일지와 데이터 파일 사이의 격차를 정기적으로 메우는 청소 기준점입니다. `max_wal_size`와 `checkpoint_timeout`은 이 청소를 얼마나 자주, 얼마나 완만하게 할지를 정하며, 풀 페이지 쓰기 때문에 체크포인트 직후 WAL이 부풀어 오르는 점이 간격 튜닝의 핵심 변수입니다. 설정을 바꾸기 전에 `pg_stat_bgwriter`·`pg_stat_wal`·체크포인트 로그로 현재 상태를 기록하고, 한 번에 하나씩 바꿔서 같은 부하 구간으로 비교하는 습관이 가장 확실한 튜닝 방법입니다. 복구 시간 목표와 디스크 여유라는 제약을 먼저 확인하는 것도 잊지 마세요.

<h3 class="references-heading">참고 자료</h3>

- [PostgreSQL 16 Documentation: Write-Ahead Logging (WAL) 소개](https://www.postgresql.org/docs/16/wal-intro.html)
- [PostgreSQL 16 Documentation: WAL Configuration](https://www.postgresql.org/docs/16/wal-configuration.html)
- [PostgreSQL 16 Documentation: Write Ahead Log 설정 파라미터](https://www.postgresql.org/docs/16/runtime-config-wal.html)
- [PostgreSQL 16 Documentation: The Cumulative Statistics System (pg_stat_bgwriter, pg_stat_wal)](https://www.postgresql.org/docs/16/monitoring-stats.html)
- [PostgreSQL 16 Documentation: CHECKPOINT](https://www.postgresql.org/docs/16/sql-checkpoint.html)
- [PostgreSQL 16 Documentation: pg_waldump](https://www.postgresql.org/docs/16/pgwaldump.html)
- [PostgreSQL 16 Documentation: pgbench](https://www.postgresql.org/docs/16/pgbench.html)
- [PostgreSQL 16 Documentation: System Administration Functions (pg_wal_lsn_diff, pg_ls_waldir)](https://www.postgresql.org/docs/16/functions-admin.html)
