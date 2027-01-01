---
layout: post
title: "docker stop이 10초 걸리고 exit code 137이 나는 이유: 컨테이너 PID 1과 SIGTERM, exec·tini로 고치기"
categories: [Infrastructure]
tags: [infrastructure, docker, docker-stop, exit-code-137, exit-code-143, pid-1, sigterm, sigkill, graceful-shutdown, entrypoint, exec-form, tini, zombie-process, stopsignal, troubleshooting]
description: "docker stop이 매번 10초를 채우고 exit code 137로 끝나는 이유를 컨테이너의 PID 1과 SIGTERM 처리 규칙으로 설명합니다. CMD의 shell 형식과 exec 형식, entrypoint 스크립트의 exec, --init(tini), STOPSIGNAL을 바꿔 가며 종료 시간과 처리 중이던 요청의 결과를 Docker 29에서 직접 비교하고, 좀비 프로세스와 Kubernetes 유예 시간까지 정리합니다."
---

## 먼저 답하기

### Q. `docker stop`이 왜 항상 10초쯤 걸리나요?

종료 요청이 앱에 닿지 않았거나, 닿았는데 앱이 처리하지 않았기 때문입니다. `docker stop`은 컨테이너의 1번 프로세스(PID 1)에 `SIGTERM`을 보내고, 리눅스 컨테이너에서는 기본 10초를 기다린 뒤 `SIGKILL`로 강제 종료합니다. 10초가 꽉 찼다면 정상 종료에 실패한 것입니다. 가장 흔한 원인은 **셸이 PID 1을 차지한 것**이고, 그다음은 **앱에 `SIGTERM` 처리 코드가 없는 것**입니다.

### Q. 종료 코드 137은 메모리 부족 아닌가요?

그럴 수도 있지만 아닐 수도 있습니다. 137은 128 + 9, 즉 `SIGKILL`로 죽었다는 뜻일 뿐입니다. 메모리 부족으로 죽어도, 10초를 넘겨 강제 종료돼도 똑같이 137입니다. `docker inspect`의 `OOMKilled` 값으로 먼저 구분하세요.

### Q. 어떻게 고치나요?

`CMD ["python", "app.py"]`처럼 exec 형식으로 쓰고, 시작 스크립트가 있으면 마지막 줄을 `exec "$@"`로 끝내세요. 그리고 앱에 `SIGTERM` 처리기를 넣습니다. 둘 중 하나만 해서는 부족합니다.

### Q. `--init`만 붙이면 되지 않나요?

종료는 빨라지지만 **안전해지지는 않습니다**. 이 글의 실습에서 `--init`만 붙인 컨테이너는 0.2초 만에 꺼졌고, 처리 중이던 요청도 함께 끊겼습니다.

### Q. 실행 결과는 직접 돌려 본 것인가요?

네. Ubuntu 24.04 샌드박스에서 Docker Engine 29.10.2, `python:3.13-slim`(Debian 13, dash 0.5.12), `node:22-slim`(Node.js 22.24.0, npm 10.9.9), `nginx:1.28` 이미지로 실행했습니다. 시간은 한 번씩 잰 값이라 소수점 아래는 달라질 수 있습니다. Kubernetes 설정은 실행하지 않았으며 해당 위치에 표시했습니다.

## 먼저 알아둘 기반 기술

이 문제는 도커 명령보다 리눅스가 프로세스를 끝내는 규칙에서 나옵니다. 가장 아래 개념부터 쌓아 보겠습니다.

### 프로세스, 부모와 자식, 좀비

프로세스(process)는 실행 중인 프로그램이고, PID(Process ID)는 커널이 붙인 번호입니다. 모든 프로세스에는 자신을 만든 부모가 있습니다. 자식이 끝나면 커널은 종료 결과를 바로 지우지 않고, 부모가 `wait()` 계열 시스템 콜로 확인해 갈 때까지 남겨 둡니다. 이렇게 일은 끝났지만 기록이 남은 상태가 좀비(zombie)입니다. 퇴사는 했지만 인사팀이 서류를 처리하지 않아 명부에 이름이 남은 직원과 같습니다.

부모가 먼저 끝나면 자식은 고아가 되고, 보통 PID 1이 새 부모가 됩니다. 그래서 PID 1에는 남의 자식까지 거두는 의무가 생깁니다. 이 개념은 아래 「`--init`과 tini가 해결하는 것과 못 하는 것」 절에서 좀비가 쌓이는 실험을 읽는 데 쓰입니다.

### 시그널: 기본 동작과 처리기

시그널(signal)은 프로세스에 보내는 짧은 알림입니다. `SIGTERM`(15번)은 "정리하고 끝내 달라"는 요청이고, `SIGKILL`(9번)은 커널이 바로 없애는 명령입니다. 프로그램은 `SIGTERM`을 받으면 실행할 함수를 등록할 수 있는데, 이것을 처리기(handler)라고 합니다. 등록하지 않으면 기본 동작이 적용되고, `SIGTERM`의 기본 동작은 종료입니다. `SIGKILL`은 처리기를 달 수도, 무시할 수도 없습니다.

퇴근 안내 방송과 건물 단전의 차이로 보면 쉽습니다. 방송을 들으면 하던 일을 저장하지만, 단전은 저장할 틈을 주지 않습니다. 평범한 프로세스는 처리기가 없어도 `SIGTERM`에 죽습니다. 이 상식이 컨테이너에서 깨지는 이유가 「PID 1은 왜 SIGTERM에 꿈쩍하지 않는가」 절의 주제입니다.

### 종료 코드와 128 + n

종료 코드(exit code)는 프로세스가 끝나며 남기는 숫자입니다. 0은 성공이고 나머지는 실패로 봅니다. 시그널 n번 때문에 죽으면 셸과 도커는 128 + n으로 표시합니다. 9번 `SIGKILL`은 137, 15번 `SIGTERM`은 143, 2번 `SIGINT`는 130입니다.

