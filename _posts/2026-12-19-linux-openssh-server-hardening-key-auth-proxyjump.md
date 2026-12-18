---
layout: post
title: "리눅스 OpenSSH 서버 보안 설정 입문: 키 인증·sshd_config 우선순위·ProxyJump 점프 호스트를 잠기지 않고 안전하게 적용하는 법"
categories: [Infrastructure]
tags: [infrastructure, linux, openssh, sshd, sshd-config, public-key-authentication, proxyjump, bastion, hardening, troubleshooting]
description: "공개키·호스트 키·포트·파일 권한 같은 기반 개념에서 출발해 SSH 연결과 인증이 이루어지는 순서, 키 인증 실습, sshd_config 핵심 항목과 먼저 읽힌 값이 이기는 규칙, sshd -t와 sshd -T 검증, ProxyJump 점프 호스트, 잠금 사고를 막는 변경 절차와 한계까지 정리합니다."
---

## 먼저 답하기

이 글은 "서버를 만들고 SSH로 접속은 하는데, 비밀번호 로그인을 막으라는 보안 점검 지적을 받았다. 막았다가 나까지 못 들어가면 어떡하지?"라는 걱정에서 출발합니다. 리눅스 서버 운영의 첫 관문인 OpenSSH 서버(sshd)의 설정을 취업 준비생과 처음 맡는 현업자가 "이유를 이해하고, 잠기지 않게" 바꿀 수 있도록 정리했습니다. 본문의 스크립트(설정 점검기, 우선순위 흉내 내기)는 이 글을 쓰는 환경에서 직접 실행해 출력을 얻었습니다. 다만 이 환경에는 OpenSSH 패키지를 설치할 수 없어서, `sshd`나 `ssh` 명령을 실제로 실행해 얻은 출력은 없습니다. 그래서 명령 출력 중 sshd·ssh가 만드는 것은 공식 man 페이지가 설명하는 형식을 바탕으로 한 **형식 예시**이며 호스트 이름, 사용자, 시각, 지문은 전부 가상입니다. 직접 운영해 본 장애 경험이나 공격 통계는 쓰지 않았습니다.

### Q. SSH 서버 보안에서 가장 먼저 할 일은 무엇인가요?

"누가 어떤 방법으로 로그인할 수 있게 둘 것인가"를 정하는 일입니다. 보통 비밀번호 대신 공개키 인증만 허용하고, root 계정의 직접 로그인은 막거나 제한하며, 접속 가능한 사용자를 목록으로 한정합니다. 이 세 가지만으로 인터넷에 열린 서버에 쏟아지는 비밀번호 추측 시도의 대부분이 의미를 잃습니다.

### Q. 설정을 바꾸다 나까지 못 들어가면 어떻게 하나요?

바꾸기 전에 기존 접속 창을 열어 둔 채로, 새 창에서 새 설정으로 로그인이 되는지 확인하는 순서를 지키면 됩니다. 이미 연결된 세션은 설정을 다시 읽어도 끊기지 않으므로, 새 설정이 잘못돼도 기존 창에서 되돌릴 수 있습니다. 이 절차와 설정 문법 검사(`sshd -t`)가 본문 「잠기지 않고 적용하는 변경 절차」의 핵심입니다.

### Q. 설정 파일에 분명히 `PasswordAuthentication no`라고 썼는데 왜 비밀번호 로그인이 되나요?

sshd_config는 같은 키워드가 여러 번 나오면 **먼저 읽힌 값**이 적용되고, 요즘 배포판은 설정 조각 폴더(`sshd_config.d/`)를 본문보다 먼저 포함시키기 때문입니다. 클라우드 이미지가 넣어 둔 조각 파일이 내 설정보다 앞서면 내 설정은 무시됩니다. 이 함정은 본문 「설정은 어느 파일의 어느 줄이 이기는가」에서 스크립트로 재현합니다.

### Q. 이 글의 설정을 그대로 복사해도 되나요?

권장하지 않습니다. 배포판과 OpenSSH 버전에 따라 기본값과 지원 옵션이 다릅니다. 이 글은 "무엇을 왜 바꾸는지"와 "적용 결과를 어떻게 확인하는지"를 익히는 용도이며, 실제 적용 전에는 사용하는 배포판의 `man sshd_config`와 `sshd -T` 출력으로 확인해야 합니다.

## 먼저 알아둘 기반 기술

이 절은 본문 「SSH 연결이 성립하는 순서」, 「키 인증 실습: 키 쌍 만들기와 authorized_keys」, 「sshd_config 핵심 항목」, 「설정은 어느 파일의 어느 줄이 이기는가」, 「잠기지 않고 적용하는 변경 절차」, 「ProxyJump와 점프 호스트」를 읽기 위한 사전 지식을 아래에서 위로 쌓은 것입니다. 뒤 소절은 앞 소절의 개념을 이용하므로 순서대로 읽는 것을 권합니다.

### TCP 포트와 데몬: 서버에서 문을 지키는 프로그램

TCP(Transmission Control Protocol)는 두 컴퓨터가 믿을 수 있게 데이터를 주고받는 통신 규칙이고, 포트(port)는 한 컴퓨터 안에서 서비스를 구분하는 번호입니다. 건물 주소가 IP, 호실 번호가 포트라고 보면 됩니다. SSH는 관례적으로 22번 포트를 쓰고, 서버에서 이 포트를 지키며 접속 요청을 기다리는 프로그램이 sshd입니다. 서버에서 계속 떠 있는 이런 프로그램을 데몬(daemon)이라고 합니다. 리눅스에서는 보통 systemd가 데몬을 시작·중지·재적용합니다.

이 개념이 필요한 이유는 "SSH 접속이 안 된다"가 포트가 막힌 것인지, 데몬이 죽은 것인지, 인증이 거절된 것인지에 따라 해결책이 완전히 다르기 때문입니다. 이 개념은 아래 「SSH 연결이 성립하는 순서」에서 첫 단계인 연결을 설명할 때, 그리고 「잠기지 않고 적용하는 변경 절차」에서 설정을 다시 읽히는 방법(reload)을 설명할 때 쓰입니다.

