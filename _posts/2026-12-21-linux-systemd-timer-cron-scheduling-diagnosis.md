---
layout: post
title: "리눅스 systemd timer 입문: cron과 비교해 OnCalendar·Persistent·RandomizedDelaySec로 정기 작업을 안전하게 운영하는 법"
categories: [Infrastructure]
tags: [infrastructure, linux, systemd, systemd-timer, cron, oncalendar, persistent, randomizeddelaysec, journalctl, scheduling]
description: "프로세스·데몬·unit 같은 기반 개념에서 출발해 cron이 일정을 실행하는 방식과 한계, systemd timer와 service unit의 짝 구조, OnCalendar 표기와 systemd-analyze calendar 검증, Persistent·RandomizedDelaySec·겹침 처리, list-timers와 journalctl 진단, cron에서 옮기는 절차와 한계까지 정리합니다."
---

## 먼저 답하기

이 글은 "새벽 2시 정산 스크립트가 어제는 돌았는데 오늘은 안 돌았다. 서버가 그 시간에 꺼져 있었던 것 같은데 확인할 방법이 없다"는 상황에서 출발합니다. 리눅스에서 주기 작업은 오래도록 **cron**이 맡아 왔고, 최근 배포판에서는 **systemd timer**가 같은 일을 하는 또 하나의 방법으로 널리 쓰입니다. 취업 준비생과 서버 운영을 처음 맡는 현업자가 두 방식의 차이를 이해하고, 작업을 옮길 때 무엇을 확인해야 하는지 정리했습니다.

본문의 `systemd-analyze calendar`와 `systemd-analyze verify` 출력은 이 글을 쓰는 환경(systemd 255)에서 직접 실행해 얻었습니다. 다만 이 환경은 systemd가 부팅 프로세스로 돌지 않는 컨테이너여서 타이머를 실제로 **활성화해 돌려 보지는 못했습니다**. 그래서 `systemctl list-timers`와 `journalctl` 출력은 공식 문서가 설명하는 형식을 바탕으로 만든 **형식 예시**이며, 호스트 이름·시각·작업 이름은 모두 가상입니다. 직접 운영해 본 장애 경험이나 통계는 쓰지 않았습니다.

### Q. systemd timer는 한 줄로 무엇인가요?

"언제 실행할지"를 적은 **timer unit**이 "무엇을 실행할지"를 적은 **service unit**을 깨우는 구조입니다. cron이 한 줄에 시간과 명령을 같이 적는 것과 달리 둘을 분리하고, 상태·로그·자원 제한을 systemd의 일반 도구로 다룹니다.

### Q. cron보다 항상 낫나요?

아닙니다. 단순하고 이식성이 필요한 작업은 cron이 더 간단합니다. systemd timer는 로그 추적, 놓친 실행의 보충, 실행 환경 격리, 실행 시각 분산이 필요할 때 장점이 큽니다. 선택 기준은 아래 「cron과 systemd timer 고르는 기준」 절에서 표로 정리합니다.

### Q. 서버가 꺼져 있던 동안의 작업은 어떻게 되나요?

cron은 그 시각에 꺼져 있었다면 실행하지 않고 넘어갑니다(필요하면 anacron 같은 도구를 따로 씁니다). systemd timer는 `Persistent=true`를 켜 두면 마지막 실행 시각을 디스크에 기록해 두었다가, 다시 켜졌을 때 놓친 실행을 한 번 보충합니다. 달력 기반 `OnCalendar=` 타이머에만 해당하는 옵션입니다.

## 먼저 알아둘 기반 기술

이 절은 본문을 읽는 데 필요한 사전 지식을 밑바닥부터 쌓습니다. 정기 작업이 "왜 조용히 실패하는지"를 이해하려면 프로세스와 환경변수, 종료 코드, 시간대까지 알아야 합니다.

### 프로세스와 데몬: 누가 시간을 보고 있는가

**프로세스(process)** 는 실행 중인 프로그램 하나입니다. 그중 사용자가 로그인하지 않아도 백그라운드에서 계속 떠 있는 프로세스를 **데몬(daemon)** 이라고 부릅니다. 정기 작업은 "시계를 계속 보면서 때가 되면 다른 프로그램을 띄워 주는 데몬"이 있어야 성립합니다. cron에서는 `cron`(또는 `crond`)이라는 데몬이, systemd timer에서는 시스템의 1번 프로세스인 `systemd` 자신이 그 역할을 합니다.

이 구분이 필요한 이유는 "정기 작업이 안 돈다"는 증상의 원인 후보가 달라지기 때문입니다. 데몬이 안 떠 있는 것인지, 데몬은 도는데 작업이 실패한 것인지를 나눠 봐야 합니다. 이 개념은 아래 「cron은 어떻게 일정을 실행하는가」 절에서 cron 데몬의 한계를 설명할 때, 그리고 「timer와 service는 짝으로 움직인다」 절에서 systemd가 직접 시계를 본다는 설명으로 이어집니다.

### 환경변수와 셸: 터미널에서 되던 명령이 왜 안 되는가

**환경변수(environment variable)** 는 프로세스가 물려받는 이름·값 쌍이고, 대표적으로 `PATH`는 명령을 찾을 디렉터리 목록입니다. 내가 로그인해 터미널에서 실행하면 `.bashrc` 같은 설정 파일이 읽혀 `PATH`가 풍부하게 채워집니다. 그러나 데몬이 띄우는 프로세스는 로그인 과정을 거치지 않으므로 **최소한의 환경**으로 시작합니다. 그래서 "터미널에서는 잘 되던 스크립트가 정기 작업에서만 실패한다"는 가장 흔한 사고가 생깁니다.

