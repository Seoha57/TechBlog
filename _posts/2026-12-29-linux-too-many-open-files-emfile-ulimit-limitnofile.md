---
layout: post
title: "Too many open files 해결: ulimit을 올려도 그대로인 이유와 systemd LimitNOFILE·fd 누수 구분법"
categories: [Infrastructure]
tags: [infrastructure, linux, too-many-open-files, emfile, enfile, ulimit, limitnofile, file-descriptor, systemd, inotify, select, troubleshooting]
description: "Too many open files 오류가 났을 때 ulimit -n과 limits.conf를 고쳐도 서비스에 반영되지 않는 이유, 소프트·하드 한도와 fs.nr_open·fs.file-max의 관계, systemd LimitNOFILE 적용법을 정리합니다. 한도 부족과 파일 디스크립터 누수를 구분하는 방법, 한도에 닿은 서버가 CPU를 태우는 현상, inotify 한도, select()의 1024 함정까지 Ubuntu 24.04에서 직접 실행한 결과로 비교합니다."
---

## 먼저 답하기

### Q. `Too many open files`가 나서 `ulimit -n`을 올렸는데 왜 서비스는 그대로인가요?

`ulimit`은 **그 명령을 친 셸과 거기서 시작한 프로그램에만** 적용되기 때문입니다. systemd가 띄운 서비스는 내 셸의 자식이 아니므로 영향을 받지 않습니다. `/etc/security/limits.conf`도 로그인 세션용이라 마찬가지입니다. 서비스라면 유닛에 `LimitNOFILE=`을 적고 `daemon-reload`한 뒤 **재시작**해야 합니다.

### Q. 지금 적용된 진짜 한도는 어디서 보나요?

내 셸에서 `ulimit -n`을 치지 말고 `/proc/<PID>/limits`의 `Max open files` 줄을 보세요. 문제의 프로세스에 커널이 적용 중인 값입니다. 이 글의 실습에서는 `systemctl show`가 65,536이라고 답하는데 실제 한도는 20,000인 경우도 나왔습니다.

### Q. 한도를 크게 올리면 해결되나요?

열린 파일 수가 부하를 따라 오르내리면 한도 부족이므로 올리면 됩니다. 부하가 줄어도 내려오지 않고 계속 늘면 닫지 않은 파일이 쌓이는 누수(leak)입니다. 이때 한도를 올리면 장애가 늦게 올 뿐입니다. **올리기 전에 몇 분 간격으로 개수를 두 번 이상 재는 것**이 먼저입니다.

### Q. 실행 결과는 직접 돌려 본 것인가요?

네. Ubuntu 24.04 샌드박스(커널 6.18, systemd 255, Python 3.13, nginx 1.24.0)에서 실행했습니다. systemd 실습은 격리한 공간에 systemd를 따로 부팅해서 했습니다. 이 환경은 하드 한도가 20,000으로 묶여 있어 일반 서버와 숫자가 다릅니다. Docker 명령은 실행하지 못했으며 해당 위치에 표시했습니다.

## 먼저 알아둘 기반 기술

이 오류는 "번호표", "누가 물려줬는가", "누가 바꿀 수 있는가"를 알면 대부분 풀립니다. 가장 아래 개념부터 쌓아 보겠습니다.

### 파일 디스크립터: 프로세스마다 있는 번호표

파일 디스크립터(file descriptor, 이하 fd)는 프로세스가 연 대상을 가리키는 0 이상의 정수입니다. 프로그램이 파일을 열면 커널은 번호를 하나 주고, 이후 읽기와 쓰기는 그 번호로 합니다. 도서관 사물함 번호표와 비슷합니다. 0번은 표준 입력, 1번은 표준 출력, 2번은 표준 오류로 쓰는 것이 관례입니다.

이름은 "파일"이지만 번호표를 쓰는 것은 파일만이 아닙니다. 네트워크 소켓, 파이프, 타이머, 파일 변경 감시도 모두 fd를 하나씩 차지합니다. 그래서 파일을 거의 열지 않는 웹 서버도 접속자가 많으면 이 오류를 냅니다. 또 커널은 **비어 있는 가장 작은 번호**를 줍니다. 이 성질은 「한도를 1024로 묶어 둔 이유: select()의 함정」 절에서 핵심이 되고, 무엇이 번호표를 차지했는지 세는 방법은 「한도 부족인가 누수인가」 절에서 쓰입니다.

### 시스템 콜과 errno: 오류 문장의 출처

시스템 콜(system call)은 프로그램이 커널에 일을 부탁하는 창구입니다. 파일 열기 `open()`, 접속 받기 `accept()`가 여기에 속합니다. 실패하면 커널은 이유를 나타내는 오류 번호(errno)를 남기고, 프로그램은 이를 문장으로 바꿔 보여 줍니다. `Too many open files`는 errno 24번 `EMFILE`의 설명문입니다.

병원의 진단 코드처럼 코드 하나에 원인이 여럿일 수 있습니다. 로그에는 보통 문장만 남기 때문에, **어떤 시스템 콜이 실패했는지**를 함께 봐야 원인이 갈립니다. 이 개념은 「같은 문장, 다른 한도 세 가지」 절에서 비슷한 오류를 구분하는 기준으로 쓰입니다.

### 소프트 한도와 하드 한도

자원 한도(resource limit, rlimit)는 프로세스 하나가 쓸 수 있는 자원의 상한입니다. 열린 파일의 한도 이름은 `RLIMIT_NOFILE`이고, 값이 두 개입니다. **소프트(soft) 한도**는 커널이 실제로 검사하는 값입니다. **하드(hard) 한도**는 소프트를 올릴 수 있는 끝입니다. 일반 프로세스는 소프트를 하드까지 마음대로 올리고 내릴 수 있습니다. 하드는 내릴 수만 있고, 한번 내리면 되돌리지 못합니다.