### 공개키 암호와 디지털 서명: 자물쇠는 나눠 주고 열쇠는 내가 갖는다

공개키 암호(public-key cryptography)는 한 쌍의 키를 쓰는 방식입니다. 개인키(private key)는 나만 가지고, 공개키(public key)는 아무에게나 줘도 됩니다. 개인키로 만든 서명(signature)은 짝이 되는 공개키로만 검증되므로, 서버는 "이 서명을 만든 사람이 이 공개키의 주인"이라는 점을 확인할 수 있습니다. 비유하자면 서버에 내 자물쇠(공개키)를 걸어 두고, 접속할 때 내 열쇠(개인키)를 가졌다는 것을 보여 주는 방식인데, 실제로는 열쇠 자체를 보내지 않고 "서버가 낸 문제에 열쇠로만 만들 수 있는 답(서명)"을 보냅니다. 그래서 중간에서 통신을 엿봐도 개인키는 새지 않습니다.

비밀번호와 비교하면 차이가 분명합니다. 비밀번호는 서버가 받는 순간 그 값을 알게 되고, 짧으면 반복 시도로 맞출 수 있습니다. 공개키 인증은 서버가 비밀 값을 전혀 모르는 상태에서 검증하며, 키 길이가 충분해 추측으로는 사실상 맞출 수 없습니다. 이 개념은 아래 「키 인증 실습: 키 쌍 만들기와 authorized_keys」에서 키를 만들고 등록하는 과정에서, 그리고 「sshd_config 핵심 항목」에서 비밀번호 인증을 끄는 근거로 쓰입니다.

### 호스트 키와 신뢰: 서버가 진짜인지 확인하는 장치

공개키 인증은 사용자가 서버에게 자신을 증명하는 방향이었다면, 반대 방향도 필요합니다. 서버도 자신의 키 쌍(호스트 키, host key)을 가지고 있어서 접속한 클라이언트에게 "내 공개키는 이것"이라고 보여 줍니다. 처음 접속하는 서버라면 "이 지문(fingerprint, 공개키의 짧은 요약값)의 서버를 믿겠습니까?"라는 질문이 나오고, 승인하면 클라이언트의 `~/.ssh/known_hosts` 파일에 기록됩니다. 이후 같은 이름의 서버가 다른 지문을 내밀면 경고가 뜹니다. 가짜 서버가 중간에서 가로채는 공격(중간자 공격)을 알아채게 해 주는 장치입니다. 다만 맨 처음 승인할 때는 사용자가 판단해야 하므로, 이 방식을 첫 사용 시 신뢰(TOFU, Trust On First Use)라고 부릅니다.

이 개념이 필요한 이유는 "REMOTE HOST IDENTIFICATION HAS CHANGED" 경고를 만났을 때 무조건 known_hosts의 줄을 지우고 넘어가는 습관이 위험하다는 것을 이해하기 위해서입니다. 이 개념은 아래 「SSH 연결이 성립하는 순서」에서 호스트 키 확인 단계로, 그리고 「ProxyJump와 점프 호스트」에서 두 구간의 호스트 키를 각각 확인하는 이야기로 이어집니다.

### 리눅스 사용자와 파일 권한: 키 파일이 "내 것만" 읽혀야 하는 이유

리눅스의 모든 파일에는 소유자와 권한이 있습니다. `chmod 600`은 소유자만 읽고 쓰기, `chmod 700`은 소유자만 읽고 쓰고 실행(디렉터리면 진입)하는 설정입니다. `ls -l`에서 `-rw-------`로 보이는 것이 600입니다. 사용자마다 홈 디렉터리(`/home/사용자`)가 있고, SSH 관련 파일은 그 안의 `~/.ssh/`에 둡니다. 서버에 등록된 공개키 목록은 `~/.ssh/authorized_keys`이고, 클라이언트의 개인키는 `~/.ssh/id_ed25519` 같은 이름으로 둡니다.

이 개념이 필요한 이유는 SSH가 권한이 느슨한 파일을 일부러 거부하기 때문입니다. 개인키 파일이 다른 사용자도 읽을 수 있으면 클라이언트가 사용을 거부하고, 서버는 기본 설정(`StrictModes yes`)에서 홈 디렉터리나 `.ssh`의 권한이 너무 열려 있으면 공개키를 무시합니다. 이 개념은 아래 「키 인증 실습: 키 쌍 만들기와 authorized_keys」의 권한 점검과 「로그로 읽는 인증 실패」의 원인 분석에서 쓰입니다.

### SSH 프로토콜의 층: 전송, 인증, 연결

SSH(Secure Shell)는 RFC 4251~4254에 정의된 프로토콜로, 세 개의 층으로 나뉩니다. 전송 계층(transport layer)은 서버 인증(호스트 키)과 암호화 채널 수립을, 사용자 인증 계층은 공개키·비밀번호 같은 방법으로 사용자를 확인하는 일을, 연결 계층(connection layer)은 하나의 암호화된 연결 위에 셸, 파일 전송, 포트 전달 같은 여러 채널을 겹쳐 쓰는 일을 맡습니다. 건물에 비유하면 정문 보안(전송), 출입증 확인(인증), 건물 안의 여러 사무실(채널)입니다.

이 층 구분을 알아야 하는 이유는 설정 항목이 각 층에 흩어져 있기 때문입니다. 허용 알고리즘과 호스트 키는 전송 계층, `PasswordAuthentication`이나 `AllowUsers`는 인증 계층, `AllowTcpForwarding`이나 `X11Forwarding`은 연결 계층의 기능을 켜고 끕니다. 이 개념은 아래 「SSH 연결이 성립하는 순서」에서 각 단계를 설명하고, 「ProxyJump와 점프 호스트」에서 한 연결 안에 다른 연결이 담기는 구조를 이해하는 바탕이 됩니다.

