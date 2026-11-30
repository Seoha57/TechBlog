---
layout: post
title: "cert-manager 입문: 쿠버네티스에서 TLS 인증서 발급·갱신을 선언형으로 자동화하기"
categories: [Infrastructure]
tags: [infrastructure, cert-manager, kubernetes, tls, acme, lets-encrypt, issuer, certificate, dns-01]
description: "cert-manager(쿠버네티스 인증서 관리자)가 무엇이고 왜 필요한지, Issuer·ClusterIssuer·Certificate 리소스의 관계, ACME 프로토콜의 HTTP-01·DNS-01 챌린지, 자동 갱신 원리, Ingress 연동과 설치 명령, 발급이 멈췄을 때 Order·Challenge를 따라가는 점검 절차와 운영 주의점을 처음 접하는 독자도 따라 할 수 있게 YAML과 명령어 예시로 설명합니다."
---

## 먼저 답하기

### Q. cert-manager는 무엇이고, 어떤 문제를 풀어 주나요?

A. cert-manager는 쿠버네티스(Kubernetes, 컨테이너 오케스트레이션 플랫폼) 클러스터 안에서 TLS(Transport Layer Security, 통신 암호화 규약) 인증서를 요청하고, 발급받고, 만료 전에 자동으로 갱신해 주는 컨트롤러(controller, 원하는 상태와 현재 상태를 계속 맞추는 프로그램)입니다. 사람이 인증서를 만들어 서버에 올리고 달력에 만료일을 적어 두는 대신, "이 도메인에 대한 인증서가 필요하다"라고 YAML로 선언해 두면 cert-manager가 인증기관(CA, Certificate Authority)과 대화해 인증서를 받아 쿠버네티스 Secret에 저장하고, 만료가 다가오면 같은 절차를 다시 수행합니다. 이 글은 공식 문서를 바탕으로 정리한 학습 자료이며, 본문의 YAML과 명령은 제가 실제 클러스터에서 실행해 얻은 결과가 아니라 문서의 구조를 따른 예시입니다. 따라서 적용 전에 사용 중인 cert-manager 버전의 문서와 대조해야 합니다.

### Q. 인증서가 만료되는 사고는 정말 흔한가요?

A. 흔히 거론되는 운영 사고 유형입니다. 인증서는 발급 순간에는 문제가 없다가 만료일에 갑자기 모든 접속이 실패하는 "시한폭탄" 같은 성질이 있어서, 담당자가 바뀌거나 수동 절차가 문서화되지 않으면 놓치기 쉽습니다. 더구나 공개 인증서의 유효 기간은 업계 합의에 따라 점점 짧아지는 추세여서 수동 갱신의 부담이 커집니다. 다만 이 글은 특정 사고 통계를 인용하지 않으며, "수동 절차는 사람이 잊으면 멈추고, 자동 절차는 실패했을 때 알려 주는 장치를 함께 두어야 한다"는 일반 원칙을 설명합니다. 이 원칙은 아래 「왜 수동 인증서 운영이 한계에 부딪히는가」 절과 「운영 시 주의점」 절에서 구체화합니다.

### Q. cert-manager가 인증서를 어떻게 받아 오나요?

A. 가장 널리 쓰는 방법은 ACME(Automatic Certificate Management Environment, 인증서 자동 관리 환경) 프로토콜을 쓰는 것입니다. 이는 RFC 8555로 표준화되어 있고 Let's Encrypt 같은 무료 공개 CA가 이 방식을 지원합니다. cert-manager는 "이 도메인을 정말 내가 통제하고 있다"는 사실을 챌린지(challenge, 소유 증명 과제)로 증명하고, 통과하면 CA가 인증서를 내어 줍니다. 사내 CA나 HashiCorp Vault, 자체 서명(self-signed) 같은 다른 발급원도 같은 틀로 쓸 수 있습니다. 챌린지의 종류와 선택 기준은 아래 「HTTP-01과 DNS-01 챌린지 선택」 절에서 비교합니다.

### Q. 도입하면 항상 좋은가요?

A. 아닙니다. 인증서가 몇 개뿐이고 클러스터 밖의 로드밸런서(부하 분산 장비)가 TLS를 종료하는 구조라면, 클러스터에 컨트롤러와 CRD(Custom Resource Definition, 쿠버네티스에 새 리소스 종류를 추가하는 확장)를 들이는 것이 과할 수 있습니다. 또 자동화는 DNS·네트워크 권한과 개인키(private key, 비밀로 지켜야 하는 키) 보관 방식이라는 새 책임을 만듭니다. 적용 기준은 아래 「한계와 적용 기준 Q&A」 절에서 정리합니다.

## 먼저 알아둘 기반 기술

이 절은 cert-manager 본문을 읽는 데 필요한 지식을 가장 밑바닥(공개키 암호와 인증서)에서부터 쌓아 올립니다. 각 소절 끝에는 그 개념이 본문의 어느 절로 이어지는지 적었고, 마지막에 연결 지도를 표로 정리했습니다. 이미 아는 소절은 건너뛰어도 됩니다.

### 공개키 암호, 인증서, 인증서 체인

공개키 암호(public-key cryptography)는 한 쌍의 키를 쓰는 방식입니다. 개인키는 주인만 갖고, 공개키는 누구에게나 나눠 줍니다. 공개키로 잠근 내용은 짝이 되는 개인키로만 열 수 있고, 반대로 개인키로 만든 서명(signature)은 공개키로 진위를 확인할 수 있습니다. 우편함에 비유하면 공개키는 누구나 편지를 넣을 수 있는 투입구, 개인키는 우편함 주인만 가진 열쇠입니다.