카드의 "내가 정한 이용 한도"와 "카드사가 승인한 최대 한도"의 관계와 같습니다. 앞의 것은 앱에서 바로 바꾸지만 뒤의 것은 카드사만 올립니다. 리눅스에서 카드사 역할은 `CAP_SYS_RESOURCE`라는 권한을 가진 프로세스가 맡고, 보통은 root입니다. 이 구분은 「네 겹의 한도를 직접 확인하기」 절의 실습과 「systemd 서비스에 한도를 적용하는 법」 절의 `8192:16384` 표기로 이어집니다.

### 프로세스는 한도를 부모에게서 물려받는다

리눅스에서 새 프로세스는 기존 프로세스가 `fork()`로 자신을 복제해 만들고, `execve()`로 다른 프로그램을 불러와 바뀝니다. 자원 한도는 복제할 때 그대로 복사되고 프로그램이 바뀌어도 유지됩니다. 그러니 어떤 프로세스의 한도를 알려면 "누가 띄웠는가"를 따라가면 됩니다.

터미널에서 띄운 프로그램의 조상은 로그인 과정과 셸입니다. 서비스의 부모는 시스템을 부팅하고 서비스를 관리하는 systemd입니다. 가계도가 다르니 유산도 다릅니다. 이 개념은 「ulimit과 limits.conf가 서비스에 안 먹는 이유」 절의 답 그 자체이고, 이미 떠 있는 프로세스가 설정 변경을 모르는 이유이기도 합니다.

### 접속 대기열과 이벤트 루프

TCP 접속은 커널이 먼저 완성해 대기열(backlog)에 넣어 두고, 서버 프로그램이 `accept()`로 하나씩 꺼냅니다. 꺼낼 때 새 소켓의 fd가 생깁니다. 식당 대기석의 손님을 직원이 테이블로 안내하는 것과 같습니다. 테이블이 없어도 손님은 이미 가게 안에 들어와 있습니다.

접속이 많은 서버는 이벤트 루프(event loop)를 씁니다. 커널에 "처리할 일이 있는 fd가 있으면 깨워 달라"고 맡기고 자는 방식입니다. 리눅스의 대표 기능은 `epoll`이며, 기본 방식에서는 일이 **남아 있는 한 계속** 깨웁니다. 이 두 성질이 만나면 fd가 바닥난 서버가 이상하게 행동합니다. 「한도에 닿은 서버는 왜 CPU까지 태우는가」 절에서 재현합니다.

### 기반 개념 연결 지도

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
|---|---|---|
| 파일 디스크립터 | 네 겹의 한도를 직접 확인하기 | 한도 20에서 17개만 열리는 이유 |
| 소프트 한도와 하드 한도 | 네 겹의 한도를 직접 확인하기 | 일반 사용자가 바꿀 수 있는 범위 |
| 시스템 콜과 errno | 같은 문장, 다른 한도 세 가지 | 실패한 호출로 원인 구분 |
| 한도 상속 | ulimit과 limits.conf가 서비스에 안 먹는 이유 | 셸과 서비스의 부모가 다름 |
| 소프트 한도와 하드 한도 | systemd 서비스에 한도를 적용하는 법 | 두 값을 나눠 적는 이유 |
| 파일 디스크립터 | 한도 부족인가 누수인가 | 무엇이 번호를 차지했는지 집계 |
| 접속 대기열과 이벤트 루프 | 한도에 닿은 서버는 왜 CPU까지 태우는가 | 끝없이 깨어나는 원인 |
| 파일 디스크립터 | 한도를 1024로 묶어 둔 이유: select()의 함정 | 번호가 1024를 넘으면 생기는 일 |
| 한도 상속 | 업무 예시: 배포 뒤 오류가 다시 난 API 서버 | 설정과 실제 값이 다른 이유 추적 |
| 시스템 콜과 errno | 한계와 적용 기준 Q&A | 확인 순서의 첫 갈림길 |

## 네 겹의 한도를 직접 확인하기

파일 하나를 여는 데 관여하는 한도는 네 겹입니다. 프로세스의 소프트와 하드, 하드의 천장인 `fs.nr_open`, 시스템 전체 합계인 `fs.file-max`입니다.

<figure class="article-figure"><img src="{{ '/assets/images/linux-open-files-limit-layers.svg' | relative_url }}" alt="fs.file-max 안에 fs.nr_open, 하드 한도, 소프트 한도가 차례로 들어 있고 소프트 한도에 닿으면 EMFILE, 시스템 전체 한도에 닿으면 ENFILE이 나며 inotify 인스턴스 한도도 EMFILE을 내는 구조"><figcaption>열린 파일 한도의 네 겹. 대부분의 장애는 가장 안쪽 소프트 한도에서 납니다. 이미지 출처: 직접 제작</figcaption></figure>

가장 안쪽부터 재현해 보겠습니다. 소프트 한도를 20으로 줄이고 파일을 계속 여는 프로그램입니다.

```python
# open_many.py
import errno, os, resource
soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
print(f"soft={soft} hard={hard}, 시작할 때 열린 fd={sorted(map(int, os.listdir('/proc/self/fd')))[:-1]}")
files = []
try:
    while True:
        files.append(open("/etc/hostname"))
except OSError as e:
    print(f"{len(files)}개 연 뒤 실패, 마지막 fd={files[-1].fileno()}")
    print(errno.errorcode[e.errno], "-", e.strerror)
```

```bash
bash -c 'ulimit -Sn 20; python3 open_many.py'
```

```text
soft=20 hard=20000, 시작할 때 열린 fd=[0, 1, 2]
17개 연 뒤 실패, 마지막 fd=19
EMFILE - Too many open files
```

20개가 아니라 17개입니다. 앞서 기반 기술에서 본 대로 0, 1, 2번이 이미 쓰이고 있기 때문입니다. 매뉴얼의 정의도 "열 수 있는 개수"가 아니라 "열 수 있는 가장 큰 번호보다 1 큰 값"입니다. 같은 파일을 여러 번 열어도 열 때마다 번호가 하나씩 든다는 점도 확인됩니다.

다음은 소프트와 하드의 차이입니다. 일반 사용자로 실행했습니다.

```bash
ulimit -Sn 20000        # 소프트를 하드까지 올림: 성공
ulimit -Hn 30000        # 하드를 올림: 실패
```