### 기반 개념 연결 지도

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
| --- | --- | --- |
| TCP 포트와 데몬 | SSH 연결이 성립하는 순서 | 첫 단계(연결)와 sshd 데몬의 역할 구분 |
| TCP 포트와 데몬 | 잠기지 않고 적용하는 변경 절차 | reload와 restart, 기존 세션 유지 |
| 공개키 암호와 디지털 서명 | 키 인증 실습: 키 쌍 만들기와 authorized_keys | 키 생성과 공개키 등록의 원리 |
| 공개키 암호와 디지털 서명 | sshd_config 핵심 항목 | 비밀번호 인증을 끄는 근거 |
| 호스트 키와 신뢰 | SSH 연결이 성립하는 순서 | 서버 확인 단계와 known_hosts |
| 호스트 키와 신뢰 | ProxyJump와 점프 호스트 | 두 구간 각각의 호스트 키 확인 |
| 리눅스 사용자와 파일 권한 | 키 인증 실습: 키 쌍 만들기와 authorized_keys | 600·700 권한과 StrictModes |
| 리눅스 사용자와 파일 권한 | 로그로 읽는 인증 실패 | 권한 문제로 키가 무시되는 원인 분석 |
| SSH 프로토콜의 층 | sshd_config 핵심 항목 | 항목이 어느 층의 기능을 통제하는지 분류 |
| SSH 프로토콜의 층 | ProxyJump와 점프 호스트 | 하나의 연결 위에 다른 연결을 담는 구조 |
| 호스트 키·공개키 | 설정은 어느 파일의 어느 줄이 이기는가 | 설정 파일 읽기 규칙 이해에 필요한 배경 |

## SSH 연결이 성립하는 순서

`ssh dev@server1`을 입력하고 셸 프롬프트가 나오기까지 일어나는 일을 순서대로 보면 설정 항목이 어디에 작용하는지 보입니다. 아래 순서는 RFC 4253·4252·4254와 OpenSSH 문서를 바탕으로 정리한 개념 흐름이며, 실제 패킷을 캡처해서 확인한 것이 아닙니다.

첫째, TCP 연결을 맺습니다. 클라이언트가 서버의 22번 포트로 접속하며, 이때 방화벽이나 보안 그룹이 막고 있으면 `Connection timed out`이 나옵니다. 앞서 기반 기술에서 본 대로 sshd가 포트를 열고 기다리고 있어야 하며, 데몬이 꺼져 있다면 `Connection refused`가 나옵니다. 둘째, 양쪽이 프로토콜 버전과 사용할 암호 알고리즘을 협상하고 키를 교환해 암호화 채널을 만듭니다. 이때 서버가 호스트 키로 자신을 증명하고, 클라이언트는 known_hosts와 대조합니다. 셋째, 사용자 인증이 이루어집니다. 서버가 허용하는 인증 방법 목록을 알려 주고, 클라이언트가 공개키로 서명하거나 비밀번호를 보내는 식으로 시도합니다. 실패한 횟수가 `MaxAuthTries`를 넘으면 연결이 끊깁니다. 넷째, 인증에 성공하면 연결 계층에서 채널을 열어 셸을 실행하거나 명령을 실행하거나 포트 전달을 만듭니다.

각 단계의 오류 메시지가 다르기 때문에 어디서 막혔는지를 구분하면 원인 범위가 크게 줄어듭니다. 아래는 증상별로 의심할 곳을 정리한 표입니다.

| 증상(클라이언트 메시지) | 막힌 단계 | 먼저 의심할 곳 |
| --- | --- | --- |
| `Connection timed out` | 1. TCP 연결 | 방화벽, 보안 그룹, 경로, 서버 다운 |
| `Connection refused` | 1. TCP 연결 | sshd 미기동, 포트 번호 불일치 |
| `REMOTE HOST IDENTIFICATION HAS CHANGED` | 2. 호스트 키 확인 | 서버 재설치, 호스트 키 변경, 중간자 가능성 |
| `no matching host key type found` 등 | 2. 알고리즘 협상 | 클라이언트·서버 지원 알고리즘 불일치 |
| `Permission denied (publickey)` | 3. 사용자 인증 | 공개키 미등록, 권한 문제, 허용 사용자 아님 |
| `Too many authentication failures` | 3. 사용자 인증 | 에이전트에 키가 많아 MaxAuthTries 초과 |

<figure class="article-figure"><img src="{{ '/assets/images/linux-ssh-proxyjump-auth-flow.svg' | relative_url }}" alt="클라이언트가 점프 호스트에 SSH로 접속해 호스트 키 확인과 공개키 인증을 거친 뒤 그 연결 안에서 내부 서버로 두 번째 SSH 세션을 만드는 흐름"><figcaption>점프 호스트를 거치는 SSH 접속과 인증 흐름. 번호는 연결, 호스트 키 제시, 서명 인증, 터널 안의 새 연결 순서입니다. 이미지 출처: 직접 제작</figcaption></figure>

그림은 아래 「ProxyJump와 점프 호스트」에서 다시 설명하지만, 지금은 "접속이 한 번의 사건이 아니라 연결→서버 확인→사용자 인증→채널의 단계로 이루어진다"는 점만 기억해 두세요. 설정을 바꿀 때 어느 단계를 건드리는지 의식하면 실수가 줄어듭니다.

## 키 인증 실습: 키 쌍 만들기와 authorized_keys

공개키 인증을 쓰려면 클라이언트에서 키 쌍을 만들고, 공개키를 서버의 `~/.ssh/authorized_keys`에 등록합니다. 아래는 일반적으로 쓰는 명령 순서입니다. 명령과 옵션은 OpenBSD의 `ssh-keygen` man 페이지 기준이며, 이 환경에는 OpenSSH가 없어 실행해 보지는 못했습니다. 따라서 출력은 형식 예시입니다.

```bash
# 클라이언트(내 PC)에서: Ed25519 키 쌍 생성. -a는 개인키 암호 보호용 KDF 반복 횟수
ssh-keygen -t ed25519 -a 100 -C "dev@example-laptop" -f ~/.ssh/id_ed25519

# 출력 예시(형식 예시, 지문은 가상)
# Your identification has been saved in /home/dev/.ssh/id_ed25519
# Your public key has been saved in /home/dev/.ssh/id_ed25519.pub
# The key fingerprint is:
# SHA256:Qx1...(생략) dev@example-laptop
```