```bash
bash -c 'kill -9 $$'; echo $?     # 137
bash -c 'kill -15 $$'; echo $?    # 143
```

숫자가 말해 주는 것은 "무엇으로 죽었는가"까지입니다. "누가, 왜 보냈는가"는 없습니다. 이 차이를 알아야 「실행 중인 컨테이너 진단하기」 절에서 137의 원인을 나눌 수 있습니다.

### PID 네임스페이스: 컨테이너마다 있는 1번

네임스페이스(namespace)는 프로세스에게 보이는 범위를 나누는 커널 기능입니다. PID 네임스페이스를 새로 만들면 그 안의 첫 프로세스가 1번이 됩니다. 호스트에서 21626번인 프로세스가 컨테이너 안에서는 1번일 수 있습니다. 아파트 동마다 101호가 따로 있는 것과 비슷합니다.

리눅스에서 1번은 원래 init, 즉 시스템을 시작하고 모든 프로세스를 돌보는 특별한 프로그램의 자리입니다. 커널은 컨테이너의 1번도 똑같이 특별하게 다룹니다. 1번이 끝나면 커널이 그 네임스페이스의 나머지 프로세스를 모두 `SIGKILL`로 없앱니다. 우리가 만든 웹 서버는 자기가 이 자리에 앉은 줄 모릅니다. 이 어긋남이 「docker stop이 하는 일과 네 가지 결말」 절 전체의 바탕입니다.

### fork와 exec: 셸이 프로그램을 띄우는 두 방법

셸이 `python app.py`를 실행하면 보통 자신을 복제(`fork`)한 뒤, 복제본이 파이썬으로 바뀝니다(`execve`). 셸은 남아서 자식이 끝나기를 기다립니다. 반면 `exec python app.py`라고 쓰면 복제하지 않고 **셸 자신이 파이썬으로 바뀝니다**. PID는 그대로입니다.

앞의 방식은 대리인을 세우고 옆에서 기다리는 것, 뒤의 방식은 자리를 통째로 넘겨주는 것입니다. 컨테이너에서는 이 차이로 누가 1번인지가 정해집니다. 「Dockerfile 표기법이 PID 1을 바꾼다」 절의 비교와 「셸이 남아 있어야 할 때: trap과 wait」 절의 스크립트가 모두 여기서 출발합니다.

### 유예 시간과 연결 비우기

유예 시간(grace period)은 종료 요청과 강제 종료 사이의 간격입니다. 그동안 서버가 새 요청을 그만 받고 진행 중인 요청을 끝내는 것을 연결 비우기(connection draining)라고 하고, 이렇게 끝나는 것을 정상 종료(graceful shutdown)라고 합니다. 가게가 입구 불을 끄고 이미 앉은 손님의 식사는 마저 내는 것과 같습니다.

유예 시간만 늘리고 요청을 알아듣지 못하면 늦게 죽을 뿐이고, 알아들어도 시간이 모자라면 중간에 끊깁니다. 이 두 조건은 「빨리 끝나는 것과 안전하게 끝나는 것은 다르다」 절에서 실험하고, 「유예 시간 정하기: Docker, Compose, Kubernetes」 절에서 값으로 정합니다.

### 기반 개념 연결 지도

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
|---|---|---|
| PID 네임스페이스 | docker stop이 하는 일과 네 가지 결말 | 시그널을 받는 1번이 누구인지 |
| 시그널 처리기 | PID 1은 왜 SIGTERM에 꿈쩍하지 않는가 | 처리기 없는 1번에서 시그널이 버려지는 규칙 |
| fork와 exec | Dockerfile 표기법이 PID 1을 바꾼다 | 셸과 앱 중 누가 1번이 되는지 |
| 유예 시간과 연결 비우기 | 빨리 끝나는 것과 안전하게 끝나는 것은 다르다 | 처리 중인 요청의 생존 조건 |
| fork와 exec, 시그널 처리기 | 셸이 남아 있어야 할 때: trap과 wait | 셸이 시그널을 넘기는 방법 |
| 부모와 자식, 좀비 | `--init`과 tini가 해결하는 것과 못 하는 것 | 고아 프로세스를 거두는 역할 |
| 시그널 처리기 | 종료 신호가 SIGTERM이 아닌 프로그램: STOPSIGNAL | 프로그램마다 다른 시그널의 의미 |
| 종료 코드와 128 + n | 실행 중인 컨테이너 진단하기 | 137과 143의 원인 구분 |
| 유예 시간과 연결 비우기 | 유예 시간 정하기: Docker, Compose, Kubernetes | 설정값 계산 |
| PID 네임스페이스 | 업무 예시: 배포할 때마다 요청이 몇 건씩 실패한다 | 구조부터 확인하는 순서 |
| 종료 코드와 128 + n | 한계와 적용 기준 Q&A | 143을 실패로 볼지 판단 |

## docker stop이 하는 일과 네 가지 결말

`docker stop`의 동작은 단순합니다. PID 1에 `SIGTERM`을 보내고, 기다리고, 안 끝나면 `SIGKILL`을 보냅니다. 기본 대기 시간은 리눅스 컨테이너 10초, 윈도우 컨테이너 30초입니다. 중요한 것은 시그널이 **컨테이너 전체가 아니라 PID 1에만** 간다는 점입니다.

<figure class="article-figure"><img src="{{ '/assets/images/docker-stop-pid1-signal-paths.svg' | relative_url }}" alt="docker stop의 SIGTERM이 도착한 뒤의 네 경우. 셸이 PID 1이거나 처리기 없는 앱이 PID 1이면 시그널이 버려져 10초 뒤 137로 끝나고, init 아래 셸이 있으면 0.2초 만에 끝나지만 요청이 끊기며, 처리기 있는 앱이 PID 1이면 요청을 마치고 0으로 끝난다"><figcaption>같은 명령이라도 PID 1이 누구인지에 따라 결말이 달라집니다. 시간은 이 글의 실습 값입니다. 이미지 출처: 직접 제작</figcaption></figure>