```text
bash: line 1: ulimit: open files: cannot modify limit: Operation not permitted
```

주의할 점이 하나 있습니다. `ulimit -n 500`처럼 `S`나 `H` 없이 쓰면 bash는 **두 값을 모두** 바꿉니다. 잠깐 줄여 보려던 것이 그 셸에서는 되돌릴 수 없는 변경이 됩니다. 실험할 때는 `-Sn`을 쓰고 `bash -c '...'` 안에서 하는 편이 안전합니다.

바깥쪽 두 겹은 `sysctl`(커널 설정을 읽고 바꾸는 명령)로 봅니다.

```bash
sysctl fs.nr_open fs.file-max
cat /proc/sys/fs/file-nr      # 할당된 수, 안 쓰는 할당분(항상 0), 최댓값
```

```text
fs.nr_open = 1048576
fs.file-max = 9223372036854775807
449	0	9223372036854775807
```

`fs.file-max`가 사실상 무제한입니다. systemd는 240 버전부터 부팅할 때 `fs.nr_open`과 `fs.file-max`를 가능한 최댓값으로 올립니다. 열린 파일이 쓰는 메모리는 이미 메모리 제어 기능이 따로 세므로 별도 한도가 필요 없다는 판단입니다. 오래된 블로그의 첫 번째 조언인 "`fs.file-max`를 늘려라"는 요즘 배포판에서는 대부분 효과가 없습니다. 이 값이 이미 큰지부터 확인하세요. `fs.nr_open`이 위 출력의 1,048,576보다 훨씬 크게 보이는 서버도 같은 이유입니다. 1,048,576은 커널 자체의 기본값입니다.

## 같은 문장, 다른 한도 세 가지

앞서 기반 기술에서 본 errno로 비슷한 오류를 나눠 보겠습니다. 첫 번째는 방금 본 프로세스 한도입니다. 두 번째는 **시스템 전체 한도**입니다. 샌드박스에서 `fs.file-max`를 잠깐 751로 낮추고 일반 사용자로 같은 프로그램을 돌렸습니다. 다른 프로그램까지 멈출 수 있으므로 운영 서버에서는 따라 하면 안 됩니다.

```text
soft=1024 hard=20000, 시작할 때 열린 fd=[0, 1, 2]
307개 연 뒤 실패, 마지막 fd=309
ENFILE - Too many open files in system
```

소프트 한도 1,024에 한참 못 미친 307개에서 실패했고, 문장 끝에 `in system`이 붙었습니다. 커널 로그에도 흔적이 남습니다.

```text
[  345.707193] VFS: file-max limit 751 reached
```

오류 문장에 `in system`이 보이면 한 프로세스가 아니라 서버 전체를 봐야 합니다. 커널은 관리자 권한(`CAP_SYS_ADMIN`)이 있는 프로세스에는 이 한도를 적용하지 않습니다. 그래서 root 셸에서는 멀쩡한데 서비스 계정만 실패할 수 있습니다.

세 번째가 가장 헷갈립니다. **inotify**(아이노티파이)는 파일이 바뀌면 알려 주는 커널 기능으로, 개발 서버의 자동 새로고침, 로그 수집기, 편집기가 많이 씁니다. 인스턴스를 만드는 `inotify_init1()`에는 사용자별 한도가 따로 있는데, 여기에 닿아도 똑같이 `EMFILE`을 냅니다. 인스턴스를 계속 만들어 봤습니다.

```python
# ino.py
import ctypes, os
libc = ctypes.CDLL(None, use_errno=True)
fds = []
while (fd := libc.inotify_init1(0)) >= 0:
    fds.append(fd)
e = ctypes.get_errno()
print(f"inotify 인스턴스 {len(fds)}개 뒤 실패: errno={e} {os.strerror(e)}")
open("/etc/hostname"); print("일반 파일 열기는 성공, ulimit -n 여유 있음")
```

```bash
python3 ino.py
strace -f -e trace=inotify_init1 python3 ino.py     # 실패한 시스템 콜 확인
```

```text
inotify 인스턴스 128개 뒤 실패: errno=24 Too many open files
일반 파일 열기는 성공, ulimit -n 여유 있음

inotify_init1(0)                        = -1 EMFILE (Too many open files)
```

실패 직후에도 일반 파일은 잘 열렸습니다. 이 상황에서 `ulimit`을 아무리 올려도 소용이 없습니다. `fs.inotify.max_user_instances`의 이 환경 값인 128이 원인입니다. 컨테이너 여러 개가 같은 사용자 ID로 돌면 한 서버에서 빨리 닿을 수 있습니다.

| 구분 | 프로세스 한도 | 시스템 전체 한도 | inotify 인스턴스 한도 |
|---|---|---|---|
| 오류 이름 | `EMFILE` | `ENFILE` | `EMFILE` |
| 문장 | Too many open files | Too many open files **in system** | Too many open files |
| 실패하는 호출 | `open`, `socket`, `accept` 등 | 왼쪽과 같음 | `inotify_init`, `inotify_init1` |
| 세는 단위 | 프로세스 | 서버 전체 | 사용자 ID |
| 확인할 곳 | `/proc/<PID>/limits` | `/proc/sys/fs/file-nr`, 커널 로그 | `sysctl fs.inotify` |
| 고치는 곳 | `LimitNOFILE=`, 애플리케이션 | 파일을 많이 연 프로세스, `fs.file-max` | `fs.inotify.max_user_instances` |

inotify에는 감시 대상 수를 제한하는 `max_user_watches`도 있습니다. 여기에 닿으면 파일을 연 개수와도, 디스크 용량과도 무관한데 `No space left on device`(`ENOSPC`)가 나옵니다. 오류 문장만 믿지 말아야 하는 또 하나의 예입니다.

## ulimit과 limits.conf가 서비스에 안 먹는 이유

이제 가장 흔한 질문을 재현해 보겠습니다. `limits.conf` 계열 설정에 큰 값을 넣고, 로그인 세션과 서비스에서 각각 확인했습니다. `fdapp`은 `sleep infinity`만 실행하는 실습용 서비스입니다.