그런데 "이 공개키가 정말 example.com 운영자의 것인가"는 어떻게 알까요? 이를 보증하는 문서가 X.509 인증서(certificate)입니다. 인증서에는 도메인 이름, 공개키, 유효 기간(시작·만료 시각)이 들어 있고, 신뢰받는 인증기관이 자신의 개인키로 서명합니다. 브라우저와 운영체제는 신뢰하는 루트 CA 목록을 미리 갖고 있으며, 서버 인증서는 중간 CA를 거쳐 루트까지 서명이 이어지는 체인(chain)으로 검증됩니다. 신분증(인증서)을 정부기관(CA)이 발급하고 유효기간이 인쇄되어 있는 것과 같습니다.

이 개념이 이 글에 필요한 이유는, cert-manager가 하는 일이 결국 "개인키를 만들고, 그 공개키에 대한 서명을 CA에 요청하고, 받은 인증서를 보관하고, 만료 전에 반복하는 것"이기 때문입니다. 이 개념은 아래 「구성 요소: Issuer, ClusterIssuer, Certificate」 절에서 어떤 필드가 키와 인증서를 어디에 두는지 설명할 때, 그리고 「자동 갱신은 어떻게 동작하는가」 절에서 만료 시각을 기준으로 한 갱신 시점을 설명할 때 쓰입니다.

### CSR과 TLS 핸드셰이크, 만료의 의미

CSR(Certificate Signing Request, 인증서 서명 요청)은 "이 공개키와 이 도메인 이름에 대해 서명해 주세요"라고 CA에 보내는 신청서입니다. 신청자는 개인키를 자기 손에 둔 채 공개키와 이름만 담은 CSR을 보내므로, 개인키가 CA에 넘어가지 않습니다. 이 구조 덕분에 CA가 서명해 준 인증서가 유출되어도 개인키 없이는 서버 행세를 할 수 없습니다.

TLS 핸드셰이크(handshake)는 클라이언트와 서버가 연결 직전에 암호화 방식과 키를 합의하는 절차이며, 이때 서버가 인증서를 제시하고 클라이언트는 체인·도메인 이름·유효 기간을 확인합니다. 만료 시각이 지난 인증서가 제시되면 브라우저는 경고를 띄우고 API 클라이언트는 연결을 거부합니다. 즉 만료는 "서비스는 살아 있는데 사용자에게는 죽은 것"으로 보이게 만드는 사건입니다.

이 개념은 아래 「자동 갱신은 어떻게 동작하는가」 절에서 `renewBefore`(만료 몇 시간 전부터 갱신할지) 설정의 의미로, 그리고 「발급이 멈췄을 때 점검 절차」 절에서 `openssl`로 서버가 실제로 내보내는 인증서의 만료일을 확인하는 명령으로 이어집니다.

### ACME 프로토콜과 챌린지

ACME는 사람이 개입하지 않고도 인증서를 요청·검증·발급·갱신하도록 만든 프로토콜입니다. 흐름은 이렇습니다. 먼저 클라이언트가 CA에 계정(account)을 만들고, 계정 키로 요청에 서명합니다. 다음에 도메인 목록을 담아 주문(order)을 넣으면, CA는 각 도메인에 대해 챌린지를 냅니다. 클라이언트가 챌린지를 통과했다고 알리면 CA가 확인하고, 모든 도메인이 검증되면 클라이언트가 CSR을 보내 인증서를 받아 갑니다.

챌린지의 핵심은 "도메인을 통제하는 사람만 할 수 있는 일"을 시키는 것입니다. HTTP-01은 해당 도메인의 80번 포트 웹 서버의 정해진 경로에 CA가 준 토큰을 올려 두게 하고, DNS-01은 도메인의 DNS에 정해진 TXT 레코드를 추가하게 합니다. 어느 쪽이든 CA가 외부에서 그 증거를 직접 조회해 확인합니다. 신분 확인을 위해 "집 앞 우체통에 이 쪽지를 꽂아 두세요"라고 시키는 것과 비슷합니다.

이 개념이 필요한 이유는 cert-manager의 Order·Challenge 리소스가 ACME의 주문·챌린지를 그대로 쿠버네티스 객체로 옮긴 것이기 때문입니다. 이 개념은 아래 「HTTP-01과 DNS-01 챌린지 선택」 절에서 두 방식의 차이로, 「발급이 멈췄을 때 점검 절차」 절에서 어느 단계에서 멈췄는지 읽는 기준으로 쓰입니다.

### 쿠버네티스 Secret, CRD, 컨트롤러 패턴

Secret은 쿠버네티스가 비밀번호·키·인증서 같은 민감한 값을 담는 리소스입니다. TLS 용도에는 `kubernetes.io/tls` 타입을 쓰며 `tls.crt`(인증서)와 `tls.key`(개인키) 두 키를 갖습니다. 기본 상태의 Secret은 base64로 인코딩되어 있을 뿐 암호화가 아니므로, 읽기 권한(RBAC, Role-Based Access Control)과 저장소(etcd) 암호화 설정이 함께 중요합니다.

CRD는 `kubectl get certificate`처럼 새 종류의 리소스를 클러스터에 추가하는 확장 방법이고, 컨트롤러는 그 리소스를 지켜보다가 "선언된 상태"와 "실제 상태"가 다르면 맞추는 루프(reconcile loop, 조정 루프)를 돕니다. 온도 조절기에 희망 온도를 설정하면 방 온도를 계속 재서 난방을 켰다 껐다 하는 것과 같습니다. cert-manager는 Certificate라는 CRD를 추가하고, 그 선언에 맞는 Secret이 존재하고 유효한지를 계속 확인하는 컨트롤러 묶음입니다.