Ed25519는 타원곡선 서명 방식으로 키가 짧고 서명 검증이 빠르며, 현재 OpenSSH가 권장하는 기본 선택지 중 하나입니다. 키를 만들 때 비밀번호(passphrase)를 지정하면 개인키 파일이 유출돼도 바로 쓸 수 없습니다. 이어서 공개키를 서버에 등록합니다.

```bash
# 방법 1: ssh-copy-id가 있으면 권한까지 맞춰서 등록해 준다
ssh-copy-id -i ~/.ssh/id_ed25519.pub dev@server1

# 방법 2: 수동 등록(이미 비밀번호로 접속된 서버 셸에서)
mkdir -p ~/.ssh && chmod 700 ~/.ssh
cat >> ~/.ssh/authorized_keys   # 공개키 한 줄을 붙여 넣고 Ctrl-D
chmod 600 ~/.ssh/authorized_keys

# 권한 확인(기반 기술에서 본 600·700)
ls -ld ~ ~/.ssh ~/.ssh/authorized_keys
```

```text
drwxr-x--- 5 dev dev 4096 Dec 19 10:00 /home/dev
drwx------ 2 dev dev 4096 Dec 19 10:01 /home/dev/.ssh
-rw------- 1 dev dev  101 Dec 19 10:01 /home/dev/.ssh/authorized_keys
```

여기서 앞서 기반 기술에서 본 권한 규칙이 그대로 쓰입니다. 홈 디렉터리가 다른 사용자에게 쓰기 가능(`drwxrwxrwx` 등)이거나 `.ssh`·`authorized_keys`가 그룹·타인에게 쓰기 가능하면, `StrictModes yes`인 sshd는 이 파일을 신뢰하지 않고 공개키를 건너뜁니다. 이때 클라이언트는 `Permission denied (publickey)`만 보게 되므로, 서버 쪽 로그에서 원인을 확인해야 합니다(아래 「로그로 읽는 인증 실패」).

`authorized_keys`의 한 줄에는 공개키 앞에 옵션을 붙여 그 키로 할 수 있는 일을 제한할 수 있습니다. 예를 들어 특정 주소에서만, 특정 명령만 허용하는 식입니다.

```text
# authorized_keys 한 줄 예시 (키 본문은 생략)
from="203.0.113.0/24",no-port-forwarding,no-agent-forwarding,no-X11-forwarding ssh-ed25519 AAAAC3...생략 dev@example-laptop
```

`from=` 옵션은 허용 출발지 주소를 제한하고, `no-*-forwarding`은 연결 계층의 전달 기능을 끕니다. 배포 자동화용 계정처럼 한 가지 일만 하는 키에 특히 유용합니다. 예제의 `203.0.113.0/24`는 문서 예시용으로 예약된 주소 대역입니다.

## sshd_config 핵심 항목

서버 쪽 설정 파일은 `/etc/ssh/sshd_config`이고 클라이언트 쪽은 `/etc/ssh/ssh_config`와 `~/.ssh/config`입니다. 둘을 혼동하지 않아야 합니다. 서버 설정에서 처음 점검할 항목을 앞서 기반 기술의 프로토콜 층에 맞춰 표로 정리했습니다. 기본값은 OpenSSH 버전과 배포판에 따라 다를 수 있으므로 "기본값" 칸은 일반적으로 알려진 값이고 확정이 필요하면 `sshd -T`로 확인해야 합니다.

| 항목 | 작용 층 | 무엇을 통제하나 | 권장 방향 |
| --- | --- | --- | --- |
| `PermitRootLogin` | 인증 | root 계정의 직접 로그인 | `no` 또는 `prohibit-password` |
| `PasswordAuthentication` | 인증 | 비밀번호 인증 허용 | 키 운영 후 `no` |
| `KbdInteractiveAuthentication` | 인증 | 키보드 대화형(PAM 등) 인증 | 비밀번호 대체 경로가 되므로 함께 확인 |
| `PubkeyAuthentication` | 인증 | 공개키 인증 허용 | `yes` |
| `AllowUsers` / `AllowGroups` | 인증 | 로그인 가능한 사용자·그룹 목록 | 필요한 계정만 명시 |
| `MaxAuthTries` | 인증 | 연결당 인증 시도 횟수 | 낮추되 에이전트 키 수 고려 |
| `LoginGraceTime` | 인증 | 로그인 완료까지 유예 시간 | 짧게 |
| `MaxStartups` | 전송/연결 | 인증 전 동시 연결 수 제한 | 과도한 연결 시도에 대한 완충 |
| `AllowTcpForwarding` | 연결 | 포트 전달(터널) 허용 | 필요 계정만 허용 |
| `X11Forwarding` | 연결 | 그래픽 화면 전달 | 서버라면 `no` |
| `ClientAliveInterval` / `ClientAliveCountMax` | 연결 | 유휴 연결 확인과 끊기 | 운영 정책에 맞춰 |

`PermitRootLogin`의 `prohibit-password`는 root가 비밀번호로는 로그인할 수 없지만 공개키로는 가능하다는 뜻이고, 현대 OpenSSH의 기본값으로 알려져 있습니다. root 접속이 아예 필요 없다면 `no`로 하고, 일반 사용자로 접속해 `sudo`로 권한을 올리는 방식이 누가 무엇을 했는지 로그에 남기기 쉽습니다. `KbdInteractiveAuthentication`은 옛 버전에서 `ChallengeResponseAuthentication`이라고 불리던 항목입니다. 비밀번호 인증을 `no`로 바꿔도 PAM을 통한 키보드 대화형 인증이 열려 있으면 사실상 비밀번호를 입력할 수 있는 경로가 남을 수 있어서 함께 확인합니다.