```bash
cat /etc/security/limits.d/90-nofile.conf
su - labuser -c 'ulimit -Sn; ulimit -Hn'
grep "open files" /proc/$(systemctl show -p MainPID --value fdapp)/limits
```

```text
*    soft nofile 15000
*    hard nofile 18000
root soft nofile 15000
root hard nofile 18000

15000
18000

Max open files            1024                 20000                files
```

로그인한 사용자는 15,000인데 서비스는 1,024입니다. 원인은 앞서 기반 기술에서 본 상속입니다. 이 설정 파일을 읽는 주체는 `pam_limits`라는 모듈입니다. PAM(Pluggable Authentication Modules)은 로그인과 세션 시작을 처리하는 부품 모음이고, `pam_limits`는 **세션이 열릴 때** 한도를 적용합니다. systemd가 직접 띄우는 일반 서비스는 이 과정을 거치지 않습니다. Ubuntu의 `limits.conf` 첫머리에도 시스템 서비스의 한도에는 영향을 주지 않는다고 적혀 있습니다.

그래서 이런 함정이 생깁니다. 터미널에서 직접 실행하면 잘 되고, 서비스로 등록하면 오류가 납니다. 개발자는 `ulimit -n`을 쳐서 15,000을 확인하고 "한도는 충분하다"고 결론 내립니다. 하지만 그 숫자는 개발자 셸의 것입니다.

| 바꾸는 방법 | 적용 대상 | 적용 시점 | 재부팅 뒤 |
|---|---|---|---|
| `ulimit -Sn` | 현재 셸과 그 자식 | 즉시 | 사라짐 |
| `limits.conf`, `limits.d` | PAM을 거치는 로그인 세션 | 다시 로그인할 때 | 유지 |
| 유닛의 `LimitNOFILE=` | 해당 서비스 | 서비스 재시작 | 유지 |
| `prlimit --pid` | 실행 중인 프로세스 하나 | 즉시 | 사라짐 |
| 프로그램 안의 `setrlimit()` | 자기 자신과 이후의 자식 | 코드 실행 시 | 코드가 있는 한 유지 |

`limits.conf`를 쓸 때는 `*`가 root에게 적용되지 않는다는 점도 기억하세요. root에는 위 예제처럼 `root`라고 따로 적어야 합니다. 또 이미 열려 있는 SSH 접속은 옛 값을 그대로 가지고 있으므로, 새로 접속해서 확인해야 합니다.

## systemd 서비스에 한도를 적용하는 법

systemd가 서비스에 물려주는 기본값은 소프트 1,024, 하드 524,288입니다. 바꾸려면 원본 유닛 파일을 고치지 말고 `systemctl edit 서비스명`으로 추가 설정 파일(drop-in)을 만듭니다. 패키지를 업데이트해도 내 설정이 남기 때문입니다.

```ini
# /etc/systemd/system/fdapp.service.d/limits.conf
[Service]
LimitNOFILE=8192:16384
```

앞서 기반 기술에서 본 두 한도를 `소프트:하드` 형식으로 나눠 적습니다. 숫자를 하나만 쓰면 둘 다 그 값이 됩니다. 저장한 뒤 각 단계에서 실제 값을 확인했습니다.

```bash
systemctl daemon-reload
systemctl show fdapp -p LimitNOFILE -p LimitNOFILESoft
grep "open files" /proc/$(systemctl show -p MainPID --value fdapp)/limits
systemctl restart fdapp
grep "open files" /proc/$(systemctl show -p MainPID --value fdapp)/limits
```

```text
LimitNOFILE=16384
LimitNOFILESoft=8192
Max open files            1024                 20000                files     ← 재시작 전
Max open files            8192                 16384                files     ← 재시작 후
```

`daemon-reload`만 하면 `systemctl show`는 새 값을 보여 주지만 프로세스는 옛 값 그대로입니다. `systemctl show`는 **설정**을, `/proc`은 **현실**을 보여 줍니다.

둘이 재시작 뒤에도 어긋나는 경우가 있습니다. 이 샌드박스는 상위 환경이 하드 한도를 20,000으로 묶어 두었습니다. 여기서 `LimitNOFILE=65536`을 넣고 재시작했습니다.

```text
LimitNOFILE=65536
LimitNOFILESoft=65536
Max open files            20000                20000                files
```

재시작은 성공했고 `systemctl status`에도 경고가 보이지 않았습니다. 그런데 실제 값은 20,000입니다. systemd 자신에게 하드 한도를 올릴 권한이 없어서 가능한 만큼만 적용한 결과입니다. 일반 서버의 systemd는 이 권한이 있지만, 컨테이너나 제한된 가상 환경에서는 같은 일이 생길 수 있습니다. 설정 배포 뒤의 검증 항목을 `systemctl show`가 아니라 `/proc/<PID>/limits`로 잡아야 하는 이유입니다.

서비스가 많으면 하나씩 보기 어려우므로 두 값을 비교하는 스크립트를 만들었습니다.

```bash
#!/bin/bash
# nofile-check.sh: 유닛 설정과 실행 중인 프로세스의 실제 소프트 한도를 비교
for unit in "$@"; do
  want=$(systemctl show -p LimitNOFILESoft --value "$unit")
  pid=$(systemctl show -p MainPID --value "$unit")
  if [[ $pid == 0 ]]; then echo "SKIP $unit: 실행 중이 아님"; continue; fi
  real=$(awk '/^Max open files/ {print $4}' "/proc/$pid/limits")
  used=$(ls "/proc/$pid/fd" | wc -l)
  [[ $want == "$real" ]] && mark=OK || mark=DIFF
  echo "$mark $unit: 설정=$want 실제=$real 사용=$used"
done
```

일부러 상태를 다르게 만든 서비스 네 개로 실행했습니다. `app-b`는 설정을 바꾸고 재시작하지 않은 경우, `app-c`는 상위 환경의 하드 한도에 막힌 경우입니다.

```text
OK app-a: 설정=8192 실제=8192 사용=3
DIFF app-b: 설정=4096 실제=1024 사용=3
DIFF app-c: 설정=65536 실제=20000 사용=3
SKIP app-d: 실행 중이 아님
```