실습에 쓸 앱입니다. 요청 하나를 3초 동안 처리하는 작은 웹 서버이고, 환경 변수 `HANDLE_TERM=1`을 줄 때만 `SIGTERM` 처리기를 등록합니다. 같은 코드로 두 경우를 비교하기 위해서입니다.

```python
# app.py
import os, signal, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

def log(msg): print(f"[pid {os.getpid()}] {msg}", flush=True)

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        time.sleep(3)                      # 3초 걸리는 주문 처리라고 가정
        body = b"order saved\n"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        log("요청 처리 완료")
    def log_message(self, *args): pass

class Server(ThreadingHTTPServer):
    daemon_threads = False                 # 종료 전에 요청 스레드를 기다림

server = Server(("", 8000), Handler)

def on_term(signum, frame):
    log("SIGTERM 수신, 새 연결 중단")
    threading.Thread(target=server.shutdown).start()

if os.environ.get("HANDLE_TERM") == "1":
    signal.signal(signal.SIGTERM, on_term)
log("시작")
server.serve_forever()
server.server_close()                      # 진행 중인 요청 스레드를 기다림
log("정리 끝, 종료")
```

처리기 안에서 `server.shutdown()`을 바로 부르지 않고 새 스레드에 맡긴 데는 이유가 있습니다. 파이썬 처리기는 메인 스레드에서 실행되는데, `shutdown()`은 `serve_forever()`가 멈출 때까지 기다립니다. 같은 스레드에서 부르면 서로를 기다리는 교착 상태가 됩니다. 공식 문서도 다른 스레드에서 부르라고 적고 있습니다.

## PID 1은 왜 SIGTERM에 꿈쩍하지 않는가

먼저 exec 형식으로 띄운 같은 이미지에서 처리기만 켜고 꺼 보겠습니다. 이미지 `lab:exec`의 마지막 줄은 `CMD ["python", "app.py"]`입니다.

```bash
docker run -d --name nohandler lab:exec
docker run -d --name handler -e HANDLE_TERM=1 lab:exec
docker run -d --name init-nohand --init lab:exec
time docker stop nohandler      # 나머지도 같은 방법으로 측정
docker inspect -f '{% raw %}{{.State.ExitCode}}{% endraw %}' nohandler
```

```text
nohandler     10.2초  종료 코드 137  PID 1: python app.py
handler        0.2초  종료 코드 0    PID 1: python app.py
init-nohand    0.2초  종료 코드 143  PID 1: /sbin/docker-init -- python app.py
```

첫 줄과 셋째 줄을 비교해 보세요. 앱 코드는 똑같이 처리기가 없습니다. 그런데 앱이 2번 이후의 평범한 프로세스일 때는 `SIGTERM`에 바로 죽고(143), 1번일 때는 10초를 버팁니다.

앞서 기반 기술에서 본 대로 처리기가 없으면 기본 동작인 종료가 적용되어야 합니다. 하지만 PID 네임스페이스의 1번은 예외입니다. **1번이 처리기를 등록한 시그널만 전달되고, 나머지는 커널이 버립니다.** 실수로 1번을 죽여 시스템 전체가 무너지는 일을 막는 보호 장치입니다. 1번을 `kill -9`로 죽일 수 있는지도 컨테이너 안에서 해 봤습니다. `s-no`는 같은 `lab:exec` 이미지를 처리기 없이 띄운 컨테이너입니다.

```bash
docker exec s-no python -c "import os; os.kill(1, 9); os.kill(1, 15); print('보냄')"
docker ps --filter name=s-no --format '{% raw %}{{.Names}} {{.Status}}{% endraw %}'
```

```text
보냄
s-no Up 1 second
```

오류 없이 전송됐는데 컨테이너는 멀쩡합니다. 컨테이너 안에서 보낸 `SIGKILL`은 1번에 통하지 않습니다. 반면 호스트처럼 **상위 네임스페이스에서 보낸 `SIGKILL`과 `SIGSTOP`은 강제로 전달**됩니다. 도커가 10초 뒤에 컨테이너를 확실히 없앨 수 있는 근거입니다. "앱이 시그널을 무시한다"는 말은 그래서 절반만 맞습니다. 처리기가 없는 앱이라면 앱이 무시한 것이 아니라 애초에 전달되지 않은 것입니다.

## Dockerfile 표기법이 PID 1을 바꾼다

이번에는 앱에 처리기를 켜 둔 채(`HANDLE_TERM=1`) 시작 방법만 바꿨습니다. Dockerfile의 `CMD`와 `ENTRYPOINT`에는 두 표기법이 있습니다. 배열로 쓰는 exec 형식은 프로그램을 바로 실행하고, 문장처럼 쓰는 shell 형식은 `/bin/sh -c`를 거칩니다.

| 마지막 줄 | 실제 PID 1 | 종료 시간 | 종료 코드 |
|---|---|---|---|
| `CMD ["python", "app.py"]` | `python app.py` | 0.2초 | 0 |
| `CMD python app.py` | `/bin/sh -c python app.py` | 10.2초 | 137 |
| `CMD echo start && python app.py` | `/bin/sh -c echo start ...` | 10.1초 | 137 |
| `CMD ["./entry-noexec.sh"]` | `/bin/sh ./entry-noexec.sh` | 10.2초 | 137 |
| `CMD ["./entry-exec.sh"]` | `python app.py` | 0.5초 | 0 |

처리기를 잘 만들어 놓고도 셋이 10초를 채웠습니다. 셸이 1번이고 앱은 그 자식이기 때문입니다. 넷째 줄의 이미지로 띄운 컨테이너 `s-sh`를 `docker top`으로 보면 관계가 드러납니다. 이때 보이는 번호는 호스트 기준 PID입니다.

```bash
docker top s-sh -o pid,ppid,args
```

```text
PID                 PPID                COMMAND
21626               21601               /bin/sh ./entry-noexec.sh
21639               21626               python app.py
```