이 사실을 모르면 뒤의 「실습: 유닛 파일 검증과 일정 계산」 절에서 `ExecStart`에 절대 경로를 쓰고 `Environment=`를 명시하라는 이유가 이해되지 않습니다. 또 「cron에서 timer로 옮기는 절차」 절의 체크리스트 첫 항목도 이 개념에 기대고 있습니다.

### 종료 코드와 로그: 성공과 실패를 어디에 적는가

프로세스는 끝날 때 **종료 코드(exit code)** 라는 숫자를 돌려줍니다. 관례적으로 0은 성공, 0이 아니면 실패입니다. 셸에서는 `echo $?`로 직전 명령의 종료 코드를 봅니다. 정기 작업의 가장 큰 위험은 "실패했는데 아무도 모르는 것"이므로, 종료 코드와 표준 출력·표준 오류가 어디에 남는지가 운영 품질을 좌우합니다.

cron은 출력이 있으면 메일로 보내려 하지만 메일 시스템이 없는 서버에서는 흔적이 사라지기 쉽습니다. systemd는 서비스의 출력과 종료 코드를 **저널(journal)** 에 구조화해 저장합니다. 이 차이는 아래 「timer와 service는 짝으로 움직인다」 절의 장점 설명과 「진단: list-timers와 journalctl로 확인하기」 절의 조회 명령에서 그대로 쓰입니다.

### 시간대와 달력: 02:30은 어느 나라의 02:30인가

서버의 시각은 내부적으로 **UTC(협정 세계시)** 를 기준으로 쓰고, 화면에 보일 때만 **시간대(time zone)** 를 적용하는 경우가 많습니다. 한국(KST)은 UTC보다 9시간 빠르며 서머타임이 없지만, 해외 서버는 서머타임(DST)이 있어 어떤 날은 같은 시각이 두 번 오거나 아예 건너뛰기도 합니다. 그래서 "매일 02:30"이라고 적을 때 서버의 시간대가 무엇인지가 일정의 실제 의미를 결정합니다.

이 문제는 아래 「OnCalendar: 달력 표기를 읽고 검증하기」 절에서 시간대를 명시하는 방법과, 「한계와 적용 기준 Q&A」 절에서 서머타임 지역의 주의점으로 다시 나옵니다. 이 글의 예시 출력이 UTC로 찍힌 것도 실행 환경의 시간대가 UTC였기 때문입니다.

### systemd와 unit: 시스템을 "부품 목록"으로 관리하는 방식

**systemd**는 리눅스에서 부팅 후 서비스를 시작·감시하는 관리자입니다. 관리 대상 하나하나를 **unit(유닛)** 이라고 부르며, 종류에 따라 `.service`(프로그램 실행), `.timer`(일정), `.socket`, `.mount` 등으로 나뉩니다. 각 unit은 설정 파일 하나로 정의되고, `systemctl`로 시작·중지·상태 확인을 합니다. 앞서 이 블로그에서 다룬 systemd 서비스 운영 글의 `Restart=`나 `journalctl` 같은 개념이 그대로 이어집니다.

timer는 이 부품 목록에 "시계" 부품 하나를 더한 것입니다. timer unit 자체는 아무 프로그램도 실행하지 않고, 정해진 시각에 **짝이 되는 다른 unit을 시작**시킬 뿐입니다. 이 구조가 아래 「timer와 service는 짝으로 움직인다」 절의 중심입니다.

### 기반 개념 연결 지도

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
|---|---|---|
| 프로세스와 데몬 | cron은 어떻게 일정을 실행하는가 / timer와 service는 짝으로 움직인다 | 시계를 보는 주체(cron 데몬 대 systemd)를 구분해 원인 후보를 나눔 |
| 환경변수와 셸 | 실습: 유닛 파일 검증과 일정 계산 / cron에서 timer로 옮기는 절차 | 최소 환경에서 실패하는 문제를 막는 절대 경로·Environment 설정의 근거 |
| 종료 코드와 로그 | timer와 service는 짝으로 움직인다 / 진단: list-timers와 journalctl로 확인하기 | 성공·실패를 저널에서 추적하는 방법 |
| 시간대와 달력 | OnCalendar: 달력 표기를 읽고 검증하기 | 일정 문자열의 실제 의미와 시간대 명시 |
| systemd와 unit | timer와 service는 짝으로 움직인다 / Persistent·RandomizedDelaySec·겹침 처리 | timer가 다른 unit을 깨우는 구조와 옵션의 위치 |

## cron은 어떻게 일정을 실행하는가

**cron**은 유닉스 계열의 오래된 일정 실행기입니다. 사용자는 **crontab(cron table)** 이라는 표에 "분 시 일 월 요일 명령" 다섯 칸과 명령을 한 줄로 적습니다. 예를 들어 평일 새벽 2시 30분에 스크립트를 실행하는 줄은 다음과 같습니다.

```text
# 분 시 일 월 요일  명령
30 2 * * 1-5  /opt/report/run.sh >> /var/log/report.log 2>&1
```

cron 데몬은 대체로 매 분마다 깨어 일정과 현재 시각을 비교하고, 해당하는 줄의 명령을 셸로 실행합니다. 이 단순함이 cron의 가장 큰 장점이고 수십 년간 살아남은 이유입니다. 그러나 앞서 기반 기술에서 본 문제들이 그대로 약점이 됩니다.