이 개념이 없으면 "왜 YAML을 적용했는데 바로 인증서가 없고, 한참 뒤에 Secret이 생기는가"를 이해하기 어렵습니다. 이 개념은 아래 「전체 구조 한눈에 보기」 절의 흐름도와 「설치와 첫 발급 실습」 절의 `kubectl wait` 명령, 그리고 「운영 시 주의점」 절의 Secret 접근 제어로 이어집니다.

### Ingress와 TLS 종료

Ingress는 클러스터 밖에서 들어오는 HTTP·HTTPS 요청을 어느 서비스로 보낼지 규칙으로 적은 리소스이고, 실제 처리는 Ingress 컨트롤러(예: NGINX Ingress Controller)가 합니다. TLS 종료(TLS termination)는 이 입구에서 암호화를 풀고 클러스터 안쪽으로는 평문 또는 별도로 암호화한 연결로 전달하는 구조입니다. 건물 정문 경비실이 신분증을 확인하고 내부 복도로는 자유롭게 다니게 하는 방식에 비유할 수 있습니다.

Ingress의 `tls` 항목은 "이 호스트에는 이 이름의 Secret에 있는 인증서를 쓰라"고 지정합니다. cert-manager는 이 Secret을 만들어 주는 쪽이고, Ingress 컨트롤러는 만들어진 Secret을 읽어 쓰는 쪽입니다. 둘은 Secret 이름으로만 연결됩니다. 이 개념은 아래 「Ingress 어노테이션으로 한 번에 발급하기」 절에서 두 리소스를 잇는 방법으로, 「HTTP-01과 DNS-01 챌린지 선택」 절에서 HTTP-01 챌린지가 임시 Ingress를 만드는 이유로 이어집니다.

### 기반 개념과 본문 연결 지도

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
|---|---|---|
| 공개키·인증서·체인 | 구성 요소: Issuer, ClusterIssuer, Certificate | 키와 인증서가 Secret의 어느 필드에 놓이는지 이해 |
| CSR·핸드셰이크·만료 | 자동 갱신은 어떻게 동작하는가 | 만료 시각과 `renewBefore`로 갱신 시점 결정 |
| CSR·핸드셰이크·만료 | 발급이 멈췄을 때 점검 절차 | `openssl`로 실제 제시 인증서의 만료일 확인 |
| ACME·챌린지 | HTTP-01과 DNS-01 챌린지 선택 | 소유 증명 방식 비교와 선택 기준 |
| ACME·챌린지 | 발급이 멈췄을 때 점검 절차 | Order·Challenge 상태로 멈춘 단계 파악 |
| Secret·CRD·컨트롤러 | 전체 구조 한눈에 보기 | 선언 → 조정 → Secret 생성 흐름 |
| Secret·CRD·컨트롤러 | 운영 시 주의점 | Secret 접근 제어와 개인키 보호 |
| Ingress·TLS 종료 | Ingress 어노테이션으로 한 번에 발급하기 | Secret 이름으로 발급자와 사용자를 연결 |
| 수동 운영의 한계(본문 도입) | 왜 수동 인증서 운영이 한계에 부딪히는가 | 자동화의 필요성 설명 |

## 왜 수동 인증서 운영이 한계에 부딪히는가

앞서 기반 기술에서 본 것처럼 인증서에는 만료 시각이 있습니다. 수동으로 운영하면 다음 순서를 매번 사람이 밟습니다. 개인키와 CSR을 만들고, CA 포털에 제출하고, 도메인 소유를 증명하고, 받은 인증서를 서버나 Secret에 올리고, 서비스를 재시작하거나 재적재(reload)하고, 달력에 다음 만료일을 적습니다. 서비스가 열 개, 환경이 세 개라면 서른 번의 반복이고, 각 단계에서 실수하거나 담당자가 빠지면 어느 한 곳이 만료됩니다.

또 하나의 문제는 확산입니다. 마이크로서비스(microservice, 작은 서비스 여러 개로 나눈 구조)가 늘고 도메인이 많아질수록 인증서 개수도 늘고, 개발·검증 환경에서 임시로 만든 도메인까지 추적해야 합니다. 와일드카드(*.example.com) 인증서 하나를 여러 곳에 복사해 쓰면 관리 대상은 줄지만, 개인키가 여러 곳에 퍼져 유출 위험이 커집니다.

자동화는 이 두 문제를 "선언 한 번과 컨트롤러 루프"로 바꿉니다. 아래 표는 수동 방식과 cert-manager 방식을 비교한 것입니다. 표의 내용은 일반적인 운영 특성을 정리한 것이며 특정 조직의 측정값이 아닙니다.

| 항목 | 수동 운영 | cert-manager 방식 |
|---|---|---|
| 발급 | 사람이 CSR 제출·검증 | Certificate 선언 후 컨트롤러가 ACME 수행 |
| 갱신 | 달력·티켓으로 추적 | 만료 전 자동 갱신(기본 동작) |
| 개인키 | 보통 사람 PC·공유 폴더를 거침 | 클러스터 안에서 생성해 Secret에 보관 |
| 상태 확인 | 개별 서버에서 확인 | `kubectl`로 선언·상태 일괄 조회 |
| 실패 인지 | 만료 후 장애로 발견하기 쉬움 | 이벤트·메트릭으로 사전 감지 가능(알림 구성 필요) |
| 도입 비용 | 낮음(소수일 때) | 컨트롤러·CRD·DNS 권한 구성 필요 |