암호 알고리즘 목록(`Ciphers`, `KexAlgorithms`, `MACs`)을 손으로 지정하는 가이드도 있습니다. 하지만 목록을 직접 고정하면 새 알고리즘이 추가되거나 취약한 알고리즘이 빠지는 최신 OpenSSH의 기본 개선을 따라가지 못하는 부담이 생깁니다. 보안 점검 요구사항이 명시된 경우가 아니라면 먼저 서버와 클라이언트를 최신으로 유지해서 기본값을 신뢰하고, 지정이 필요하면 현재 지원 목록(`ssh -Q cipher` 등)을 확인한 뒤 점진적으로 좁히는 방식이 안전합니다.

아래는 이 항목들을 모은 설정 조각의 예입니다. 파일 이름은 사용자가 정하며, 이 이름의 의미는 다음 절의 우선순위 규칙에서 중요해집니다.

```text
# /etc/ssh/sshd_config.d/10-hardening.conf  (예시)
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
PubkeyAuthentication yes
AllowGroups ssh-users
MaxAuthTries 4
LoginGraceTime 30
X11Forwarding no
AllowTcpForwarding no
```

`AllowGroups ssh-users`처럼 그룹으로 제한하면 계정이 늘 때 설정 파일을 고치는 대신 그룹 소속만 관리하면 됩니다. 단, 이 항목이 설정되면 목록에 없는 모든 사용자는 올바른 키가 있어도 로그인할 수 없으므로, 적용 전에 내 계정이 그룹에 속해 있는지 `id` 명령으로 반드시 확인해야 합니다.

## 설정은 어느 파일의 어느 줄이 이기는가

여기서 흔한 함정이 나옵니다. `sshd_config`는 같은 키워드가 여러 번 나오면 **처음 읽힌 값**이 적용된다고 `man sshd_config`가 설명합니다(일반 프로그램처럼 "마지막 값이 이긴다"가 아닙니다). 또한 `Include /etc/ssh/sshd_config.d/*.conf` 지시자가 본문 앞부분에 있는 배포판이 많은데, 이 경우 조각 파일은 파일 이름의 사전순으로 읽히고 본문의 나머지보다 먼저 적용됩니다. 그래서 `50-cloud-init.conf`에 `PasswordAuthentication yes`가 있고 내가 `99-hardening.conf`에 `no`를 넣었다면 `50-...`이 먼저 읽혀 이깁니다. 이 규칙을 단순화해서 확인해 보려고 만든 스크립트와 실제 실행 출력입니다. 파일 이름과 내용은 가상입니다.

```python
# 키워드마다 "처음 읽힌 값"이 이긴다는 규칙을 흉내 낸다
files = [
 ("/etc/ssh/sshd_config.d/50-cloud-init.conf", ["PasswordAuthentication yes"]),
 ("/etc/ssh/sshd_config.d/99-hardening.conf",  ["PasswordAuthentication no", "PermitRootLogin no"]),
 ("/etc/ssh/sshd_config (Include 이후 본문)",   ["PasswordAuthentication yes", "PermitRootLogin prohibit-password"]),
]
eff = {}; src = {}
for name, lines in files:
    for l in lines:
        k, v = l.split(None, 1)
        if k.lower() not in eff:
            eff[k.lower()] = v; src[k.lower()] = name
for k in eff: print(f"{k} = {eff[k]}   <- {src[k]}")
```

```text
passwordauthentication = yes   <- /etc/ssh/sshd_config.d/50-cloud-init.conf
permitrootlogin = no   <- /etc/ssh/sshd_config.d/99-hardening.conf
```

결과가 보여 주듯 `99-hardening.conf`의 `PermitRootLogin no`는 먼저 정해진 값이 없어서 적용되었지만, `PasswordAuthentication`은 `50-cloud-init.conf`가 먼저라서 내가 넣은 `no`가 무시됩니다. 해결은 두 가지입니다. 내 조각 파일의 이름을 `00-`처럼 앞서도록 짓거나, 충돌하는 다른 조각을 찾아 정리하는 것입니다. 어느 쪽이든 최종 확인은 파일을 눈으로 읽는 것이 아니라 sshd가 계산한 **유효 설정**을 보는 것이어야 합니다. 이 계산 결과를 출력하는 명령이 `sshd -T`입니다.

`Match` 블록도 알아 두어야 합니다. `Match User deploy`처럼 조건을 걸고 그 아래 줄들은 조건에 맞는 접속에만 적용됩니다. 조건 블록은 다음 `Match`나 파일 끝까지 이어지므로, 전역 설정은 파일의 `Match` 앞에 모두 두는 것이 안전합니다.

```text
# 특정 그룹에게만 포트 전달을 허용하는 예 (전역은 no)
AllowTcpForwarding no
Match Group tunnel-users
    AllowTcpForwarding local
```

그리고 `sshd -T -C user=dev,host=server1,addr=203.0.113.10`처럼 접속 조건을 지정하면 그 사용자가 접속할 때 `Match`까지 반영된 유효 설정을 볼 수 있습니다. 아래 스크립트는 `sshd -T` 출력(소문자 키워드와 값이 한 줄씩 나오는 형식)을 받아 위험한 설정을 점검하는 단순 점검기이며, 샘플 입력은 일부러 약하게 만든 가상 출력입니다.

```python
import sys
RULES = [
 ("permitrootlogin", lambda v: v in ("no","prohibit-password"), "root 직접 로그인은 no 또는 prohibit-password"),
 ("passwordauthentication", lambda v: v=="no", "키 전용 운영이면 no"),
 ("permitemptypasswords", lambda v: v=="no", "빈 비밀번호 금지"),
 ("pubkeyauthentication", lambda v: v=="yes", "공개키 인증 사용"),
 ("maxauthtries", lambda v: int(v)<=4, "인증 시도 횟수는 4 이하 권장"),
 ("logingracetime", lambda v: int(v)<=60, "로그인 유예 시간은 60초 이하 권장"),
 ("x11forwarding", lambda v: v=="no", "서버에서 X11 전달이 필요 없으면 no"),
 ("allowtcpforwarding", lambda v: v in ("no","local"), "포트 전달은 필요한 계정만 허용"),
]
cfg = {}
for line in sys.stdin:
    p = line.split(None, 1)
    if len(p) == 2: cfg.setdefault(p[0], p[1].strip())
bad = 0
for k, ok, msg in RULES:
    v = cfg.get(k)
    if v is None: print(f"[SKIP] {k}: 출력에 없음"); continue
    good = ok(v); bad += not good
    print(f"[{'OK  ' if good else 'WARN'}] {k}={v}" + ("" if good else f"  -> {msg}"))
print("경고 수:", bad)
```