`SIGTERM`은 21626번 셸에만 갔습니다. 셸은 처리기를 등록하지 않았으니 커널이 버렸고, 셸이 자식에게 전해 주지도 않습니다. 넷째와 다섯째 줄의 스크립트는 단어 하나만 다릅니다.

```bash
#!/bin/sh
echo "설정 준비"
exec python app.py      # exec가 없으면 셸이 PID 1에 남는다
```

exec 형식으로 적었다고 안심하면 안 된다는 것이 넷째 줄의 교훈입니다. 배열로 스크립트를 지정하면 그 스크립트를 해석하는 셸이 1번이 됩니다.

### "shell 형식인데 우리는 잘 꺼진다"가 가능한 이유

인터넷의 설명과 실제 결과가 다르게 나오는 지점이 있습니다. 일부 셸은 `-c`로 받은 마지막 명령을 실행할 때 복제를 생략하고 스스로 그 프로그램으로 바뀝니다. 이미지별로 1번을 확인했습니다.

| `-c`에 넘긴 명령 | Alpine 3.22의 sh | Debian 13의 bash | Debian 13의 sh(dash) |
|---|---|---|---|
| `sleep 100` | `sleep 100` | `sleep 100` | `sh -c ...` |
| `echo a && sleep 100` | `sleep 100` | `sleep 100` | `sh -c ...` |
| `sleep 100; echo b` | `sh -c ...` | `bash -c ...` | `sh -c ...` |

같은 Dockerfile 문장이 Alpine에서는 잘 꺼지고 Debian 계열로 베이스를 바꾸면 10초가 걸릴 수 있습니다. 뒤에 명령을 하나 덧붙이는 것만으로도 깨집니다. 이런 최적화에 기대지 말고 exec 형식이나 명시적인 `exec`를 쓰는 편이 안전합니다.

### 권장 형태

준비 작업이 필요하면 `ENTRYPOINT`에 스크립트를, `CMD`에 앱 명령을 배열로 둡니다. `"$@"`는 스크립트가 받은 인수 전체이고, 여기에는 `CMD`의 내용이 들어옵니다.

```dockerfile
FROM python:3.13-slim
WORKDIR /app
COPY app.py ep.sh ./
ENTRYPOINT ["./ep.sh"]
CMD ["python", "app.py"]
```

```bash
#!/bin/sh
set -e
echo "설정 준비"        # 환경 변수 확인, 설정 파일 생성 등
exec "$@"
```

이 이미지로 3초짜리 요청을 처리하는 도중에 멈춰 봤습니다. 1번은 파이썬이 되었고 요청도 끝까지 처리됐습니다.

```text
설정 준비
[pid 1] 시작
[pid 1] SIGTERM 수신, 새 연결 중단
[pid 1] 요청 처리 완료
[pid 1] 정리 끝, 종료
```

`ENTRYPOINT`를 shell 형식으로 쓰면 안 됩니다. 이때는 `CMD`와 `docker run` 뒤의 인수가 모두 무시되어 이 구조가 성립하지 않습니다.

## 빨리 끝나는 것과 안전하게 끝나는 것은 다르다

종료 시간만 보면 `--init`과 처리기 추가가 비슷해 보입니다. 사용자에게 중요한 것은 처리 중이던 요청입니다. 3초짜리 요청을 보내고 1초 뒤에 `docker stop`을 실행해, 요청을 보낸 curl이 무엇을 받았는지 비교했습니다.

| 구성 | 종료 시간 | 종료 코드 | 클라이언트가 받은 결과 |
|---|---|---|---|
| 처리기 있음 | 2.2초 | 0 | `order saved` |
| 처리기 없음 + `--init` | 0.2초 | 143 | 빈 응답 오류(curl 52) |
| 처리기 있음 + `-t 1`(1초만 대기) | 1.2초 | 137 | 빈 응답 오류(curl 52) |
| 처리기 없음, 앱이 PID 1 | 10.2초 | 137 | `order saved` |

2.2초는 남은 처리 시간만큼 기다린 결과입니다. 앞서 기반 기술에서 본 연결 비우기가 일어난 것입니다. 셋째 줄은 처리기가 있어도 유예 시간이 짧으면 소용없다는 증거입니다.

넷째 줄이 함정입니다. 가장 나쁜 구성인데 요청은 성공했습니다. 시그널을 모르니 10초 동안 평소처럼 일했고, 3초짜리 요청이 그 안에 끝났을 뿐입니다. 이 앱은 10초 내내 **새 요청도 계속 받다가** 끊깁니다. 가벼운 테스트는 통과하고, 트래픽이 이어지는 운영에서만 마지막 순간의 요청이 실패합니다.

### npm start로 띄운 Node.js

`npm start`도 중간에 프로세스를 끼워 넣습니다. `SIGTERM` 처리기가 있는 Node.js 서버를 두 방법으로 띄워 같은 실험을 했습니다.

```text
npm start      0.7초  종료 코드 1  curl: (52) Empty reply from server
node index.js  2.1초  종료 코드 0  ok
```

`npm start` 쪽 로그에는 앱이 찍어야 할 `SIGTERM 수신`이 없고 npm의 오류만 남았습니다.

```text
npm error command failed
npm error signal SIGTERM
npm error command sh -c node index.js
```

npm은 스크립트를 `sh -c`로 실행합니다. 이번 결과는 중간의 셸이 시그널로 먼저 끝나고, 앱은 정리할 기회 없이 컨테이너와 함께 사라진 모습과 일치합니다. 10초가 걸리지 않으니 종료 시간만 감시하면 놓칩니다. Node.js 공식 이미지의 권장 사항도 `CMD ["node","index.js"]`로 직접 실행하라고 안내합니다.

## 셸이 남아 있어야 할 때: trap과 wait

앱이 끝난 뒤 파일을 올리거나 등록을 해제해야 한다면 `exec`를 쓸 수 없습니다. 셸이 사라지면 뒷정리를 할 주체가 없기 때문입니다. 이때는 셸이 시그널을 받아 자식에게 넘겨야 합니다. 셸의 처리기 등록 명령이 `trap`입니다. 그런데 단순하게 쓰면 실패합니다.