## 전체 구조 한눈에 보기

cert-manager의 흐름은 "원하는 상태를 선언하면, 단계별 리소스가 차례로 만들어진다"로 요약됩니다. Certificate는 사람이 쓰는 선언이고, 나머지(CertificateRequest, Order, Challenge)는 cert-manager가 내부적으로 만드는 진행 기록입니다. 문제가 생겼을 때 어느 리소스에서 멈췄는지를 보면 원인을 좁힐 수 있다는 점이 이 구조의 실무적 이점입니다.

<figure class="article-figure"><img src="{{ '/assets/images/cert-manager-acme-issuance-flow.svg' | relative_url }}" alt="Certificate에서 CertificateRequest, Order, Challenge, ACME CA를 거쳐 서명된 인증서가 TLS Secret에 저장되고 Ingress가 이를 사용하는 cert-manager 발급 흐름"><figcaption>cert-manager 인증서 발급 흐름. 이미지 출처: 직접 제작</figcaption></figure>

그림의 위쪽 줄은 요청 방향입니다. Certificate가 "이런 인증서가 필요하다"를 선언하면 cert-manager가 개인키를 만들고 CertificateRequest에 CSR을 담습니다. ACME 발급자라면 Order가 만들어지고 도메인마다 Challenge가 생깁니다. 아래 줄은 응답 방향입니다. CA가 챌린지를 확인하면 서명된 인증서가 돌아오고, cert-manager가 이를 `tls.crt`로, 개인키를 `tls.key`로 Secret에 저장합니다. Ingress는 이 Secret 이름을 참조해 HTTPS를 종료합니다. 보라색 Issuer는 "누구에게 어떤 방식으로 발급받을지"를 정의해 이 흐름 전체의 설정을 제공합니다.

## 구성 요소: Issuer, ClusterIssuer, Certificate

Issuer는 특정 네임스페이스(namespace, 클러스터를 논리적으로 나누는 단위) 안에서만 쓸 수 있는 발급자이고, ClusterIssuer는 클러스터 전체에서 쓸 수 있는 발급자입니다. 둘의 `spec`은 같고 범위만 다릅니다. 팀별로 서로 다른 CA 계정을 쓰게 하려면 Issuer를, 플랫폼 팀이 하나의 발급 정책을 모든 팀에 제공하려면 ClusterIssuer를 고르는 것이 일반적입니다. 발급 방식(ACME, CA, Vault, SelfSigned 등)은 `spec` 아래 키로 고릅니다.

다음은 Let's Encrypt의 스테이징(staging, 시험용) 서버를 쓰는 ClusterIssuer 예시입니다. 스테이징은 발급 한도가 넉넉하지만 발급된 인증서를 브라우저가 신뢰하지 않으므로, 설정이 맞는지 확인하는 용도로 먼저 씁니다. `email`은 CA가 만료·계정 관련 연락을 보낼 주소이고, `privateKeySecretRef`는 ACME 계정 키를 저장할 Secret 이름입니다. 이메일은 예시 값이므로 실제 운영 주소로 바꿔야 합니다.

```yaml
apiVersion: cert-manager.io/v1
kind: ClusterIssuer
metadata:
  name: letsencrypt-staging
spec:
  acme:
    server: https://acme-staging-v02.api.letsencrypt.org/directory
    email: platform-team@example.com
    privateKeySecretRef:
      name: letsencrypt-staging-account-key
    solvers:
    - http01:
        ingress:
          ingressClassName: nginx
```

Certificate는 "어떤 이름으로, 어떤 발급자에게서, 결과를 어느 Secret에 담을지"를 선언합니다. `secretName`은 결과 Secret의 이름이며 Ingress가 이 이름을 참조합니다. `dnsNames`는 인증서에 넣을 도메인 목록입니다. 아래 예시는 `app.example.com` 하나를 위한 인증서입니다.

```yaml
apiVersion: cert-manager.io/v1
kind: Certificate
metadata:
  name: app-example-com
  namespace: web
spec:
  secretName: app-example-com-tls
  dnsNames:
  - app.example.com
  issuerRef:
    name: letsencrypt-staging
    kind: ClusterIssuer
```

앞서 기반 기술에서 본 공개키·인증서 개념으로 읽으면, 이 Certificate가 성공했을 때 `app-example-com-tls` Secret에는 개인키(`tls.key`)와 서명된 인증서 체인(`tls.crt`)이 들어 있습니다. 개인키는 CA로 전송되지 않고 클러스터 안에서만 존재합니다. 흔한 실수는 `secretName`을 이미 다른 용도로 쓰는 Secret 이름과 겹치게 지정하는 것이므로, 이름을 `<서비스>-tls`처럼 규칙으로 통일하는 것이 좋습니다.

## 설치와 첫 발급 실습

설치는 Helm(헬름, 쿠버네티스 패키지 관리자)이나 공식 매니페스트로 합니다. 아래 명령은 공식 Helm 설치 문서의 구조를 따른 예시입니다. CRD를 함께 설치하는 옵션과 버전 지정은 문서가 갱신될 수 있으므로 적용 시 공식 설치 문서에서 현재 버전과 옵션 이름을 확인하세요. 이 글에서는 버전을 변수로 둡니다.