`DIFF`가 나오면 먼저 재시작 여부를 확인하고, 재시작했는데도 다르면 상위 환경의 하드 한도를 봅니다. 프로그램이 스스로 소프트를 바꾸는 경우에도 `DIFF`가 나오므로, 그런 서비스는 예외로 두어야 합니다. 이 스크립트는 메인 프로세스만 보기 때문에 작업 프로세스가 따로 있는 서비스는 자식의 값도 확인해야 합니다.

당장 재시작할 수 없다면 `prlimit`으로 실행 중인 프로세스의 한도를 바꿀 수 있습니다. 자기 계정의 프로세스가 아니라면 root로 실행해야 합니다.

```bash
prlimit --pid "$PID" --nofile=4096:20000   # 소프트:하드
prlimit --pid "$PID" --nofile
```

```text
RESOURCE DESCRIPTION              SOFT  HARD UNITS
NOFILE   max number of open files 4096 20000 files
```

다만 재시작하면 사라지는 응급 조치입니다. 시작할 때 한도를 읽어 내부 표의 크기를 정해 둔 프로그램은 나중에 올린 값을 활용하지 못할 수도 있습니다. 유닛 설정을 반드시 함께 고쳐 두세요.

### 프로그램 자체 설정도 확인하기

nginx처럼 자기 설정으로 한도를 바꾸는 프로그램이 있습니다. 소프트 한도 1,024인 셸에서 `worker_connections 4096`으로 띄우면 다음 경고가 납니다.

```text
[warn] 22373#22373: 4096 worker_connections exceed open file resource limit: 1024
```

놓치기 쉬운 경고입니다. `error_log stderr warn;`처럼 로그 수준을 `warn`으로 적었을 때는 `nginx -t`에서도 보였지만, 수준을 생략하니 설정 검사와 실행 모두에서 나오지 않았습니다. 생략하면 `error` 수준이 적용되어 그보다 가벼운 경고는 버려지기 때문입니다. "설정 검사를 통과했으니 한도도 맞다"고 생각하면 안 됩니다.

`worker_rlimit_nofile 10000;`을 추가하고 두 프로세스를 비교했습니다.

```text
nginx: master process ... | Max open files            1024                 20000                files
nginx: worker process     | Max open files            10000                10000                files
```

작업 프로세스만 바뀌었습니다. 마스터의 PID로 확인하면 "설정이 안 먹었다"고 오해하기 쉽습니다. 또 nginx가 요청을 뒤쪽 서버로 넘기는 프록시라면 접속 하나에 클라이언트 쪽과 뒤쪽 서버 쪽으로 fd가 두 개 들 수 있습니다. 공식 문서도 `worker_connections`에 뒤쪽 서버와의 연결까지 포함된다고 설명합니다.

컨테이너는 따로 지정합니다. 다음은 공식 문서 기반 예시이며, 직접 실행하지 않았습니다.

```bash
docker run --ulimit nofile=8192:16384 이미지이름
```

지정하지 않으면 `dockerd`에 설정한 기본값을 쓰고, 그것도 없으면 Docker 데몬의 한도를 물려받습니다. 여기서도 원리는 상속입니다.

## 한도 부족인가 누수인가

한도를 올릴지, 코드를 고칠지는 추세가 정합니다. 접속을 받은 뒤 상대가 끊어도 닫지 않는 프로그램을 만들고, 1.2초마다 개수를 쟀습니다.

```bash
for i in 1 2 3 4; do sleep 1.2; echo "$(date +%T) fd=$(ls /proc/$PID/fd | wc -l)"; done
```

```text
23:14:58 fd=69
23:14:59 fd=134
23:15:00 fd=200
23:15:02 fd=265
```

일정한 속도로 늘기만 합니다. 실제 서비스에서는 간격을 몇 분으로 잡고, 트래픽이 줄어든 시간대에도 내려오지 않는지를 봅니다. 늘었다가 일정한 선에서 멈추면 누수가 아니라 미리 만들어 재사용하는 연결 풀일 수 있습니다.

누수로 보이면 **무엇이** 번호표를 차지했는지 셉니다. `/proc/<PID>/fd`의 각 항목은 대상을 가리키는 링크입니다.

```bash
ls -l /proc/$PID/fd | awk 'NR>1{t=$NF; sub(/:\[.*/,"",t); print t}' | sort | uniq -c | sort -rn
ss -tnp | grep "pid=$PID," | awk '{print $1}' | sort | uniq -c
```

```text
    302 socket
     30 /etc/hosts
      2 (표준 출력·오류가 연결된 로그 파일)

    300 CLOSE-WAIT
```

소켓이 302개로 대부분이고, 그중 300개가 `CLOSE-WAIT`입니다. 상대는 끊었는데 우리 프로그램이 `close()`하지 않은 연결이라는 뜻이므로 코드의 정리 누락이 원인입니다. 같은 일반 파일(`/etc/hosts`)이 30번 열린 것도 별도의 누수 단서입니다.

여기서 `lsof -p PID | wc -l`로 세면 안 됩니다. 이 프로세스의 실제 fd는 334개인데 `lsof`는 349줄을 냈습니다. 제목 줄과 함께 실행 파일, 공유 라이브러리, 현재 폴더처럼 **fd를 쓰지 않는 항목**도 나열하기 때문입니다. 한도와 비교할 숫자는 `/proc/<PID>/fd`에서 얻어야 합니다.

서버 전체에서 한도에 가까운 프로세스를 찾을 때는 개수보다 비율이 유용합니다.

```bash
#!/bin/bash
# fdtop.sh: fd 사용률이 높은 순. 다른 사용자의 프로세스까지 보려면 root로 실행
for d in /proc/[0-9]*; do
  used=$(ls "$d/fd" 2>/dev/null | wc -l)
  soft=$(awk '/^Max open files/ {print $4}' "$d/limits" 2>/dev/null)
  [[ $soft =~ ^[1-9][0-9]*$ && $used -gt 0 ]] || continue
  printf '%3d%% %6d/%-7d pid=%-7s %s\n' $((used * 100 / soft)) "$used" "$soft" "${d#/proc/}" "$(cat "$d/comm")"
done | sort -rn | head -"${1:-10}"
```