```bash
#!/bin/bash
trap 'echo "정리 시작"; exit 0' TERM
sleep 300
```

```text
trap-fg       10.1초  종료 코드 137
```

로그에 `정리 시작`은 없었습니다. bash는 앞에서 실행 중인(foreground) 명령을 기다리는 동안 시그널을 받으면 **그 명령이 끝난 뒤에야** trap을 실행합니다. `sleep`이 300초이니 10초 안에 차례가 오지 않습니다. 그래서 앱을 백그라운드로 띄우고 `wait`로 기다립니다. `wait`는 trap이 걸린 시그널이 오면 바로 돌아옵니다.

```bash
#!/bin/bash
python app.py &
child=$!
trap 'kill -TERM "$child"' TERM
wait "$child"            # 시그널이 오면 128 넘는 값으로 바로 돌아온다
trap - TERM
wait "$child"            # 자식이 정리를 끝낼 때까지 다시 기다림
rc=$?
echo "뒷정리 실행, 앱 종료 코드 $rc"
exit "$rc"
```

```text
[pid 8] SIGTERM 수신, 새 연결 중단
[pid 8] 요청 처리 완료
[pid 8] 정리 끝, 종료
뒷정리 실행, 앱 종료 코드 0
```

`wait`를 두 번 쓰는 것이 핵심입니다. 첫 번째는 시그널 때문에 중간에 돌아오므로, 한 번만 쓰면 앱이 정리하는 도중에 스크립트가 끝나고 1번이 사라져 앱도 함께 죽습니다. 앱이 시그널 없이 스스로 끝난 경우도 시험했는데, 두 번째 `wait`가 앱의 종료 코드(3)를 그대로 돌려줬습니다. 이 스크립트는 bash 기준이고 `SIGTERM`만 다룹니다. 뒷정리가 꼭 필요하지 않다면 `exec` 한 줄이 훨씬 낫습니다.

## `--init`과 tini가 해결하는 것과 못 하는 것

`docker run --init`은 작은 init 프로그램을 1번으로 세웁니다. 도커에 포함된 tini이고, 하는 일은 두 가지입니다. 받은 시그널을 자식에게 전달하고, 좀비를 거둡니다.

### 좀비가 쌓이는 모습

앞서 기반 기술에서 본 고아 프로세스를 일부러 만들었습니다. 셸이 `sleep`을 백그라운드로 띄우고 먼저 끝나면, `sleep`은 고아가 되어 1번에게 맡겨집니다. 이것을 30번 반복하고 `/proc`에서 좀비를 셌습니다.

```python
# zombie.py의 핵심 부분
for i in range(n):
    subprocess.run(["sh", "-c", "sleep 0.1 &"], check=True)
    made += 1
    time.sleep(0.05)
time.sleep(1)
z = [p for p in os.listdir("/proc")
     if p.isdigit() and " Z " in open(f"/proc/{p}/stat").read()]
```

```text
기본                         PID 1=python, 손자 30개, 좀비 30개
--init                       PID 1=docker-init, 손자 30개, 좀비 0개
--pids-limit 20              sh: 0: Cannot fork
                             PID 1=python, 손자 18개, 좀비 18개
--pids-limit 20 --init       PID 1=docker-init, 손자 30개, 좀비 0개
```

파이썬은 자기가 만들지 않은 자식을 거둘 생각이 없으니 30개가 전부 남았습니다. 좀비는 메모리를 거의 쓰지 않지만 PID 자리를 차지합니다. 프로세스 수를 20개로 제한한 셋째 실험에서는 새 프로세스를 만들지 못하게 됐습니다. 헬스체크나 이미지 변환처럼 외부 명령을 자주 부르는 서비스가 며칠 뒤 `Cannot fork`로 멈춘다면 의심할 만합니다.

이 환경의 `docker top`에는 좀비가 보이지 않았습니다. 호스트에서 부모 PID로 찾으니 나왔습니다.

```bash
ps -o pid,ppid,stat,comm --ppid "$(docker inspect -f '{% raw %}{{.State.Pid}}{% endraw %}' 컨테이너이름)"
```

```text
  PID  PPID STAT COMMAND
26268 26249 Z    sleep
26270 26249 Z    sleep
26272 26249 Z    sleep
```

### 셸이 끼어 있으면 init도 소용없다

tini는 기본적으로 **바로 아래 자식에게만** 시그널을 전달합니다. 처리기 있는 앱을 `exec` 없는 스크립트로 띄우고 `--init`을 붙이면 0.2초 만에 143으로 끝나고, 요청은 끊깁니다. 셸은 이제 1번이 아니라서 `SIGTERM`에 바로 죽고, tini는 자식이 끝났으니 종료하고, 1번이 사라져 앱은 강제로 죽습니다.

프로세스 그룹 전체에 보내는 tini의 `-g` 기능(환경 변수 `TINI_KILL_PROCESS_GROUP`)도 시험했습니다.

```text
[pid 8] 시작
[pid 8] SIGTERM 수신, 새 연결 중단
```

앱이 시그널을 받기는 했지만 `요청 처리 완료`가 없습니다. 셸이 먼저 죽어 컨테이너가 끝났기 때문입니다. 시그널 전달과 **정리가 끝날 때까지 기다리는 것**은 다른 문제입니다. 셸 문제는 `exec`로 푸는 것이 맞습니다.

| 문제 | exec 형식 또는 `exec` | `--init`(tini) | 앱의 처리기 |
|---|---|---|---|
| 셸이 시그널을 가로막음 | 해결 | 빨리 죽지만 앱은 정리 못 함 | 해결 못 함 |
| 처리기 없는 앱이 10초를 채움 | 해결 못 함 | 해결(즉시 종료) | 해결 |
| 진행 중인 요청 보호 | 전제 조건 | 해결 못 함 | 해결 |
| 좀비 누적 | 해결 못 함 | 해결 | 직접 거둬야 함 |