첫째, 환경이 최소입니다. crontab에서 실행되는 명령은 대화형 로그인 환경이 아니므로 `PATH`가 짧고, 그래서 명령을 절대 경로로 쓰지 않으면 실패하기 쉽습니다. 둘째, 출력의 행방입니다. 위 예시처럼 직접 파일로 리다이렉트하지 않으면 출력은 메일로 보내려 하고, 메일 설정이 없으면 사라질 수 있습니다. 셋째, 꺼져 있던 시간의 실행은 보충되지 않습니다. 넷째, 같은 줄이 이전 실행이 끝나기 전에 다시 시작되면 겹쳐 실행될 수 있어 직접 잠금(lock)을 구현해야 합니다.

또 하나 헷갈리기 쉬운 규칙이 있습니다. 표준 cron 설명(`crontab(5)` 매뉴얼)에 따르면 **일(day of month)과 요일(day of week) 칸을 둘 다 `*`가 아닌 값으로 지정하면, 두 조건을 모두 만족할 때가 아니라 둘 중 하나만 만족해도** 실행됩니다. 예를 들어 `0 3 1 * 1`은 "매월 1일이면서 월요일"이 아니라 "매월 1일 또는 매주 월요일"입니다. 구현에 따라 세부 동작이 다를 수 있으므로, 사용하는 배포판의 매뉴얼을 확인해야 합니다.

## timer와 service는 짝으로 움직인다

systemd timer는 이름이 같은 두 파일로 구성하는 것이 기본입니다. `report.timer`는 일정을, `report.service`는 실제 작업을 담습니다. 타이머가 시각이 되면 같은 이름의 서비스를 시작합니다. 이름을 다르게 하려면 timer의 `[Timer]` 절에 `Unit=`으로 대상 서비스를 지정합니다.

<figure class="article-figure"><img src="{{ '/assets/images/linux-systemd-timer-flow.svg' | relative_url }}" alt="왼쪽은 crontab 한 줄을 cron 데몬이 읽어 셸 명령을 실행하는 구조, 오른쪽은 timer unit이 service unit을 시작하고 journal에 로그를 남기며 list-timers로 다음 실행 시각을 보는 구조"><figcaption>cron과 systemd timer의 구조 비교. timer는 일정만 담당하고 실제 작업은 service unit이 실행하며 로그는 journal에 남습니다. 이미지 출처: 직접 제작</figcaption></figure>

이 분리가 주는 이점은 네 가지입니다. 하나, **상태를 한곳에서 봅니다**. 서비스가 마지막으로 성공했는지 실패했는지, 종료 코드가 무엇인지를 `systemctl status report.service`로 봅니다. 둘, **로그가 저널에 모입니다**. 서비스의 표준 출력과 오류가 자동으로 저널에 쌓여 `journalctl -u report.service`로 시간순 조회가 됩니다. 셋, **실행 환경을 선언적으로 제한합니다**. 서비스 unit에는 실행 사용자(`User=`), 작업 디렉터리, 환경변수, 자원 제한, 보안 옵션을 적을 수 있습니다. 넷, **같은 방법으로 수동 실행합니다**. 일정과 무관하게 `systemctl start report.service`로 지금 한 번 돌려 볼 수 있어서 "정기 작업이 정말 되는가"를 기다리지 않고 시험할 수 있습니다.

최소한의 서비스·타이머 쌍은 다음과 같습니다. 파일은 `/etc/systemd/system/`에 둡니다.

```ini
# /etc/systemd/system/report.service
[Unit]
Description=Daily usage report

[Service]
Type=oneshot
User=reportbot
WorkingDirectory=/opt/report
Environment=LANG=ko_KR.UTF-8
ExecStart=/opt/report/run.sh
```

```ini
# /etc/systemd/system/report.timer
[Unit]
Description=Run usage report every weekday 02:30

[Timer]
OnCalendar=Mon..Fri *-*-* 02:30:00
RandomizedDelaySec=300
Persistent=true

[Install]
WantedBy=timers.target
```

서비스의 `Type=oneshot`은 "실행하고 끝나는 작업"이라는 뜻입니다. 데몬처럼 계속 떠 있는 서비스가 아니라 정기 작업에 어울리는 유형이고, 프로그램이 끝날 때까지를 한 번의 활성 상태로 봅니다. 타이머의 `[Install]` 절은 부팅 시 타이머가 자동으로 활성화되도록 `timers.target`에 연결합니다. 중요한 점은 **서비스가 아니라 타이머를 enable** 한다는 것입니다.

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now report.timer
systemctl list-timers report.timer
```

`daemon-reload`는 unit 파일 변경을 systemd에 알리는 명령이고, `enable --now`는 부팅 시 자동 시작 등록과 즉시 시작을 한꺼번에 합니다.

## OnCalendar: 달력 표기를 읽고 검증하기

달력 기반 일정은 `OnCalendar=`에 `요일 연-월-일 시:분:초` 형식으로 적습니다. 모든 부분은 생략하거나 `*`로 쓸 수 있고, 쉼표로 여러 값을, `..`으로 범위를, `/`로 간격을 표현합니다. 자주 쓰는 별칭으로 `hourly`, `daily`, `weekly`, `monthly`가 있습니다. 가장 좋은 점은 **적은 문자열이 실제로 언제 실행되는지를 미리 계산해 볼 수 있다**는 것입니다. `systemd-analyze calendar` 명령이 그 일을 합니다. 아래는 이 글을 쓰는 환경에서 실제로 실행한 결과를 일부 간추린 것입니다.

```text
$ systemd-analyze calendar "Mon..Fri *-*-* 02:30:00" --iterations=2
Normalized form: Mon..Fri *-*-* 02:30:00
    Next elapse: Mon 2026-12-21 02:30:00 UTC
   Iteration #2: Tue 2026-12-22 02:30:00 UTC