```text
[OK  ] permitrootlogin=prohibit-password
[WARN] passwordauthentication=yes  -> 키 전용 운영이면 no
[OK  ] permitemptypasswords=no
[OK  ] pubkeyauthentication=yes
[WARN] maxauthtries=6  -> 인증 시도 횟수는 4 이하 권장
[WARN] logingracetime=120  -> 로그인 유예 시간은 60초 이하 권장
[WARN] x11forwarding=yes  -> 서버에서 X11 전달이 필요 없으면 no
[WARN] allowtcpforwarding=yes  -> 포트 전달은 필요한 계정만 허용
경고 수: 5
```

실제 운영에서는 `sudo sshd -T | python3 lint.py`처럼 파이프로 연결해 쓰는 흐름을 생각하면 됩니다. 이 점검기의 기준값(4회, 60초)은 제가 예시로 정한 숫자이며 표준이 아니므로, 조직의 보안 기준에 맞게 바꿔 써야 합니다.

## 잠기지 않고 적용하는 변경 절차

SSH 설정 변경의 사고는 대부분 "문법이 틀렸거나, 내가 쓰려던 경로가 막혔는데 확인 없이 재시작해서 접속이 끊기는" 경우입니다. 아래 순서를 지키면 위험이 크게 줄어듭니다.

1. **기존 세션을 하나 열어 둡니다.** 이 창은 마지막 순간까지 닫지 않습니다. 이미 맺어진 SSH 연결은 sshd 설정을 다시 읽어도 끊어지지 않으므로 복구용 통로가 됩니다.
2. **설정 파일을 백업하고 수정합니다.** 조각 파일을 쓰면 되돌리기도 쉽습니다.
3. **문법을 검사합니다.** `sshd -t`는 설정 파일의 문법과 키 파일 접근 여부를 검사하고, 문제가 없으면 아무 출력 없이 종료 코드 0을 돌려줍니다.
4. **유효 설정을 확인합니다.** `sshd -T`로 내가 의도한 값이 실제로 적용되는지 위 점검기나 `grep`으로 봅니다.
5. **설정을 다시 읽힙니다.** `systemctl reload`로 다시 읽히면 기존 연결은 유지됩니다. 서비스 이름은 Debian·Ubuntu 계열이 `ssh`, RHEL 계열이 `sshd`인 경우가 많으니 배포판에서 확인합니다.
6. **새 창에서 접속을 시험합니다.** 기존 창은 열어 둔 채로 다른 터미널에서 새로 접속해 성공하는지 봅니다. 가능하면 비밀번호가 거절되는지, 허용되지 않은 사용자가 거절되는지도 확인합니다.
7. **실패하면 기존 창에서 되돌립니다.** 조각 파일을 지우거나 백업으로 복원하고 다시 reload합니다.

```bash
sudo cp -a /etc/ssh/sshd_config /etc/ssh/sshd_config.bak-$(date +%F)
sudo sshd -t && echo "문법 OK"          # 오류가 있으면 줄 번호와 함께 메시지가 나옴
sudo sshd -T | grep -Ei '^(passwordauthentication|permitrootlogin|allowgroups) '
sudo systemctl reload ssh                  # RHEL 계열은 sshd
# --- 이제 새 터미널에서 접속 시험. 기존 창은 닫지 말 것 ---
```

```text
문법 OK
passwordauthentication no
permitrootlogin no
allowgroups ssh-users
```

위 출력은 형식 예시입니다. 최근 일부 배포판(예: Ubuntu 22.10 이후)은 `ssh.socket`이라는 소켓 활성화 방식으로 sshd를 시작하기도 하며, 이런 환경에서는 포트 번호 같은 일부 설정을 소켓 유닛에서도 확인해야 할 수 있습니다. 이 부분은 배포판 문서를 확인하는 편이 정확합니다. 또 클라우드 서버라면 콘솔(시리얼 콘솔 등) 접근 수단이 있는지 미리 확인해 두는 것이 최후의 안전장치입니다. 앞서 기반 기술에서 본 대로 reload는 데몬을 죽이지 않고 설정만 다시 읽게 하므로, 단순 설정 변경에는 restart보다 reload가 적합합니다.

## 로그로 읽는 인증 실패

설정이 맞는데도 접속이 안 될 때 단서는 서버의 인증 로그에 있습니다. systemd 환경에서는 `journalctl`로 sshd 유닛의 로그를 보고, 오래된 배포판에서는 `/var/log/auth.log`나 `/var/log/secure`를 봅니다. sshd를 일시적으로 자세한 로그 수준(`LogLevel VERBOSE` 또는 `DEBUG`)으로 높이면 공개키 거절 이유가 더 구체적으로 나오며, 디버그 수준은 민감한 정보가 남을 수 있어 문제 확인 후 되돌려야 합니다. 클라이언트에서 `ssh -vvv`로 접속하면 어떤 키를 시도했는지 단계별로 볼 수 있습니다.

```bash
sudo journalctl -u ssh --since "10 min ago" | grep -E "Accepted|Failed|Invalid|refused|Authentication refused"
```

```text
Dec 19 10:05:11 server1 sshd[2210]: Accepted publickey for dev from 203.0.113.10 port 51422 ssh2: ED25519 SHA256:Qx1...
Dec 19 10:07:40 server1 sshd[2301]: Failed password for invalid user admin from 198.51.100.7 port 40210 ssh2
Dec 19 10:09:02 server1 sshd[2355]: Authentication refused: bad ownership or modes for directory /home/dev
```