```text
 83%    334/400     pid=22390   python3
  1%     12/1024    pid=20876   dbus-daemon
  0%    271/65536   pid=1       process_api
```

한도를 400으로 두고 다시 띄운 누수 프로그램이 맨 위에 나옵니다. 상시 감시라면 Prometheus 클라이언트 라이브러리가 표준으로 정한 `process_open_fds`와 `process_max_fds`의 비율에 경보를 거는 방법이 있습니다. 예컨대 70%를 넘은 상태가 이어질 때와, 며칠 동안 최저점이 계속 오를 때를 따로 알리면 부족과 누수를 구분할 수 있습니다. 70%는 출발점으로 제안하는 값이니 평소 최댓값을 보고 조정하세요.

### 코드에서 누수가 생기는 전형적인 자리

정상 경로에서는 닫지만 예외가 나면 건너뛰는 코드가 흔합니다. 형식 오류를 일부러 내면서 100번씩 호출했습니다.

```python
opened = []                     # 다른 객체가 참조를 쥐고 있는 상황을 흉내

def bad(path):
    f = open(path)
    opened.append(f)
    if "\0" not in f.read():
        raise ValueError("형식 오류")
    f.close()                   # 예외가 나면 여기까지 오지 않는다

def good(path):
    with open(path) as f:       # 어떤 경로로 나가도 닫힌다
        opened.append(f)
        if "\0" not in f.read():
            raise ValueError("형식 오류")
```

```text
bad 늘어난 fd: 100
good 늘어난 fd: 0
```

평소에는 멀쩡하다가 **잘못된 입력이나 외부 장애가 늘어난 날** 한도에 닿는 이유가 여기에 있습니다. Python의 `with`, Java의 try-with-resources, Go의 `defer`가 같은 역할을 합니다. HTTP 응답 본문, 데이터베이스 연결, 파일 감시 객체처럼 "파일처럼 보이지 않는" 자원도 함께 점검하세요.

두 번째 자리는 **자식 프로세스**입니다. 앞서 기반 기술에서 한도가 상속된다고 했는데, 열린 fd도 상속됩니다. 다른 프로그램으로 바뀔 때 자동으로 닫으라는 표시(close-on-exec)가 없으면, 자식은 쓰지도 않을 번호표를 들고 시작합니다. 파일 하나를 열어 둔 채 표시만 바꿔 자식을 띄웠습니다.

```python
import os, subprocess
fd = os.open("/etc/hostname", os.O_RDONLY)          # Python은 기본으로 close-on-exec를 켠다
show = ["sh", "-c", "ls -l /proc/self/fd | grep -c hostname"]
for inheritable in (False, True):
    os.set_inheritable(fd, inheritable)
    r = subprocess.run(show, close_fds=False, capture_output=True, text=True)
    print(f"자식에게 전달={inheritable}: 자식이 가진 hostname fd {r.stdout.strip()}개")
```

```text
자식에게 전달=False: 자식이 가진 hostname fd 0개
자식에게 전달=True: 자식이 가진 hostname fd 1개
```

이런 누수는 부모의 코드가 `close()`를 제대로 불러도 남습니다. 부모가 닫은 연결을 오래 사는 자식이 계속 쥐고 있어 상대에게 종료가 전달되지 않는 식입니다. C로 직접 작성한다면 `open()`에 `O_CLOEXEC`를 함께 넘기는 것이 안전합니다. 연 다음에 따로 표시하면, 그 사이에 다른 스레드가 자식을 만들어 fd가 새어 나갈 수 있습니다.

## 한도에 닿은 서버는 왜 CPU까지 태우는가

fd가 바닥난 서버를 재시작하지 않고 두면 어떻게 될까요? 한도를 20으로 묶은 서버에 30개 접속을 보냈습니다. 서버는 `epoll`로 기다리다가 `accept()`가 `EMFILE`로 실패하면 무시하고 루프를 돕니다. 비교군은 실패할 때마다 0.2초를 쉽니다.

```python
while time.monotonic() < end:
    for _ in sel.select(timeout=0.5):
        try:
            conns.append(ls.accept()[0])
        except OSError as e:
            if e.errno != errno.EMFILE:
                raise
            fails += 1
            if mode == "pause":
                time.sleep(0.2)       # 잠시 accept를 멈춘다
```

```text
naive: 받은 연결=15 EMFILE=1769581 루프=1769597 CPU=3.30s / 4s
pause: 받은 연결=15 EMFILE=17 루프=33 CPU=0.02s / 4s
```

받은 연결은 똑같이 15개인데, 쉬지 않는 쪽은 4초 동안 약 177만 번 실패하며 CPU를 3.30초 썼습니다. 앞서 기반 기술에서 본 두 성질 때문입니다. `accept()`가 실패해도 접속은 대기열에 남고, `epoll`은 일이 남아 있으니 곧바로 다시 깨웁니다. 그 상태의 대기열은 이랬습니다.

```text
State  Recv-Q Send-Q Local Address:Port Peer Address:Port
LISTEN 15     128        127.0.0.1:7001      0.0.0.0:*
```

클라이언트는 30개 모두 `connect`에 **성공**했습니다. 커널이 접속을 완성해 주었기 때문입니다. 그중 15개는 `accept()`조차 되지 못한 채 대기열에 남아 있습니다. 그래서 겉으로는 "연결은 되는데 응답이 없다", "CPU가 갑자기 높다"로 보이고, 포트가 열렸는지만 보는 상태 점검은 정상이라고 답합니다. 실제 요청을 보내 응답까지 확인하는 점검이 필요합니다.

쉬는 방법은 CPU를 아낄 뿐 접속을 처리해 주지는 못하고, 예제처럼 루프 전체를 재우면 이미 받은 연결의 처리도 늦어집니다. 실제 서버에서는 듣는 소켓의 감시만 잠시 끄고 기존 연결은 계속 처리하는 편이 낫습니다. 더 좋은 방법은 한도보다 낮은 최대 접속 수를 애플리케이션에 정해 두는 것입니다. 그래야 로그 파일과 데이터베이스 연결에 쓸 fd가 남습니다.