$ systemd-analyze calendar "*:0/15" --iterations=2
Normalized form: *-*-* *:00/15:00
    Next elapse: Sun 2026-12-20 23:15:00 UTC
   Iteration #2: Sun 2026-12-20 23:30:00 UTC

$ systemd-analyze calendar "Sat *-*-1..7 04:00:00" --iterations=2
Normalized form: Sat *-*-01..07 04:00:00
    Next elapse: Sat 2027-01-02 04:00:00 UTC
   Iteration #2: Sat 2027-02-06 04:00:00 UTC
```

세 번째 예가 특히 유용합니다. "매월 첫째 토요일"을 `Sat *-*-1..7`로 적으면, 앞서 본 cron과 달리 요일과 날짜가 **둘 다 만족해야** 실행됩니다. 결과 출력이 2027-01-02, 2027-02-06처럼 각 달의 1~7일 중 토요일만 나오는 것을 확인할 수 있습니다. 같은 의도를 cron으로 표현하려면 요일 칸과 일 칸의 OR 규칙 때문에 스크립트 안에서 날짜를 한 번 더 검사해야 합니다.

잘못된 표기는 이렇게 즉시 거부됩니다.

```text
$ systemd-analyze calendar "Mon..Fri 25:00"
Failed to parse calendar specification 'Mon..Fri 25:00': Invalid argument
```

앞서 기반 기술에서 본 시간대 문제는 `OnCalendar`에서 시간대를 붙여 명시할 수 있습니다. 공식 매뉴얼(`systemd.time(7)`)에 따르면 달력 표현 끝에 `Asia/Seoul`이나 `UTC` 같은 시간대 이름을 덧붙일 수 있고, 생략하면 시스템의 로컬 시간대를 씁니다. 이 기능은 systemd 버전에 따라 지원 여부가 다를 수 있으므로 운영 서버의 버전에서 `systemd-analyze calendar`로 먼저 해석해 보세요. 또 서버 시간대를 `timedatectl`로 확인하는 습관도 필요합니다.

```bash
timedatectl | grep -E "Time zone|System clock"
systemd-analyze calendar "*-*-* 02:30:00 Asia/Seoul" --iterations=1
```

달력이 아니라 **경과 시간** 기준 일정도 있습니다. `OnBootSec=10min`은 부팅 후 10분, `OnUnitActiveSec=1h`는 대상 서비스가 마지막으로 활성화된 뒤 1시간마다 실행한다는 뜻입니다. 이를 **monotonic(단조) 타이머**라고 부르고, 벽시계 시각이 아니라 흐른 시간으로 센다는 점이 다릅니다. 시간 길이를 표현하는 문자열은 `systemd-analyze timespan "1h 30min"`으로 계산해 볼 수 있습니다. 실제 실행에서 `Human: 1h 30min`, `μs: 5400000000`이 나왔습니다.

## Persistent·RandomizedDelaySec·겹침 처리

일정 문자열보다 운영 품질을 더 크게 좌우하는 것이 옵션들입니다.

**Persistent=true**는 놓친 실행의 보충입니다. 매뉴얼에 따르면 이 옵션을 켠 타이머는 마지막 실행 시각을 디스크에 저장해 두고, 타이머가 다시 활성화될 때 그 사이에 실행했어야 할 일정이 있었다면 **즉시 한 번** 서비스를 시작합니다. 서버가 자정부터 새벽 4시까지 점검으로 꺼져 있었더라도 부팅 직후에 새벽 2시 30분 작업이 한 번 실행되는 식입니다. 여러 번 놓쳤더라도 밀린 횟수만큼 실행하지 않고 한 번만 보충한다는 점을 기억해야 합니다. 그리고 이 옵션은 `OnCalendar=`로 정의한 달력 타이머에만 의미가 있습니다.

**RandomizedDelaySec**는 실행 시각의 분산입니다. 서버 200대가 정각 02:30에 한꺼번에 같은 저장소에서 파일을 내려받는다면 그 순간 부하가 몰립니다. `RandomizedDelaySec=300`이면 예정 시각에서 0~300초 사이의 무작위 지연을 더합니다. 지연 값은 기본적으로 실행 때마다 달라지고(`FixedRandomDelay=yes`를 쓰면 같은 머신에서 고정됩니다), 정확한 시각이 중요한 작업에는 어울리지 않습니다.

**AccuracySec**는 정밀도입니다. 기본값이 1분이어서, 타이머는 지정 시각 뒤 최대 1분 안의 가까운 시점에 실행될 수 있습니다. 전력 소모를 줄이려고 여러 타이머를 묶어 깨우기 위한 설계이므로, 초 단위 정확성이 필요하면 `AccuracySec=1s`처럼 줄입니다.

**겹침 처리**에 대해서는 좋은 소식이 있습니다. 매뉴얼에 따르면 타이머가 만료되었을 때 대상 unit이 **이미 활성 상태이면 다시 시작하지 않고 그대로 둡니다**. 그래서 이전 실행이 아직 끝나지 않았는데 다음 일정이 도래해도, 기본적으로 같은 서비스가 두 개 동시에 뜨지 않습니다. cron에서 직접 잠금 파일을 만들던 문제가 구조적으로 줄어드는 셈입니다. 다만 이것은 "같은 서비스 unit" 기준이며, 서로 다른 unit이 같은 파일을 쓰는 충돌까지 막아 주지는 않습니다.

| 옵션 | 기본 동작 | 켜면 | 주의 |
|---|---|---|---|
| `Persistent=` | 꺼진 동안의 실행은 사라짐 | 재가동 후 놓친 일정을 한 번 보충 | 달력 타이머에만 의미, 밀린 횟수만큼 실행하지는 않음 |
| `RandomizedDelaySec=` | 정시에 실행 | 0~지정 초 사이 무작위 지연 | 정확한 시각이 필요한 작업에는 부적합 |
| `AccuracySec=` | 1분 이내로 느슨하게 | 초 단위로 정밀하게 | 정밀도를 높이면 깨우는 횟수가 늘 수 있음 |
| 대상 unit이 활성일 때 | 다시 시작하지 않음 | — | 서로 다른 unit 간 충돌은 별도 해결 |

## 실습: 유닛 파일 검증과 일정 계산

파일을 만든 뒤 활성화하기 전에 **문법과 참조 오류를 정적으로 검사**하는 것이 가장 안전합니다. `systemd-analyze verify`가 그 도구입니다. 이 글을 쓰는 환경에서 위의 두 파일을 임시 디렉터리에 놓고 실행했을 때 출력이 없었고(오류 없음), 종료 코드도 0이었습니다.

```bash
mkdir -p /tmp/units && cd /tmp/units
# report.service, report.timer 를 이 디렉터리에 저장했다고 가정
systemd-analyze verify ./report.service ./report.timer
echo "verify exit code: $?"
```

`verify`는 "문제가 없으면 조용하다"는 점이 중요합니다. 일부러 오류를 만들어 보면 감을 잡기 좋습니다. 예를 들어 `ExecStart=run.sh`처럼 **상대 경로**로 적으면 앞서 기반 기술에서 본 환경 문제를 정적 검사 단계에서 잡을 수 있습니다. 실제로 `ExecStart=run.sh`만 적은 서비스를 이 환경에서 검사하자 `x.service: Command run.sh is not executable: No such file or directory`라는 오류와 종료 코드 1이 나왔습니다. systemd는 `ExecStart`의 첫 토큰을 절대 경로로 요구하므로, 이런 실수는 실행 전에 걸러집니다.

수동 실행으로 동작을 확인하는 순서는 다음과 같습니다.

```bash
# 1) 일정 해석 확인
systemd-analyze calendar "Mon..Fri *-*-* 02:30:00" --iterations=3