세 줄 모두 형식 예시입니다. 첫 줄은 `Accepted publickey`로 정상 접속을 보여 줍니다. 둘째 줄의 `invalid user`는 서버에 존재하지 않는 계정 이름으로 시도했다는 뜻이고, 인터넷에 열린 서버에서는 흔하게 보이는 비밀번호 추측 시도의 모양입니다. 셋째 줄의 `bad ownership or modes for directory`가 앞서 기반 기술에서 본 권한 문제입니다. 이 메시지가 보이면 홈이나 `.ssh`의 권한을 고쳐야 하는데, 클라이언트 화면에는 이 이유가 나오지 않고 `Permission denied (publickey)`만 보인다는 점이 헷갈리는 포인트입니다.

반복되는 실패 시도를 일정 횟수 이후 자동으로 차단하는 도구(fail2ban 등)나 방화벽의 접속 빈도 제한은 보완책으로 쓰입니다. 하지만 비밀번호 인증을 끄고 키만 허용한 서버에서는 추측 시도가 성공할 가능성이 사실상 없으므로, 이런 도구의 역할은 로그 소음과 자원 소모를 줄이는 쪽에 가깝습니다. 어느 도구를 쓸지는 조직 표준을 따르는 것이 좋고, 이 글에서는 설정하지 않았습니다.

## ProxyJump와 점프 호스트

내부 서버를 인터넷에 직접 열지 않고, 외부에서 접근 가능한 한두 대의 서버(점프 호스트, 배스천 호스트)만 열어 둔 뒤 그 서버를 거쳐 내부 서버로 들어가는 구성이 흔합니다. OpenSSH 7.3부터 `ProxyJump` 옵션(명령줄에서는 `-J`)이 이를 간단히 만들어 줍니다. 위 그림에서 보듯 첫 번째 SSH 연결(PC → 점프 호스트) 안에 두 번째 SSH 연결(PC → 내부 서버)을 담는 구조입니다. 연결 계층의 포트 전달 기능이 이 구조의 재료이고, 앞서 기반 기술에서 본 프로토콜 층 구분이 그대로 적용됩니다.

```text
# ~/.ssh/config (클라이언트)
Host jump
    HostName jump.example.com
    User dev
    IdentityFile ~/.ssh/id_ed25519
    IdentitiesOnly yes

Host app-*
    User dev
    ProxyJump jump
    IdentityFile ~/.ssh/id_ed25519
    IdentitiesOnly yes
    ServerAliveInterval 30
```

```bash
ssh app-01                       # 위 설정으로 jump를 거쳐 app-01에 접속
ssh -J dev@jump.example.com dev@10.0.1.21   # 설정 없이 한 줄로
```

예전에는 점프 호스트에 로그인한 뒤 거기서 다시 `ssh`를 실행하거나 `ssh-agent` 전달(`ForwardAgent`)로 키를 빌려 쓰는 방식도 썼는데, 에이전트 전달은 점프 호스트의 관리자 권한을 가진 사람이 내 에이전트 소켓을 악용할 수 있다는 위험이 알려져 있습니다. `ProxyJump`는 두 번째 구간의 인증을 내 PC의 개인키로 끝에서 끝까지 직접 수행하므로 점프 호스트에 키나 에이전트를 맡기지 않습니다. 그림의 ⑥이 그 점이며, 점프 호스트는 암호화된 바이트를 중계할 뿐 두 번째 세션의 내용을 볼 수 없다는 구조적 장점이 있습니다. 다만 점프 호스트를 장악한 공격자가 내부로 향하는 새 연결 시도를 만들 수 있다는 점은 별개이므로 점프 호스트 자체의 접근 통제와 감사 로그는 여전히 중요합니다.

호스트 키 확인도 두 번 일어납니다. 점프 호스트의 호스트 키와 내부 서버의 호스트 키가 각각 `known_hosts`에 기록되며, 어느 한쪽이 바뀌면 경고가 뜹니다. `IdentitiesOnly yes`는 에이전트에 키가 많이 올라와 있어도 설정에 지정한 키만 시도하도록 해서, 서버가 거절하기 전에 `MaxAuthTries`를 소진하는 `Too many authentication failures`를 막아 줍니다.

점프 호스트의 sshd는 반대로 필요한 기능만 열어야 합니다. 포트 전달을 모두 막으면 `ProxyJump` 자체가 동작하지 않으므로, 점프 호스트에서는 해당 그룹에만 `AllowTcpForwarding`을 허용하고, 가능하면 `PermitOpen`으로 목적지를 내부 서버 대역으로 제한하는 방식이 쓰입니다.

```text
# 점프 호스트 sshd 설정 예시
Match Group jump-users
    AllowTcpForwarding local
    PermitOpen 10.0.1.0/24:22
    X11Forwarding no
    AllowAgentForwarding no
    PermitTTY no
```

`PermitTTY no`는 이 계정으로 셸을 못 얻게 하고 중계만 허용하는 설정입니다. `PermitOpen`의 주소 범위 표기 지원 여부는 OpenSSH 버전에 따라 달라질 수 있으니 `man sshd_config`로 확인하고 개별 `호스트:포트`로 나열해야 할 수 있습니다.

## 업무 예시: 신규 서버 접속 정책 점검과 적용

아래는 가상의 사내 시나리오이며 실제로 수행한 작업이 아닙니다. 개발팀이 새 서버 10대를 클라우드에 만들었고, 보안 점검에서 "비밀번호 로그인 금지, root 직접 로그인 금지, 접속 계정 제한"이 요구되었다고 가정합니다.