```bash
helm repo add jetstack https://charts.jetstack.io
helm repo update

# CERT_MANAGER_VERSION은 공식 릴리스 페이지에서 확인한 버전으로 지정
helm install cert-manager jetstack/cert-manager \
  --namespace cert-manager --create-namespace \
  --version "$CERT_MANAGER_VERSION" \
  --set crds.enabled=true

kubectl -n cert-manager get pods
```

정상이라면 `cert-manager`, `cert-manager-cainjector`, `cert-manager-webhook` 세 파드(Pod, 컨테이너가 도는 최소 단위)가 Running이 됩니다. 각각 컨트롤러 본체, 인증서 CA 정보를 다른 리소스에 주입하는 보조 컨트롤러, 리소스 검증을 담당하는 웹훅(webhook, 요청이 저장되기 전 검증을 거는 훅)입니다. 웹훅이 준비되기 전에 Issuer를 적용하면 오류가 나므로, 파드가 Ready가 된 뒤 적용합니다.

다음은 첫 발급을 확인하는 흐름입니다. `kubectl wait`는 조건이 충족될 때까지 기다리는 명령이고, Certificate의 `Ready` 조건이 True가 되면 발급이 끝난 것입니다. 아래 "예상 출력"은 제가 실행한 결과가 아니라 일반적인 모양을 보이는 예시입니다.

```bash
kubectl apply -f clusterissuer-staging.yaml
kubectl apply -f certificate.yaml

kubectl -n web wait --for=condition=Ready certificate/app-example-com --timeout=300s
kubectl -n web get certificate,secret app-example-com app-example-com-tls
```

```text
# 예상 출력(예시, 실제 실행 결과 아님)
NAME                                    READY   SECRET                AGE
certificate.cert-manager.io/app-example-com   True    app-example-com-tls   62s

NAME                         TYPE                DATA   AGE
secret/app-example-com-tls   kubernetes.io/tls   2      58s
```

스테이징에서 `Ready=True`를 확인했다면 `issuerRef`를 운영 서버(`https://acme-v02.api.letsencrypt.org/directory`)를 쓰는 ClusterIssuer로 바꿔 다시 발급합니다. 처음부터 운영 서버로 시도하면 설정 오류로 실패를 반복하다 발급 횟수 제한(rate limit)에 걸릴 수 있으므로, 스테이징 우선은 CA 쪽 문서도 권하는 절차입니다.

## HTTP-01과 DNS-01 챌린지 선택

앞서 기반 기술에서 ACME 챌린지의 두 갈래를 보았습니다. cert-manager에서는 Issuer의 `solvers` 항목에서 이를 고릅니다. HTTP-01은 cert-manager가 임시 파드와 Ingress 규칙을 만들어 `/.well-known/acme-challenge/<토큰>` 경로에 응답하게 하고, CA가 80번 포트로 이 주소를 가져가 확인합니다. DNS-01은 cert-manager가 DNS 공급자 API로 `_acme-challenge.<도메인>` TXT 레코드를 만들고, CA가 DNS를 조회해 확인합니다. 두 방식은 장단점이 뚜렷합니다.

| 비교 항목 | HTTP-01 | DNS-01 |
|---|---|---|
| 증명 방법 | 80번 포트 HTTP 경로에 토큰 응답 | DNS TXT 레코드 등록 |
| 와일드카드(`*.example.com`) | 불가 | 가능 |
| 클러스터가 인터넷에서 접근 가능해야 하나 | 예(CA가 80 포트로 접근) | 아니오(사설 클러스터도 가능) |
| 필요한 권한 | Ingress 생성·수정 | DNS 공급자 API 키 또는 워크로드 아이덴티티 |
| 설정 난이도 | 낮음(Ingress 컨트롤러만 있으면 시작 가능) | 중간(공급자별 설정·자격 증명 보관) |
| 주요 위험 | 방화벽·리다이렉트로 검증 경로가 막힘 | DNS 자격 증명 유출 시 영향이 큼 |

선택 기준을 짧게 정리하면 이렇습니다. 공개 도메인의 일반 웹 서비스이고 Ingress가 인터넷에 열려 있다면 HTTP-01이 가장 간단합니다. 와일드카드가 필요하거나 클러스터가 사내망에 있다면 DNS-01을 씁니다. DNS-01은 DNS 공급자 API 키가 필요하므로, 키의 권한을 `_acme-challenge` 레코드만 다룰 수 있도록 최소화하고 가능하면 정적 키 대신 클라우드의 워크로드 아이덴티티(workload identity, 파드에 키 없이 권한을 부여하는 방식)를 씁니다. 다음은 DNS-01 솔버 설정의 구조 예시이며, 공급자(`cloudflare`, `route53` 등)마다 키 이름이 다르므로 해당 공급자 문서를 따라야 합니다.

```yaml
spec:
  acme:
    server: https://acme-v02.api.letsencrypt.org/directory
    email: platform-team@example.com
    privateKeySecretRef:
      name: letsencrypt-prod-account-key
    solvers:
    - selector:
        dnsZones:
        - "example.com"
      dns01:
        cloudflare:
          apiTokenSecretRef:
            name: cloudflare-api-token
            key: api-token
```

`selector`는 "이 도메인 영역에는 이 솔버를 쓰라"는 조건이라, 한 Issuer 안에 HTTP-01과 DNS-01을 섞어 둘 수 있습니다. 와일드카드 인증서 `*.example.com`을 요청할 때만 DNS-01이 선택되도록 구성하면, 일반 호스트는 간단한 HTTP-01로 처리하면서 와일드카드만 DNS-01로 처리할 수 있습니다.