## 한도를 1024로 묶어 둔 이유: select()의 함정

하드 한도는 524,288로 넉넉한데 소프트는 왜 아직 1,024일까요? 오래된 대기 함수 `select()` 때문입니다. 이 함수는 fd를 1,024칸짜리 표에 표시하므로 1,023번까지만 다룹니다. fd는 비어 있는 가장 작은 번호부터 받으니, 소프트 한도가 1,024면 이 범위를 넘을 일이 없습니다. 1,500번 fd를 만들어 `poll()`과 비교했습니다.

```c
int fd = fcntl(p[0], F_DUPFD, 1500);        /* 1500번 이상의 fd를 만든다 */
struct pollfd pf = { .fd = fd, .events = POLLIN };
printf("fd=%d FD_SETSIZE=%d poll=%d\n", fd, FD_SETSIZE, poll(&pf, 1, 0));
fd_set s; FD_ZERO(&s);
FD_SET(fd, &s);                             /* 1024칸짜리 표 밖에 쓴다 */
printf("select=%d\n", select(fd + 1, &s, 0, 0, 0));
```

```text
(gcc -O2 -D_FORTIFY_SOURCE=2)
fd=1500 FD_SETSIZE=1024 poll=1
*** bit out of range 0 - FD_SETSIZE on fd_set ***: terminated

(gcc -O0 -U_FORTIFY_SOURCE)
fd=1500 FD_SETSIZE=1024 poll=1
select=-1
```

`poll()`은 읽을 데이터가 있다고 바르게 답했습니다. `select()`는 보호 기능을 켜고 컴파일하면 프로그램이 강제로 끝났고, 끄면 오류 값만 돌려주고 지나갔습니다. 두 번째가 더 위험합니다. `FD_SET`이 이미 표 바깥의 메모리를 건드렸기 때문입니다. 매뉴얼은 이 경우를 정의되지 않은 동작(undefined behavior)이라고 하므로 결과는 매번 다를 수 있습니다. Python은 미리 검사해 `ValueError: filedescriptor out of range in select()`를 냅니다.

그래서 systemd 공식 매뉴얼은 소프트 한도를 1,024 위로 올리는 일에 주의하라고 하며, 프로그램이 `select()`를 쓰지 않는다면 **스스로** 소프트를 하드까지 올리는 방식을 권합니다. 특별한 권한이 필요 없습니다.

```python
import resource
soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
resource.setrlimit(resource.RLIMIT_NOFILE, (hard, hard))
```

```text
1024 -> 20000
```

Go는 1.19부터 `os` 패키지를 쓰는 프로그램에서 이 일을 자동으로 합니다. 소프트 1,024인 셸에서 Go 1.27.5와 Python을 나란히 실행했습니다.

```text
go     soft = 19999 hard = 20000
python soft = 1024 hard = 20000
```

이번 Go 버전은 하드보다 1 작은 값까지 올렸고 Python은 그대로입니다. 같은 서버에서 언어에 따라 한도가 다른 이유입니다. "Go 서비스는 괜찮은데 Python 서비스만 오류가 난다"면 트래픽 차이 말고 이것도 확인해 보세요.

### 그렇다고 무한히 올리면 안 되는 이유

한도 자체가 메모리를 예약하지는 않습니다. 문제는 한도만큼 반복하거나 배열을 만드는 프로그램입니다. 자식을 띄우기 전에 "혹시 열려 있을지 모르는 fd"를 3번부터 한도까지 모두 닫는 옛 관용구를 재 봤습니다.

| 닫는 방법 | 1,024까지 | 524,288까지 | 1,048,576까지 |
|---|---:|---:|---:|
| `close()` 반복 | 0.1ms | 46ms | 91ms |
| `close_range()` 한 번 | 상한과 관계없이 0.002ms | 왼쪽과 같음 | 왼쪽과 같음 |

샌드박스에서 두 번 잰 값을 반올림했습니다. 자식 프로세스를 자주 만드는 프로그램이라면 90ms가 매번 더해집니다. 반복 횟수에 비례하므로 한도가 10억이면 1분을 훌쩍 넘길 계산입니다. 리눅스 5.9에 추가된 `close_range()`는 이 비용을 없애지만 오래된 프로그램은 모릅니다. systemd 240의 변경 기록도 fd마다 한 칸인 큰 배열을 할당하는 프로그램 때문에 하드 기본값을 512K에서 멈췄다고 설명합니다. `infinity`보다 필요한 만큼의 숫자를 적으세요.

## 업무 예시: 배포 뒤 오류가 다시 난 API 서버

가상의 상황입니다. 주문 API가 저녁마다 `Too many open files`를 냅니다. 담당자는 지난주에 `limits.conf`를 65,536으로 고치고 서버에 다시 접속해 `ulimit -n`으로 확인까지 했습니다. 그런데 어제도 같은 오류가 났습니다.

1. **실제 한도 확인**: `/proc/<PID>/limits`를 보니 소프트가 1,024입니다. 앞서 기반 기술에서 본 상속 때문에 `limits.conf`는 서비스에 닿지 않았습니다.
2. **개수와 추세 확인**: 낮에는 300개, 저녁 최고 시간에는 1,000개를 넘고, 자정에는 다시 300개로 내려옵니다. 누수보다 한도 부족에 가깝습니다.
3. **필요량 계산**: 아래처럼 구성 요소별로 더합니다.
4. **적용**: 유닛에 `LimitNOFILE=`을 넣고 재시작한 뒤 `/proc/<PID>/limits`로 확인합니다.
5. **재발 감시**: 사용률 경보와 자정 최저점 추이를 대시보드에 추가합니다.

필요량은 감으로 정하지 않고 최악의 순간을 더해 구합니다.

```python
clients   = 3000        # 동시에 받을 최대 접속 수
upstream  = 3000        # 접속마다 뒤쪽 서비스로 여는 연결 1개
db_pool   = 50          # 데이터베이스 연결 풀
files_etc = 100         # 로그, 설정, 내부 파이프 등
need = clients + upstream + db_pool + files_etc
print(need, "→ 여유 2배:", need * 2)
```