# 2) 일정과 무관하게 서비스 한 번 수동 실행
sudo systemctl start report.service
systemctl status report.service --no-pager

# 3) 종료 코드와 출력 확인
journalctl -u report.service -n 50 --no-pager
```

2단계의 `status`에서 oneshot 서비스는 끝난 뒤 `inactive (dead)`로 보이는 것이 정상이고, 마지막 실행의 종료 코드와 `Main PID ... (code=exited, status=0/SUCCESS)` 같은 줄로 성공 여부를 판단합니다. 이 줄의 형식은 공식 문서와 일반적인 사용 예를 따른 것이며, 이 글을 쓴 환경에서 직접 관찰한 출력은 아닙니다.

## 진단: list-timers와 journalctl로 확인하기

정기 작업이 안 돈다는 신고가 들어오면 다음 순서로 원인 후보를 좁힙니다.

**1단계: 타이머가 활성인가, 다음 실행은 언제인가.** `systemctl list-timers`는 활성 타이머의 다음·이전 실행 시각을 한 표로 보여 줍니다. 아래는 형식 예시입니다.

```text
NEXT                         LEFT      LAST                         PASSED    UNIT          ACTIVATES
Mon 2026-12-21 02:31:47 KST  3h 20min  Sun 2026-12-20 02:33:12 KST  20h ago   report.timer  report.service
```

`NEXT`가 비어 있거나 목록에 타이머가 없다면 타이머 자체가 enable/start 되지 않은 것입니다. 서비스만 enable하고 타이머를 빠뜨리는 실수가 흔합니다. 또 `RandomizedDelaySec`와 `AccuracySec` 때문에 `NEXT`가 지정 시각(02:30)보다 약간 뒤(02:31:47)로 찍히는 것은 정상입니다.

**2단계: 서비스가 실제로 시작되었는가.** `LAST`와 `PASSED`로 마지막 실행 시각을 보고, 저널에서 그 시각 근처의 시작·종료 기록을 찾습니다.

```bash
journalctl -u report.service --since "2026-12-20 02:00" --until "2026-12-20 03:30" --no-pager
journalctl -u report.timer -n 20 --no-pager
```

**3단계: 시작은 했는데 실패했는가.** 서비스가 `failed` 상태이면 종료 코드와 마지막 출력에 원인이 있습니다.

```bash
systemctl --failed
systemctl status report.service --no-pager
```

**4단계: 일정이 의도와 다르게 해석되었는가.** 타이머 파일의 `OnCalendar`를 `systemd-analyze calendar`에 넣어 NEXT가 기대와 같은지 비교합니다. 시간대 불일치(서버는 UTC, 나는 KST로 생각)가 의외로 자주 범인입니다.

| 증상 | 의심할 곳 | 확인 명령 |
|---|---|---|
| 목록에 타이머가 없다 | timer를 enable/start 하지 않음 | `systemctl is-enabled report.timer`, `systemctl list-timers --all` |
| NEXT 시각이 이상하다 | 시간대 또는 OnCalendar 해석 | `timedatectl`, `systemd-analyze calendar` |
| 시작은 하는데 바로 failed | 환경·권한·경로 | `journalctl -u report.service`, `systemctl status` |
| 서버 재부팅 뒤 실행이 사라졌다 | Persistent 미설정 | 타이머 파일의 `[Timer]` 절 확인 |
| 같은 작업이 두 번 실행된 것 같다 | 같은 일을 하는 cron이 남아 있음 | `crontab -l`, `/etc/cron.d/` 확인 |

마지막 행이 마이그레이션 직후 가장 흔한 문제입니다. timer로 옮기고도 기존 crontab 줄을 지우지 않아서 두 방식이 모두 작업을 실행하는 경우입니다.

## cron에서 timer로 옮기는 절차

옮기기 전에 **옮길 이유**를 먼저 적어 보세요. "새 방식이어서"는 이유가 되지 못합니다. 로그가 필요하다, 놓친 실행을 보충해야 한다, 자원 제한을 걸어야 한다 같은 이유가 있어야 합니다. 그 위에서 다음 순서를 권합니다.

1. 기존 crontab 줄을 그대로 복사해 두고, 줄의 환경(`PATH`, `MAILTO`, 작업 디렉터리, 실행 사용자)을 확인합니다.
2. 명령을 서비스의 `ExecStart=`로 옮깁니다. 앞서 기반 기술에서 본 대로 **절대 경로**를 쓰고, 필요한 환경은 `Environment=`로 명시합니다. 셸 기능(파이프, 리다이렉트)이 필요하면 `ExecStart=/bin/bash -c '...'`로 감싸거나 스크립트 파일로 분리합니다.
3. 일정을 `OnCalendar=`로 바꾸고 `systemd-analyze calendar`로 기존 cron과 같은 시각이 나오는지 비교합니다.
4. `systemd-analyze verify`로 정적 검사하고, `systemctl start`로 수동 실행해 종료 코드와 저널을 확인합니다.
5. **한동안 두 방식을 병행하지 말고**, 새 방식 활성화와 동시에 기존 crontab 줄을 주석 처리해 겹침을 막습니다. 롤백은 주석을 풀고 타이머를 `disable --now` 하는 것입니다.
6. 첫 며칠은 `list-timers`와 저널을 매일 확인해 일정이 의도대로 도는지 봅니다.

cron의 `*/5 * * * *`처럼 5분마다 도는 작업은 `OnCalendar=*:0/5` 또는 `OnUnitActiveSec=5min`로 옮길 수 있습니다. 둘은 의미가 다릅니다. 앞의 것은 정시 5분 간격 격자(00, 05, 10분)에 맞추고, 뒤의 것은 **이전 실행이 끝난 뒤부터 5분**을 세므로 작업이 오래 걸리면 간격이 늘어납니다. 작업 시간이 일정하지 않을 때는 뒤의 방식이 자연스럽게 겹침을 피합니다.

## 업무 예시: 야간 정산 작업을 timer로 옮긴다면

아래는 설계 가정이며, 제가 실제 서비스에서 운영한 사례가 아닙니다. 가상의 사내 시스템에서 "평일 새벽 2시 30분에 전날 주문을 집계해 CSV를 만들고 공유 저장소에 올리는" 작업이 crontab에 한 줄로 있다고 합시다. 담당자가 퇴사하면서 이 작업이 어떤 계정으로 돌고, 어디에 로그를 남기며, 실패하면 누가 아는지가 문서에 없는 상태입니다. 이런 작업이 timer 이전의 가장 전형적인 위험입니다.

옮기기 전에 먼저 현재 상태를 조사합니다. `crontab -l -u 계정`과 `/etc/cron.d/`, `/etc/cron.daily/`를 열어 실행 계정과 환경을 적고, 스크립트가 쓰는 외부 자원(데이터베이스 접속 정보, 마운트 경로, 네트워크 저장소)을 목록으로 만듭니다. 그다음 서비스 unit을 작성하면서, 이 목록을 선언으로 바꿉니다. 네트워크 저장소가 필요하다면 `After=network-online.target`과 `Wants=network-online.target`을, 특정 마운트가 필요하면 `RequiresMountsFor=/data`를 써서 "준비가 안 된 상태에서 시작해 조용히 실패하는" 경우를 줄입니다. 이 옵션들은 `systemd.unit(5)`와 `systemd.mount(5)`에 정의되어 있습니다.

```ini
[Unit]
Description=Nightly order settlement export
After=network-online.target
Wants=network-online.target
RequiresMountsFor=/data
OnFailure=notify-ops@%n.service