## Ingress 어노테이션으로 한 번에 발급하기

Certificate를 따로 만들지 않고, Ingress에 어노테이션(annotation, 부가 설명 표지)을 달아 cert-manager가 Certificate를 대신 만들게 하는 방식도 있습니다. 서비스마다 YAML 파일을 하나 덜 관리해도 되는 장점이 있습니다. Ingress의 `tls` 항목에 적은 호스트와 `secretName`이 그대로 Certificate의 `dnsNames`와 `secretName`이 됩니다. 앞서 기반 기술에서 본 대로 Ingress와 cert-manager는 Secret 이름으로만 연결됩니다.

```yaml
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: app
  namespace: web
  annotations:
    cert-manager.io/cluster-issuer: letsencrypt-prod
spec:
  ingressClassName: nginx
  tls:
  - hosts:
    - app.example.com
    secretName: app-example-com-tls
  rules:
  - host: app.example.com
    http:
      paths:
      - path: /
        pathType: Prefix
        backend:
          service:
            name: app
            port:
              number: 80
```

이 방식의 이점은 선언이 한 곳에 모인다는 점이고, 단점은 Certificate의 세부 옵션(갱신 시점, 키 알고리즘 등)을 별도로 다루고 싶을 때 어노테이션만으로는 제한이 있다는 점입니다. 인증서 정책을 플랫폼 팀이 통제해야 한다면 Certificate를 명시적으로 만들고, 애플리케이션 팀은 Ingress에서 Secret 이름만 참조하게 나누는 구성이 책임 경계가 분명합니다. 쿠버네티스 Gateway API(Ingress의 후속 표준)를 쓴다면 cert-manager 문서에 Gateway용 연동 방법이 따로 있으므로 해당 문서를 확인하세요.

## 자동 갱신은 어떻게 동작하는가

cert-manager는 Certificate의 만료 시각을 계속 확인하고, 만료 전 일정 시점이 되면 새 CertificateRequest를 만들어 같은 발급 절차를 다시 수행합니다. 갱신 시점은 `spec.renewBefore`(만료 얼마 전부터 갱신할지)로 정하며, 값을 지정하지 않으면 컨트롤러의 기본 규칙을 따릅니다. 기본값은 버전에 따라 다를 수 있으니 사용 중인 버전의 문서를 확인해야 합니다. 유효 기간은 `spec.duration`으로 요청하지만, ACME 발급자는 보통 CA가 정한 기간으로 발급하므로 요청한 값이 그대로 적용되지 않을 수 있습니다.

```yaml
spec:
  secretName: app-example-com-tls
  dnsNames:
  - app.example.com
  issuerRef:
    name: letsencrypt-prod
    kind: ClusterIssuer
  privateKey:
    algorithm: ECDSA
    size: 256
    rotationPolicy: Always
  renewBefore: 720h   # 만료 30일 전부터 갱신 시도
```

`rotationPolicy: Always`는 갱신할 때마다 새 개인키를 만들게 하는 설정입니다. 기본 동작은 기존 개인키를 재사용하는 쪽이라서, 키를 주기적으로 바꾸는 정책이 필요하면 명시해야 합니다. 키를 매번 바꾸면 유출 시 피해 범위가 줄지만, 서버에서 키를 고정(pinning)해 쓰는 클라이언트가 있다면 갱신 때마다 설정을 바꿔야 해서 불편이 생길 수 있습니다. 앞서 기반 기술에서 본 `renewBefore`의 의미는 "만료까지 남은 시간이 이 값 이하가 되면 갱신 시작"이므로, 발급이 실패해도 재시도할 여유를 확보하도록 충분히 크게 잡는 것이 안전합니다. 수동으로 즉시 갱신을 시험하려면 `cmctl renew` 명령(cert-manager 전용 CLI)이나 Certificate의 `Issuing` 조건을 관찰하는 방법이 문서에 안내되어 있습니다.

갱신이 성공하면 같은 Secret의 `tls.crt`와 `tls.key`가 새 값으로 바뀝니다. 이때 Secret을 읽는 쪽이 변경을 자동 반영하는지가 별도의 문제입니다. NGINX Ingress Controller처럼 Secret 변경을 감시해 다시 불러오는 컨트롤러는 자동 반영되지만, Secret을 볼륨으로 마운트해 읽기만 하는 일반 애플리케이션은 재시작이나 재적재가 필요할 수 있습니다. 이는 사용하는 소프트웨어의 동작에 달려 있으니 직접 확인해야 합니다.

## 업무 예시: 사내 서비스 5개를 한 번에 정리하기

가상의 시나리오입니다. 개발팀이 `web` 네임스페이스에 서비스 5개(`app`, `api`, `admin`, `docs`, `status`)를 운영하고 있고, 지금까지는 서비스마다 담당자가 인증서를 수동으로 갱신해 왔다고 하겠습니다. 이 시나리오는 설명용이며, 실제 조직의 사례나 측정값이 아닙니다. 목표는 갱신을 자동화하고 만료 임박 상황을 알림으로 받는 것입니다.