첫째, 현황 파악입니다. 서버마다 `sshd -T` 출력을 모아 앞의 점검기에 통과시키면 어느 서버에 어떤 경고가 있는지 목록이 나옵니다. 클라우드 이미지가 조각 파일을 넣어 둔 서버가 있는지 `ls /etc/ssh/sshd_config.d/`로 확인합니다. 둘째, 접속 계정을 정리합니다. 개발자들을 `ssh-users` 그룹에 넣고, 배포 자동화용 계정은 별도 그룹으로 나눠서 `authorized_keys`에 `from=`과 `no-*-forwarding` 옵션을 붙입니다. 셋째, 조각 파일을 `00-hardening.conf`로 배포합니다. 이름을 `00-`으로 지은 이유는 앞의 우선순위 규칙 때문입니다. 넷째, 서버를 한꺼번에 바꾸지 않고 한 대씩 앞의 7단계 절차로 적용합니다. 자동화 도구(Ansible 등)를 쓴다면 설정 배포 직전에 `sshd -t`를 검증 단계로 넣어 문법 오류가 있는 파일이 서버에 적용되지 않게 합니다. 다섯째, 적용 후 점검기를 다시 실행하고 결과를 기록해 변경 근거로 남깁니다.

| 단계 | 하는 일 | 확인 증거 |
| --- | --- | --- |
| 현황 파악 | 서버별 유효 설정 수집 | `sshd -T` 출력, 조각 파일 목록 |
| 계정 정리 | 그룹 구성, 키 옵션 제한 | `id`, `authorized_keys` 검토 |
| 배포 | `00-hardening.conf` 적용 | `sshd -t` 통과 |
| 점진 적용 | 서버 한 대씩 reload와 새 창 시험 | 접속 성공·비밀번호 거절 확인 |
| 사후 점검 | 점검기 재실행과 기록 | 경고 0건 로그 |

## 한계와 적용 기준 Q&A

### Q. 비밀번호 인증을 끄면 안전한 건가요?

크게 개선되지만 충분조건은 아닙니다. 개인키가 유출되거나 노트북이 분실되면 같은 위험이 생기므로 개인키에 passphrase를 걸고, 퇴사자 키를 `authorized_keys`에서 제거하는 절차가 필요합니다. 키가 많아지면 파일로 관리하기 어렵기 때문에 단기 유효 인증서나 중앙 인증으로 넘어가는 선택이 나옵니다.

### Q. 포트를 22에서 다른 번호로 바꾸면 보안이 좋아지나요?

자동화된 스캔 로그를 줄이는 효과는 있을 수 있지만 보안 통제라고 보기는 어렵습니다. 포트 스캔 한 번이면 드러나기 때문입니다. 인증 방식과 접근 제한이 본질이며, 포트 변경은 선택적 보조 수단입니다. 변경하면 방화벽, 모니터링, 자동화 스크립트, 소켓 활성화 설정도 같이 바꿔야 하는 운영 비용이 있습니다.

### Q. 접속할 때마다 키를 서버에 복사해 두는 방식이 번거로운데 대안이 있나요?

OpenSSH는 사용자 인증서 기능을 제공합니다. 인증 기관(CA) 키로 사용자 공개키에 서명해 유효 기간과 허용 계정(principal)을 담은 인증서를 발급하고, 서버는 `TrustedUserCAKeys`로 CA를 신뢰합니다. 이 방식은 서버마다 `authorized_keys`를 관리하지 않아도 되는 장점이 있지만 CA 키 보호와 발급 절차를 운영해야 하므로 소규모에서는 과할 수 있습니다. 이 글에서는 개념만 소개하며 구성하거나 시험하지 않았습니다.

### Q. 점프 호스트 하나로 모든 접근을 통제하면 충분한가요?

접근 경로를 한 곳으로 모아 감사하기 쉽게 하는 장점이 있지만, 그 점프 호스트가 단일 장애점이자 집중 공격 대상이 됩니다. 점프 호스트 자체를 최소 구성으로 유지하고 패치와 로그 보관을 철저히 해야 하며, 앞선 글에서 다룬 auditd 같은 감사 도구를 함께 쓰는 구성이 가능합니다. 그리고 접속 세션의 내용(키 입력 등)을 기록하는 요구가 있다면 SSH 설정만으로는 해결되지 않고 별도의 세션 기록 솔루션이 필요합니다.

### Q. 이 글의 점검기가 실제 보안 점검을 대체할 수 있나요?

대체할 수 없습니다. 몇 가지 대표 항목만 보는 학습용 스크립트이고 알고리즘 강도, 호스트 키 종류, 권한, 방화벽, 계정 정책 등은 다루지 않습니다. 실제 점검에는 조직의 보안 기준, 배포판 가이드, 전문 점검 도구를 함께 사용해야 합니다.

### Q. 처음 이 지식을 업무에서 어떻게 쓰나요?

신규 서버를 받으면 `sshd -T`로 유효 설정을 확인하고, 접속이 안 될 때 증상 표로 막힌 단계를 좁히며, 설정을 바꿀 때는 기존 세션을 유지한 채 문법 검사와 새 창 시험을 거치는 습관으로 쓰입니다. 이 세 가지만 지켜도 설정 변경으로 서버에 못 들어가는 사고의 상당 부분을 피할 수 있습니다.

<h3 class="references-heading">참고 자료</h3>

- [OpenBSD man page: sshd_config(5)](https://man.openbsd.org/sshd_config) — 서버 설정 항목, 처음 읽힌 값 우선 규칙, Match, Include
- [OpenBSD man page: sshd(8)](https://man.openbsd.org/sshd) — `-t` 문법 검사, `-T` 유효 설정 출력, authorized_keys 형식
- [OpenBSD man page: ssh_config(5)](https://man.openbsd.org/ssh_config) — ProxyJump, IdentitiesOnly 등 클라이언트 설정
- [OpenBSD man page: ssh-keygen(1)](https://man.openbsd.org/ssh-keygen) — 키 생성, 지문, 인증서 발급
- [RFC 4251: The Secure Shell (SSH) Protocol Architecture](https://www.rfc-editor.org/rfc/rfc4251) — SSH 프로토콜 구조와 호스트 키 신뢰 모델
- [RFC 4252: The Secure Shell (SSH) Authentication Protocol](https://www.rfc-editor.org/rfc/rfc4252) — 사용자 인증 계층
- [RFC 4254: The Secure Shell (SSH) Connection Protocol](https://www.rfc-editor.org/rfc/rfc4254) — 채널과 포트 전달
- [OpenSSH Release Notes](https://www.openssh.com/releasenotes.html) — 버전별 기본값·옵션 변경 확인