[Service]
Type=oneshot
User=reportbot
Group=reportbot
WorkingDirectory=/opt/settlement
ExecStart=/opt/settlement/export.sh
TimeoutStartSec=30min
Nice=10
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ReadWritePaths=/data/exports
```

`OnFailure=`는 이 서비스가 실패하면 지정한 unit을 시작합니다. 위의 `notify-ops@%n.service`는 알림용 템플릿 unit이 이미 있다고 가정한 이름이며 `%n`은 실패한 unit 이름으로 치환되는 지정자입니다. `TimeoutStartSec=`는 작업이 비정상적으로 오래 걸릴 때 systemd가 강제로 끝내는 한도이고, `Nice=`는 CPU 우선순위를 낮춥니다. `NoNewPrivileges`, `PrivateTmp`, `ProtectSystem`, `ReadWritePaths`는 작업이 접근할 수 있는 범위를 좁히는 보안 옵션입니다. cron에서는 이런 제한을 스크립트나 별도 도구로 따로 구현해야 했습니다. 다만 `ProtectSystem=strict`는 파일 시스템 대부분을 읽기 전용으로 만들기 때문에, 작업이 쓰는 경로를 `ReadWritePaths=`에 빠뜨리면 실패합니다. 처음에는 제한을 하나씩 추가하며 수동 실행으로 확인하세요.

운영자는 이 서비스를 바꾼 뒤 수동 실행 한 번, 타이머 활성화 한 번, 다음 날 저널 확인 한 번의 세 번 점검을 합니다. 그리고 이전 crontab 줄을 지우지 않고 `#`로 주석 처리해 두었다가 일주일쯤 정상 동작을 확인한 뒤 삭제합니다. 이 간단한 규칙만으로도 "옮기다가 작업이 사라지는" 사고 대부분을 피할 수 있습니다.