## 종료 신호가 SIGTERM이 아닌 프로그램: STOPSIGNAL

모든 프로그램이 `SIGTERM`을 정상 종료로 해석하지는 않습니다. nginx에서는 `SIGTERM`이 빠른 종료이고, 진행 중인 요청을 마치는 정상 종료는 `SIGQUIT`입니다. 그래서 공식 이미지는 Dockerfile에 `STOPSIGNAL SIGQUIT`을 적어 두었습니다. 80,000바이트 파일을 일부러 느리게 내려받는 중에 멈춰 보고, 시그널만 바꿔 비교했습니다. `limit_rate`는 연결당 전송 속도를 제한하는 nginx 설정입니다.

```nginx
server { listen 8000; location / { limit_rate 20k; root /data; } }
```

```bash
# 포트(-p)와 설정·데이터 마운트(-v) 옵션은 생략
docker run -d --name ngquit nginx:1.28                            # 이미지 기본값 SIGQUIT
docker run -d --name ngterm --stop-signal=SIGTERM nginx:1.28      # 강제로 SIGTERM
```

```text
ngquit 받은 바이트 80000 / 80000
ngterm 받은 바이트 40960 / 80000
curl: (18) transfer closed with 39040 bytes remaining to read
```

둘 다 종료 코드는 0이었습니다. **종료 코드 0이 요청을 지켰다는 뜻은 아닙니다.** nginx 이미지를 바탕으로 직접 만든 이미지라면 `docker image inspect`로 이 값이 유지되는지 확인하세요. 배포판 패키지로 nginx를 설치한 이미지에는 직접 적어야 합니다.

코드를 고칠 수 없는 파이썬 프로그램에도 쓸 수 있습니다. 파이썬은 `SIGINT`(Ctrl+C)용 처리기를 기본으로 등록하므로, `--stop-signal=SIGINT`로 띄우면 처리기 없는 앱도 0.1초 만에 끝났습니다(종료 코드 130). 다만 `KeyboardInterrupt` 예외로 멈추는 것이라 그 예외를 정리에 쓰는 프로그램인지 확인해야 합니다.

## 실행 중인 컨테이너 진단하기

멈춰 보지 않고도 결과를 예상할 수 있습니다. 리눅스는 `/proc/<PID>/status`의 `SigCgt`에 처리기가 등록된 시그널을 16진수 비트로 보여 줍니다. n번 시그널은 오른쪽에서 n번째 비트입니다.

```text
처리기 없음: SigCgt: 0000000000000002     (2번 SIGINT만)
처리기 있음: SigCgt: 0000000000004002     (2번 SIGINT, 15번 SIGTERM)
```

이 값을 컨테이너마다 읽어 주는 스크립트입니다. 도커가 설치된 리눅스 호스트에서 root로 실행합니다.

{% raw %}
```bash
#!/bin/bash
# sigcheck.sh: 실행 중인 컨테이너의 PID 1이 종료 시그널을 처리하도록 등록했는지 확인
for c in $(docker ps --format '{{.Names}}'); do
  pid=$(docker inspect -f '{{.State.Pid}}' "$c")
  sig=$(docker inspect -f '{{.Config.StopSignal}}' "$c"); sig=${sig:-SIGTERM}
  num=$(kill -l "${sig#SIG}")
  mask=$(awk '/^SigCgt/{print $2}' "/proc/$pid/status")
  comm=$(cat "/proc/$pid/comm")
  if [[ $comm == docker-init || $comm == tini ]]; then r="init이 자식에게 전달 (자식 확인 필요)"
  elif (( (0x$mask >> (num - 1)) & 1 )); then r="처리기 있음"; else r="처리기 없음, 강제 종료 예상"; fi
  printf '%-10s %-8s %-28s %s\n' "$c" "$sig" "$(tr '\0' ' ' < /proc/$pid/cmdline | cut -c1-28)" "$r"
done
```
{% endraw %}

```text
node-plain SIGTERM  node /a/plain.js             처리기 있음
web        SIGQUIT  nginx: master process nginx  처리기 있음
api-init   SIGTERM  /sbin/docker-init -- python  init이 자식에게 전달 (자식 확인 필요)
api-sh     SIGTERM  /bin/sh ./entry-noexec.sh    처리기 없음, 강제 종료 예상
api-bad    SIGTERM  python app.py                처리기 없음, 강제 종료 예상
api-good   SIGTERM  python app.py                처리기 있음
```

"처리기 없음"은 믿을 만하지만 "처리기 있음"은 확정이 아닙니다. 첫 줄의 `node-plain`은 앱 코드에 처리기가 전혀 없는데도 있다고 나왔고, 실제로 멈추니 10.1초에 137로 끝났습니다. Node.js 런타임이 내부용으로 등록한 처리기가 잡힌 것으로 보입니다. 이 스크립트는 의심 대상을 추리는 데 쓰고, 확인은 테스트 환경에서 직접 멈춰 보세요.

### 이미 죽은 컨테이너의 137 구분하기

일부러 메모리를 64MB로 제한하고 300MB를 할당한 컨테이너와, 10초를 채운 컨테이너를 나란히 조회했습니다.

```bash
docker inspect -f '{% raw %}{{.State.ExitCode}} OOMKilled={{.State.OOMKilled}}{% endraw %}' oom1 noexec
```

```text
137 OOMKilled=true
137 OOMKilled=false
```

`false`라면 `docker events`로 순서를 봅니다. 다음은 `noexec` 컨테이너에서 종료 관련 줄만 남긴 것입니다.

```text
1798845134 kill signal=15
1798845144 kill signal=9
1798845144 die exit=137
```

15번과 9번의 간격이 정확히 10초입니다. 이 모양이면 유예 시간 초과가 확실합니다. 15번 없이 9번만 있다면 누군가 `docker kill`을 실행한 경우를 의심합니다. 실제로 `docker kill`을 실행하니 `signal=9` 한 줄만 남았습니다.