첫째, 발급 정책을 플랫폼 팀이 소유하는 ClusterIssuer 두 개(staging, prod)로 만듭니다. 둘째, 서비스별 Certificate를 만들되 `secretName`을 `<서비스>-tls`로 통일합니다. 셋째, 먼저 staging 발급자로 5개를 모두 발급해 `Ready=True`를 확인한 뒤, `issuerRef`만 prod로 바꿔 다시 적용합니다. 넷째, 기존 수동 인증서가 들어 있던 Secret은 이름이 겹치지 않는지 확인한 뒤 교체합니다. 다섯째, 알림은 cert-manager가 노출하는 Prometheus 메트릭(`certmanager_certificate_expiration_timestamp_seconds` 등)을 이용합니다. 다음은 만료 21일 전 경고를 거는 알림 규칙 예시입니다. 메트릭 이름과 라벨은 버전에 따라 다를 수 있으니 실제 환경의 `/metrics` 출력으로 확인해야 합니다.

{% raw %}
```yaml
groups:
- name: cert-manager
  rules:
  - alert: CertificateExpiringSoon
    expr: (certmanager_certificate_expiration_timestamp_seconds - time()) < 21 * 24 * 3600
    for: 15m
    labels:
      severity: warning
    annotations:
      summary: "{{ $labels.name }} 인증서 만료 21일 이내"
```
{% endraw %}

이 알림이 중요한 이유는 자동 갱신이 실패했을 때 "갱신이 조용히 멈춘 것"을 만료 전에 사람이 알 수 있게 하기 위해서입니다. 갱신이 정상이라면 이 알림은 울리지 않아야 합니다. 울린다면 갱신이 막혔다는 신호이므로 아래 「발급이 멈췄을 때 점검 절차」 절의 순서로 점검합니다. 참고로 위 알림 규칙의 `$labels.name` 부분은 Prometheus 알림 템플릿 문법으로, 알림 메시지에 경보가 걸린 Certificate 이름을 채워 넣습니다.

## 발급이 멈췄을 때 점검 절차

발급이 되지 않을 때는 위쪽(선언)에서 아래쪽(CA)으로 리소스를 따라 내려가며 어디서 멈췄는지 찾습니다. 앞서 기반 기술에서 본 것처럼 ACME의 주문·챌린지가 Order·Challenge 리소스로 그대로 보이므로, 각 단계의 `Events`와 `Status`가 단서가 됩니다. 아래는 권장 순서입니다.

```bash
# 1) Certificate의 조건과 이벤트
kubectl -n web describe certificate app-example-com

# 2) 진행 기록: CertificateRequest → Order → Challenge
kubectl -n web get certificaterequest,order,challenge
kubectl -n web describe order <order-name>
kubectl -n web describe challenge <challenge-name>

# 3) 컨트롤러 로그
kubectl -n cert-manager logs deploy/cert-manager --tail=100

# 4) 실제 서버가 내보내는 인증서의 만료일 확인
echo | openssl s_client -connect app.example.com:443 -servername app.example.com 2>/dev/null \
  | openssl x509 -noout -dates -issuer
```

증상별로 자주 의심하는 지점을 표로 정리했습니다. 이 표는 문서와 일반적인 구조에서 도출한 점검 목록이며, 제가 실제 장애를 겪고 만든 목록이 아닙니다.

| 증상 | 의심할 지점 | 확인 방법 |
|---|---|---|
| Challenge가 `pending`에서 오래 머묾(HTTP-01) | 80번 포트가 외부에서 닫혀 있거나 HTTP→HTTPS 리다이렉트가 토큰 경로를 가로챔 | 외부에서 `curl http://도메인/.well-known/acme-challenge/` 경로 접근 확인 |
| Challenge가 `pending`에서 오래 머묾(DNS-01) | DNS 권한 부족 또는 TXT 전파 지연 | `dig TXT _acme-challenge.도메인`으로 레코드 조회 |
| Order가 `invalid` | 도메인 소유 증명 실패 | Challenge의 `reason` 메시지 확인 |
| `too many certificates` 류 오류 | CA의 발급 횟수 제한 | 스테이징 사용, CA의 rate limit 문서 확인 |
| Certificate가 Ready인데 브라우저는 옛 인증서 | Secret 변경을 서버가 다시 읽지 않음 | 파드 재시작 또는 재적재, `openssl s_client`로 확인 |
| Issuer가 `Ready=False` | 계정 등록 실패(이메일·서버 주소 오류) | `kubectl describe clusterissuer` |

HTTP-01에서 특히 자주 막히는 지점은 80번 포트를 외부에 열어 두지 않았거나, 모든 HTTP 요청을 HTTPS로 강제 리다이렉트하는 설정이 있는 경우입니다. cert-manager가 만드는 임시 Ingress는 이 리다이렉트 예외를 자동으로 처리하는 경우가 많지만, 앞단의 로드밸런서나 방화벽 규칙은 클러스터 밖의 일이라 직접 확인해야 합니다.

## 운영 시 주의점

첫째, 발급 한도입니다. 공개 CA는 도메인당·계정당 발급 횟수에 제한을 두며, 구체적인 숫자는 CA가 바꿀 수 있습니다. 설정을 검증할 때는 스테이징을 쓰고, 운영 전환은 한 번에 하나씩 확인하며 진행합니다. 잘못된 설정으로 실패를 반복하는 상태를 방치하지 않는 것도 중요합니다.

둘째, Secret 접근 제어입니다. 앞서 기반 기술에서 본 대로 Secret은 기본적으로 암호화가 아니라 인코딩이므로, 해당 네임스페이스의 Secret 읽기 권한을 최소한의 주체에만 주어야 합니다. 개인키가 담긴 Secret을 읽을 수 있는 사람은 그 서버를 사칭할 수 있습니다. etcd 암호화 설정(encryption at rest)과 감사 로그도 함께 점검합니다.