## cron과 systemd timer 고르는 기준

| 기준 | cron | systemd timer |
|---|---|---|
| 설정 방식 | crontab 한 줄 | timer + service 두 unit |
| 로그 | 직접 리다이렉트 또는 메일 | 저널에 자동 수집 |
| 상태 확인 | 별도 확인 수단이 약함 | `systemctl status`, `list-timers` |
| 놓친 실행 | 보충 없음(anacron 등 별도) | `Persistent=true`로 한 번 보충 |
| 실행 환경 제한 | 직접 스크립트에서 | `User=`, 자원·보안 옵션을 unit에 선언 |
| 분산 실행 | 직접 sleep 등으로 | `RandomizedDelaySec=` |
| 이식성 | 거의 모든 유닉스 계열 | systemd를 쓰는 리눅스 |
| 학습·작성 비용 | 낮음 | 상대적으로 높음 |

기준을 한 문장으로 줄이면 이렇습니다. 한 줄로 충분하고 어디서나 돌아야 하면 cron, 상태 추적과 환경 통제와 놓친 실행 보충이 필요하면 systemd timer입니다. 컨테이너 안에서는 systemd가 PID 1이 아닌 경우가 많아 timer 대신 오케스트레이터의 스케줄러(예: 쿠버네티스 CronJob)를 쓰는 편이 자연스럽습니다. 이 블로그의 쿠버네티스 CronJob 글이 그 경우를 다룹니다.

## 작업 자체를 다시 돌려도 안전하게 만들기

스케줄러가 아무리 좋아도 작업이 "두 번 실행되면 결과가 망가지는" 구조라면 운영은 불안합니다. `Persistent=true`로 보충 실행이 일어나거나, 사람이 수동으로 `systemctl start`를 하거나, 겹쳐서 한 번 더 실행되는 일은 언제든 생길 수 있습니다. 그래서 작업을 **다시 실행해도 같은 결과가 나오도록** 설계하는 것이 좋습니다. 이런 성질을 **멱등성(idempotency)** 이라고 부릅니다. 앞서 이 블로그의 Ansible 글에서 다룬 개념과 같은 말입니다.

구체적으로는 세 가지를 지키면 됩니다. 첫째, 결과 파일 이름에 처리 대상 날짜를 넣고(`export-2026-12-20.csv`), 이미 있으면 덮어쓰거나 건너뜁니다. 둘째, "오늘 날짜"가 아니라 "마지막으로 성공한 날짜 다음 날부터 어제까지"를 처리 범위로 계산해, 서버가 며칠 꺼져 있었어도 한 번의 보충 실행으로 빠진 날을 모두 채웁니다. 셋째, 종료 코드를 정직하게 돌려줍니다. 일부만 처리하고 오류를 삼킨 채 0으로 끝나면 앞서 기반 기술에서 본 "실패했는데 아무도 모르는" 상태가 됩니다. 스크립트 첫 줄에 `set -euo pipefail`을 두고, 실패 지점에서 비 0 종료 코드가 나오게 하세요.

```bash
#!/usr/bin/env bash
set -euo pipefail
STATE=/var/lib/settlement/last_done      # 마지막으로 성공한 날짜(YYYY-MM-DD)
last=$(cat "$STATE" 2>/dev/null || echo "2026-12-01")
today=$(date +%F)
d=$(date -d "$last + 1 day" +%F)
while [[ "$d" < "$today" ]]; do
  ./export_one_day.sh "$d"               # 하루치 처리(이미 있으면 덮어씀)
  echo "$d" > "$STATE"                   # 성공한 날짜만 기록
  d=$(date -d "$d + 1 day" +%F)
done
```

위 스크립트는 이 글을 위해 예시로 쓴 것이며 `export_one_day.sh`는 가상의 스크립트입니다. 핵심은 상태 파일에 성공한 날짜만 기록한다는 점이고, 중간에 실패하면 다음 실행이 실패한 날부터 이어서 처리합니다. 이 방식은 cron에서도 쓸 수 있지만, timer의 `Persistent=true`와 함께 쓰면 "꺼져 있던 날"과 "실패한 날"을 같은 방식으로 따라잡는다는 점에서 특히 자연스럽습니다.

## 흔한 오해

### 오해 1. "service만 enable하면 정기적으로 돈다"