| 종료 코드 | 뜻 | 먼저 확인할 것 |
|---|---|---|
| 0 | 스스로 정상 종료 | 요청까지 지켰는지는 로그로 확인 |
| 130 | `SIGINT`로 종료 | Ctrl+C 또는 `STOPSIGNAL` 설정 |
| 137 | `SIGKILL`로 종료 | `OOMKilled`, 15번과 9번의 간격 |
| 143 | `SIGTERM`의 기본 동작으로 종료 | 정리 코드가 실행됐는지 |

## 유예 시간 정하기: Docker, Compose, Kubernetes

시그널이 앱에 닿는 것을 확인한 뒤에 시간을 조정합니다. 순서를 바꾸면 10초 걸리던 강제 종료가 60초 걸리는 강제 종료가 될 뿐입니다. 기준은 **가장 오래 걸리는 정상 요청 + 연결 정리 시간 + 여유**입니다.

| 환경 | 기본값 | 바꾸는 곳 |
|---|---|---|
| Docker | 10초(리눅스) | `docker stop -t 30`, `docker run --stop-timeout 30` |
| Docker Compose | 10초 | 서비스의 `stop_grace_period: 30s` |
| Kubernetes | 30초 | Pod의 `terminationGracePeriodSeconds` |

`-t`에 `-1`을 주면 무한정 기다립니다. 처리기가 고장 난 앱이라면 배포가 영원히 멈출 수 있으니 자동화에는 쓰지 않는 편이 낫습니다. Compose 설정은 다음과 같이 적고 실제로 띄워 확인했습니다. `api`는 0, 처리기 없는 `worker`는 143으로 끝났습니다.

```yaml
services:
  api:
    image: lab:exec
    environment:
      HANDLE_TERM: "1"
    stop_grace_period: 20s
  worker:
    image: lab:exec
    init: true
```

### 종료를 시작한 뒤에도 요청은 들어온다

처리기를 완벽하게 만들어도 남는 문제가 있습니다. 종료가 시작된 직후 새 요청을 보내 봤습니다.

```text
기존 요청: order saved
새 요청:   curl: (56) Recv failure: Connection reset by peer
```

앱은 약속대로 새 연결을 받지 않았고, 그 사실을 모르는 클라이언트는 오류를 받았습니다. 앞단의 로드 밸런서가 **먼저** 이 서버를 목록에서 빼야 합니다. Kubernetes에서는 Pod를 목록에서 빼는 작업과 컨테이너를 종료하는 작업이 동시에 시작되므로 이 틈이 생길 수 있습니다. 그래서 `SIGTERM` 전에 잠깐 기다리는 `preStop` 훅을 둡니다.

```yaml
# 공식 문서 기반 예시, 직접 실행하지 않음
spec:
  terminationGracePeriodSeconds: 45
  containers:
    - name: api
      image: example/api:1.0
      lifecycle:
        preStop:
          sleep:
            seconds: 5
```

`preStop`이 끝나야 `SIGTERM`이 갑니다. 그리고 유예 시간은 `preStop`과 앱 종료를 **합친** 시간에 적용됩니다. 위 설정이면 앱에 남는 시간은 45초가 아니라 40초입니다. 5초라는 값은 예시이며, 로드 밸런서가 목록을 갱신하는 데 걸리는 시간을 재서 정해야 합니다.

대부분의 컨테이너 런타임은 이미지의 `STOPSIGNAL`을 따릅니다. Pod 설정에서 덮어쓰는 `lifecycle.stopSignal`도 있지만, 공식 문서 기준으로 1.33에서 알파로 들어와 1.38부터 베타로 기본 활성화된 기능이라 클러스터 버전을 확인해야 합니다.

## 업무 예시: 배포할 때마다 요청이 몇 건씩 실패한다

주문 API를 배포할 때마다 502가 몇 건씩 나는 상황을 가정해 보겠습니다. 실제 사건이 아니라 위 실험을 조합한 예시입니다.

1. **1번을 확인합니다.** `docker exec api cat /proc/1/cmdline | tr '\0' ' '`을 실행하니 `/bin/sh ./start.sh`가 나옵니다. 스크립트 마지막 줄이 `python app.py`입니다.
2. **기록을 봅니다.** 이전 컨테이너의 종료 코드는 137, `OOMKilled`는 `false`, 15번과 9번의 간격은 10초입니다. 메모리를 늘릴 문제가 아닙니다.
3. **전달 경로를 고칩니다.** 마지막 줄을 `exec python app.py`로 바꿉니다. 처리기가 없던 앱이라 여전히 10초가 걸립니다. 여기서 "효과가 없다"며 되돌리기 쉽지만, 원인 두 개 중 하나를 고친 것입니다.
4. **처리기를 넣습니다.** 이제 진행 중인 요청을 마치고 0으로 끝납니다.
5. **유예 시간을 맞춥니다.** 가장 긴 정상 요청이 12초라면 기본 10초로는 부족합니다. 20초로 늘립니다.
6. **남은 오류를 봅니다.** 종료 직후 들어온 새 요청만 실패한다면 앱이 아니라 로드 밸런서에서 빼는 순서를 고칠 차례입니다.

고친 상태를 유지하려면 배포 전 검사에 넣으세요. 요청을 하나 보내 놓고 컨테이너를 멈춘 뒤, 응답을 받았는지와 종료 코드가 0인지를 함께 확인하면 됩니다. 종료 시간만 검사하면 `npm start`나 `--init` 같은 "빠르지만 끊기는" 구성을 통과시킵니다.

## 한계와 적용 기준 Q&A

### Q. 정상 종료를 만들면 데이터 유실 걱정은 없나요?

아닙니다. 전원이 꺼지거나 메모리 부족으로 죽으면 `SIGTERM`은 오지 않습니다. 정상 종료는 계획된 종료의 피해를 줄이는 장치입니다. 중요한 데이터는 트랜잭션, 재시도해도 안전한 처리(멱등성), 작업 큐의 확인 응답으로 지키고, 처리기에만 저장을 맡기지 마세요.