셋째, DNS 자격 증명입니다. DNS-01용 API 키는 영향 범위가 넓으므로 최소 권한 토큰을 쓰고, 가능하면 노출 기간이 짧은 방식을 택합니다. 키가 유출되면 공격자가 임의의 TXT 레코드를 넣어 인증서를 발급받을 가능성이 생기기 때문입니다.

넷째, 관측입니다. 위의 알림 규칙처럼 만료 임박 알림을 반드시 겁니다. 자동화를 믿고 알림을 생략하면, 자동화가 실패한 날이 곧 장애일이 됩니다. 다섯째, 버전 관리입니다. cert-manager는 CRD와 API 버전이 바뀐 이력이 있으므로, 업그레이드 전에 릴리스 노트의 변경 사항과 지원하는 쿠버네티스 버전 범위를 확인하고, 가능하면 검증 환경에서 먼저 올려 봅니다.

## 한계와 적용 기준 Q&A

### Q. cert-manager가 모든 인증서 문제를 해결하나요?

A. 아닙니다. cert-manager는 쿠버네티스 안에서 "인증서를 만들어 Secret에 두는 것"까지를 자동화합니다. 그 Secret을 읽어 쓰는 쪽(Ingress 컨트롤러, 애플리케이션)이 갱신을 반영하는지, 클러스터 밖 장비(로드밸런서, 오래된 VM)의 인증서를 누가 관리하는지는 별개의 문제입니다. 전체 인증서 목록을 파악하는 인벤토리 관리와 만료 알림은 여전히 필요합니다.

### Q. 사설 CA나 내부 통신(mTLS)에도 쓸 수 있나요?

A. 쓸 수 있습니다. ACME 외에 `CA` 발급자(미리 가진 CA 키로 서명), `Vault`, `SelfSigned` 등이 있어 사내 CA 체계에 맞출 수 있습니다. 서비스 간 mTLS(mutual TLS, 양쪽이 서로 인증서를 제시하는 TLS)를 위한 워크로드 인증서에 쓰기도 합니다. 다만 대규모 서비스 메시(service mesh)처럼 파드마다 짧은 수명의 인증서를 자동 발급하는 체계가 이미 있다면 중복 구성이 되지 않도록 역할을 나누어야 합니다.

### Q. Let's Encrypt 같은 무료 CA만 써도 되나요?

A. 기술적으로는 가능하지만 조직 정책에 달려 있습니다. 공개 도메인의 웹 서비스에는 널리 쓰이지만, 인증서에 조직 정보를 넣는 유료 유형이 필요하거나 계약상 특정 CA만 허용되는 환경도 있습니다. 이 글은 어느 CA가 낫다고 권하지 않으며, 보안·감사 요구사항과 CA의 서비스 약관을 확인한 뒤 선택하라는 정도만 말씀드립니다.

### Q. 도입하지 않는 편이 나은 경우는?

A. 첫째, 인증서가 몇 개뿐이고 앞단 장비가 TLS를 종료하며 그 장비가 자체 자동 갱신을 제공하는 경우입니다. 둘째, 클러스터 운영 인력이 CRD·웹훅·RBAC를 감당하기 어려운 소규모 환경입니다. 셋째, 개인키를 반드시 HSM(Hardware Security Module, 키를 하드웨어 안에 가두는 보안 장비)에만 두어야 하는 규제 환경에서, 해당 연동 방식을 아직 검증하지 못한 경우입니다. 이런 경우는 먼저 요구사항을 정리하고 작은 범위에서 시험하는 것이 안전합니다.

### Q. 입문자는 어떤 순서로 연습하면 좋을까요?

A. 로컬 클러스터(kind, minikube 등)에 `SelfSigned` 발급자로 Certificate를 만들어 Secret이 생기는 것을 먼저 확인합니다. 이어서 공개 도메인과 스테이징 ACME 서버로 HTTP-01 발급을 해 보고, 마지막으로 의도적으로 80번 포트를 막거나 이름을 잘못 적어 Challenge가 실패하는 모습을 `describe`로 읽어 보면 점검 절차가 몸에 붙습니다. 이 순서는 학습 제안이며, 어느 단계의 소요 시간도 제가 측정한 값이 아닙니다.

<h3 class="references-heading">참고 자료</h3>

- [cert-manager 공식 문서](https://cert-manager.io/docs/)
- [cert-manager: Issuer 개념(Issuer·ClusterIssuer)](https://cert-manager.io/docs/concepts/issuer/)
- [cert-manager: Certificate 리소스 사용법](https://cert-manager.io/docs/usage/certificate/)
- [cert-manager: ACME HTTP-01 솔버](https://cert-manager.io/docs/configuration/acme/http01/)
- [cert-manager: ACME DNS-01 솔버](https://cert-manager.io/docs/configuration/acme/dns01/)
- [cert-manager: Ingress 리소스 연동](https://cert-manager.io/docs/usage/ingress/)
- [cert-manager: Helm 설치](https://cert-manager.io/docs/installation/helm/)
- [cert-manager: 문제 해결 가이드](https://cert-manager.io/docs/troubleshooting/)
- [RFC 8555: Automatic Certificate Management Environment (ACME)](https://www.rfc-editor.org/rfc/rfc8555)
- [Let's Encrypt: 챌린지 유형](https://letsencrypt.org/docs/challenge-types/)
- [Let's Encrypt: 스테이징 환경](https://letsencrypt.org/docs/staging-environment/)
- [Kubernetes 문서: Secret(TLS Secret 포함)](https://kubernetes.io/docs/concepts/configuration/secret/)