service는 "무엇을 할지"일 뿐 시각을 모릅니다. 일정은 timer가 가지고 있으므로 **timer를 enable·start** 해야 합니다. service에 `[Install]`을 넣어 enable하면 부팅 때 한 번 실행될 뿐 반복되지 않습니다.

### 오해 2. "Persistent=true면 서버가 꺼져 있던 매일의 실행이 모두 따라잡힌다"

보충은 **한 번**입니다. 사흘 꺼져 있었다고 사흘치를 실행하지 않습니다. 날짜별 처리가 필요한 작업이라면 스크립트가 "마지막 처리 날짜부터 오늘까지"를 스스로 계산하도록 설계해야 합니다.

### 오해 3. "systemd timer를 쓰면 실패 알림이 자동으로 온다"

저널에 기록이 남고 `failed` 상태가 되는 것까지가 기본입니다. 알림은 서비스 unit에 `OnFailure=`로 알림용 unit을 연결하거나, 모니터링 시스템이 `systemctl --failed`를 수집하도록 직접 구성해야 합니다.

### 오해 4. "시각이 02:30이면 정확히 02:30:00에 시작한다"

`AccuracySec` 기본 1분과 `RandomizedDelaySec` 때문에 몇 초에서 몇 분 늦게 시작할 수 있습니다. 정각 실행을 약속해야 하는 작업이라면 설계부터 다시 봐야 합니다.

## 한계와 적용 기준 Q&A

### Q. 이 글의 명령을 실제 서버에서 바로 써도 되나요?

`systemd-analyze calendar`와 `verify`는 읽기 전용에 가까워 안전하지만, `enable --now`는 실제로 작업을 실행하게 합니다. 처음에는 `ExecStart`를 무해한 명령(`/bin/true`나 로그 한 줄 남기기)으로 두고 일정과 저널 흐름을 확인한 뒤 실제 작업으로 바꾸는 것이 좋습니다.

### Q. 사용자(비 root) 권한으로도 timer를 쓸 수 있나요?

가능합니다. `systemctl --user`로 사용자 단위 unit을 관리하며 파일은 `~/.config/systemd/user/`에 둡니다. 다만 사용자가 로그인해 있지 않으면 사용자 systemd가 멈출 수 있어서, 로그아웃 상태에서도 돌려야 한다면 `loginctl enable-linger 사용자`를 설정해야 합니다. 서버 운영 작업은 보통 시스템 unit과 전용 서비스 계정(`User=`)이 더 명확합니다.

### Q. 서머타임이 있는 지역에서는 어떻게 되나요?

서머타임 전환일에는 특정 시각이 없거나 두 번 존재할 수 있어서, 해당 시각에 걸린 일정이 건너뛰거나 중복되는지 `systemd-analyze calendar`로 전환일 근처를 계산해 확인해야 합니다. 시간대를 UTC로 고정해 일정을 적는 방법이 단순한 해결책입니다. 이 글은 서머타임이 없는 한국 시간대 기준으로 설명했고, 서머타임 지역의 실제 동작은 직접 검증하지 않았습니다.

### Q. 일정이 초 단위로 아주 잦으면 timer가 좋은가요?

초 단위의 빈번한 실행은 정기 작업이 아니라 **상주 서비스**(루프를 도는 데몬)나 이벤트 기반 처리가 더 알맞습니다. 프로세스를 매번 새로 띄우는 비용이 크기 때문입니다.

### Q. 여러 서버의 작업을 한곳에서 관리하려면요?

timer는 서버 한 대 안의 일정입니다. 여러 대에 같은 unit 파일을 배포하려면 앞서 이 블로그에서 다룬 Ansible 같은 구성 관리 도구와 함께 쓰는 것이 자연스럽고, 중앙에서 실행 이력을 보려면 별도의 스케줄러나 모니터링이 필요합니다.

### Q. 이 글에서 알게 된 내용을 어떻게 쓰면 되나요?

기존 서버의 `crontab -l`과 `/etc/cron.d/`를 열어 "이 작업이 실패하면 누가 알 수 있는가"를 물어보세요. 답이 "아무도 모른다"라면, 그 작업 하나를 골라 서비스·타이머로 옮기고 `OnFailure=`나 모니터링 알림을 붙여 보는 것이 가장 현실적인 첫 단계입니다.

<h3 class="references-heading">참고 자료</h3>

- [systemd.timer(5) — freedesktop.org systemd 문서](https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html) — OnCalendar, Persistent, RandomizedDelaySec, AccuracySec 정의
- [systemd.time(7) — 시간·달력 표현 문법](https://www.freedesktop.org/software/systemd/man/latest/systemd.time.html) — 달력 이벤트 문법과 시간대 표기
- [systemd.service(5) — 서비스 unit 설정](https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html) — Type=oneshot, ExecStart 규칙
- [systemd-analyze(1) — calendar·verify 명령](https://www.freedesktop.org/software/systemd/man/latest/systemd-analyze.html) — 일정 계산과 unit 정적 검사
- [crontab(5) — Linux man-pages](https://man7.org/linux/man-pages/man5/crontab.5.html) — crontab 형식과 일·요일 조건 규칙
- [systemctl(1) — list-timers 등 제어 명령](https://www.freedesktop.org/software/systemd/man/latest/systemctl.html) — 타이머 목록 조회와 unit 제어
- [journalctl(1) — 저널 조회](https://www.freedesktop.org/software/systemd/man/latest/journalctl.html) — unit별·기간별 로그 조회