### Q. 143은 실패로 봐야 하나요?

상황에 따라 다릅니다. 앞서 기반 기술에서 본 대로 143은 `SIGTERM`으로 끝났다는 사실만 말합니다. tini 문서는 Java 앱이 `SIGTERM`을 받은 뒤 143으로 끝나는 경우를 예로 들며, `-e 143`으로 이 값을 0으로 바꾸는 방법을 안내합니다. 정리 로그가 남았다면 정상으로 보고, 로그 없이 143만 있다면 처리기가 실행되지 않은 것입니다.

### Q. `--init`은 언제 쓰나요?

앱이 외부 명령이나 자식 프로세스를 만들 때, 그리고 잃을 것이 없는 일회성 도구를 빨리 끄고 싶을 때 씁니다. 프로세스 하나로 도는 서버에 처리기가 있다면 꼭 필요하지는 않습니다. 이미지 사용자가 옵션을 빠뜨릴 수 있는 환경이라면 이미지 안에 tini를 넣고 `ENTRYPOINT ["/usr/bin/tini", "--"]`로 고정하는 방법이 있습니다. 경로는 설치 방법마다 다릅니다.

### Q. 오래 걸리는 배치 작업도 유예 시간을 길게 주면 되나요?

한 시간짜리 작업에 한 시간의 유예를 주면 배포와 서버 점검이 그만큼 막힙니다. 작업을 작은 단위로 나누고, `SIGTERM`을 받으면 지금 단위까지만 끝낸 뒤 위치를 저장하고 나가는 편이 낫습니다. 파이썬에서는 주의할 점이 더 있습니다. 처리기는 메인 스레드에서만 실행되고, C로 구현된 긴 계산이 도는 중에는 그 계산이 끝나야 불립니다.

### Q. 컨테이너에 여러 프로세스를 넣어도 되나요?

가능하지만 종료 순서와 시그널 전달을 직접 책임져야 합니다. 가능하면 컨테이너를 나누고, 꼭 묶어야 한다면 셸 스크립트보다 프로세스 관리 도구를 쓰는 편이 안전합니다. Kubernetes에서 `shareProcessNamespace`를 켜면 앱이 1번이 아니게 되므로, 1번에 시그널을 보내는 스크립트가 있다면 함께 고쳐야 합니다.

### Q. 이 글의 결과는 어디까지 믿어도 되나요?

1번에서 시그널이 버려지는 규칙과 유예 시간의 기본값은 공식 문서와 실행 결과가 일치합니다. 반면 셸이 복제를 생략하는지, npm이 시그널을 어떻게 다루는지는 버전에 따라 달라질 수 있습니다. 여러분의 이미지에서 1번을 확인하고 요청을 보내 둔 채 한 번 멈춰 보는 것이 가장 정확합니다.

<h3 class="references-heading">참고 자료</h3>

- [docker container stop 문서](https://docs.docker.com/reference/cli/docker/container/stop/): `SIGTERM` 뒤 `SIGKILL`, 기본 10초와 `-1`의 의미
- [docker container run 문서](https://docs.docker.com/reference/cli/docker/container/run/): `--init`, `--stop-signal`, `--stop-timeout`
- [Dockerfile reference](https://docs.docker.com/reference/dockerfile/): exec 형식과 shell 형식, `ENTRYPOINT`와 `CMD`의 조합, `STOPSIGNAL`
- [Docker Compose FAQ](https://docs.docker.com/compose/support-and-feedback/faq/): 서비스를 멈추는 데 10초가 걸리는 이유
- [Compose Specification](https://raw.githubusercontent.com/compose-spec/compose-spec/main/spec.md): `init`, `stop_grace_period`, `stop_signal`
- [pid_namespaces(7) 매뉴얼](https://man7.org/linux/man-pages/man7/pid_namespaces.7.html): 1번이 받는 시그널의 규칙, 고아 프로세스 입양, 1번 종료 시 동작
- [signal(7) 매뉴얼](https://man7.org/linux/man-pages/man7/signal.7.html): 기본 동작과 처리기, 막을 수 없는 시그널
- [waitpid(2) 매뉴얼](https://man7.org/linux/man-pages/man2/waitpid.2.html): 좀비가 생기고 사라지는 조건
- [proc_pid_status(5) 매뉴얼](https://man7.org/linux/man-pages/man5/proc_pid_status.5.html): `SigCgt`의 의미
- [bash(1) 매뉴얼](https://man7.org/linux/man-pages/man1/bash.1.html): trap이 미뤄지는 조건과 `wait`의 동작, 128 + n
- [tini README](https://raw.githubusercontent.com/krallin/tini/master/README.md): 시그널 전달, 좀비 회수, `-g`와 `-e` 옵션
- [Node.js 도커 이미지 권장 사항](https://raw.githubusercontent.com/nodejs/docker-node/main/docs/BestPractices.md): PID 1과 `npm start`를 피하는 이유
- [nginx 공식 문서: Controlling nginx](https://nginx.org/en/docs/control.html): `TERM`과 `QUIT`의 차이
- [nginx 공식 이미지 Dockerfile](https://raw.githubusercontent.com/nginx/docker-nginx/master/stable/debian/Dockerfile): `STOPSIGNAL SIGQUIT`
- [Python signal 문서](https://docs.python.org/3/library/signal.html)와 [socketserver 문서](https://docs.python.org/3/library/socketserver.html): 처리기 실행 시점, `shutdown()`의 교착 조건
- [Kubernetes: Termination of Pods](https://kubernetes.io/docs/concepts/workloads/pods/pod-termination/): 종료 순서, 기본 30초, `stopSignal`
- [Kubernetes: Container Lifecycle Hooks](https://kubernetes.io/docs/concepts/containers/container-lifecycle-hooks/): `preStop`과 유예 시간의 관계
- [Kubernetes: Share Process Namespace](https://kubernetes.io/docs/tasks/configure-pod-container/share-process-namespace/): 컨테이너가 1번이 아니게 되는 경우