```text
6150 → 여유 2배: 12300
```

이 경우 `LimitNOFILE=16384` 정도가 무난합니다. 만약 2번에서 자정에도 개수가 내려오지 않았다면 4번을 급한 불 끄기로만 쓰고, `CLOSE-WAIT` 개수와 열린 파일 목록으로 닫지 않는 코드를 찾아야 합니다. 서비스가 `select()`를 쓰는 오래된 라이브러리에 기대고 있다면 한도를 올리기 전에 그것부터 바꿔야 합니다.

## 한계와 적용 기준 Q&A

### Q. 오류가 났을 때 확인 순서를 한 번에 정리하면요?

문장 끝에 `in system`이 있는지 봅니다. 있으면 서버 전체를, 없으면 해당 프로세스를 봅니다. 다음으로 `/proc/<PID>/limits`와 `/proc/<PID>/fd`의 개수를 비교합니다. 한도에 가까우면 추세를 재서 부족과 누수를 가립니다. 한도에 한참 못 미치면 inotify를 의심하고 `strace`로 실패한 호출을 확인합니다. 단, 오류가 난 순간에만 치솟았다가 내려왔을 수 있으니 한 번의 측정으로 "한도와 무관하다"고 결론 내리면 안 됩니다.

### Q. 모든 서비스의 기본값을 한꺼번에 올려도 되나요?

`/etc/systemd/system.conf`의 `DefaultLimitNOFILE=`로 할 수는 있지만 권하지 않습니다. 소프트를 전역으로 올리면 `select()`를 쓰는 프로그램까지 위험 범위에 들어갑니다. 필요한 서비스에만 유닛별로 적으면 영향 범위가 분명하고 설정 이력도 남습니다.

### Q. 데이터베이스 서버도 같은 방법으로 보면 되나요?

확인 방법은 같습니다. 다만 데이터베이스는 자체 설정으로 파일 사용량을 조절하는 경우가 많습니다. PostgreSQL에는 서버 프로세스마다 동시에 열 파일 수를 제한하는 `max_files_per_process`가, MySQL에는 `open_files_limit`이 있습니다. OS 한도와 제품 설정을 함께 맞추고, 값은 사용 중인 버전의 공식 문서에서 확인하세요.

### Q. 오류가 난 프로세스에 접속조차 안 되면 어떻게 하나요?

`/proc/<PID>`는 그 프로세스의 fd를 쓰지 않고 바깥에서 읽으므로 계속 볼 수 있습니다. 재시작하기 전에 `ls -l /proc/<PID>/fd`와 `ss -tnp`의 출력을 파일로 저장하세요. 재시작하면 증거가 사라집니다. 그런 다음 `prlimit`으로 소프트를 하드 이내에서 잠시 올려 시간을 벌 수 있습니다.

### Q. 이 글의 수치는 어디까지 믿어도 되나요?

오류의 종류, 상속 관계, 설정이 반영되는 시점은 문서와 실행 결과가 일치하므로 다른 최신 리눅스에서도 같은 방향으로 기대할 수 있습니다. 반면 하드 20,000은 이 샌드박스의 제약이고, CPU 시간과 `close()` 시간은 장비에 따라 달라집니다. 기본값도 배포판이 바꿀 수 있으니 본인 서버의 `/proc`에서 확인하는 것이 최종 답입니다.

<h3 class="references-heading">참고 자료</h3>

- [getrlimit(2) 매뉴얼](https://man7.org/linux/man-pages/man2/getrlimit.2.html): 소프트·하드 한도의 정의, `RLIMIT_NOFILE`, 상속 규칙, `prlimit()` 권한
- [open(2) 매뉴얼](https://man7.org/linux/man-pages/man2/open.2.html): 가장 작은 번호를 주는 규칙, `EMFILE`과 `ENFILE`, `O_CLOEXEC`
- [Linux 커널 문서: /proc/sys/fs](https://docs.kernel.org/admin-guide/sysctl/fs.html): `file-max`, `file-nr`, `nr_open`의 의미와 커널 로그 문구
- [systemd.exec(5) 매뉴얼](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html): `LimitNOFILE=`의 형식과 소프트 한도를 올릴 때의 주의
- [systemd-system.conf(5) 매뉴얼](https://www.freedesktop.org/software/systemd/man/latest/systemd-system.conf.html): `DefaultLimitNOFILE=`의 기본값 1024:524288
- [systemd 240 변경 기록](https://raw.githubusercontent.com/systemd/systemd/v240/NEWS): 하드 한도 512K와 `fs.file-max` 자동 상향의 배경
- [File Descriptor Limits (Lennart Poettering)](https://0pointer.net/blog/file-descriptor-limits.html): `select()`와 1024의 관계, 프로그램 작성자를 위한 권장 방식
- [select(2) 매뉴얼](https://man7.org/linux/man-pages/man2/select.2.html): `FD_SETSIZE` 제약과 정의되지 않은 동작
- [inotify_init(2) 매뉴얼](https://man7.org/linux/man-pages/man2/inotify_init.2.html): inotify 인스턴스 한도에서도 `EMFILE`이 나는 조건
- [pam_limits(8) 매뉴얼](https://man7.org/linux/man-pages/man8/pam_limits.8.html): 세션에만 적용되는 `limits.conf`의 범위
- [nginx 공식 문서: Core functionality](https://nginx.org/en/docs/ngx_core_module.html): `worker_connections`와 `worker_rlimit_nofile`
- [close_range(2) 매뉴얼](https://man7.org/linux/man-pages/man2/close_range.2.html): 여러 fd를 한 번에 닫는 시스템 콜
- [Go 1.19 릴리스 노트](https://go.dev/doc/go1.19): 소프트 한도 자동 상향
- [docker container run 문서](https://docs.docker.com/reference/cli/docker/container/run/): `--ulimit` 형식
- [Prometheus 문서: Writing client libraries](https://prometheus.io/docs/instrumenting/writing_clientlibs/): `process_open_fds`, `process_max_fds` 지표
