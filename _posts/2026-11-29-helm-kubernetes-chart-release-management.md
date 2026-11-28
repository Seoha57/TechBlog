---
layout: post
title: "Helm 입문: 차트와 릴리스로 쿠버네티스 배포를 반복 가능하게 묶는 패키지 관리"
categories: [Infrastructure]
tags: [infrastructure, helm, kubernetes, chart, release, values, rollback, oci]
description: "Helm(헬름)이 무엇이고 왜 등장했는지, 차트(Chart)·값(values)·릴리스(Release)의 관계, 템플릿 작성과 values 우선순위, install·upgrade·rollback 명령, lint·template·dry-run 검증, 의존성과 OCI 저장소, 시크릿과 CRD 주의점, 장애 점검 절차를 처음 접하는 독자도 따라 할 수 있게 설정과 명령어 예시로 설명합니다."
---

## 먼저 답하기

### Q. Helm은 무엇인가요?

A. Helm(헬름)은 쿠버네티스(Kubernetes, 컨테이너를 여러 서버에 배치·관리하는 오픈소스 시스템)용 패키지 관리자입니다. 운영체제의 `apt`나 `brew`가 프로그램을 설치·업그레이드·삭제하듯, Helm은 여러 개의 쿠버네티스 YAML 파일을 "차트(Chart)"라는 묶음으로 만들고, 그 묶음을 클러스터에 "릴리스(Release)"라는 이름 붙은 설치본으로 올려 버전을 관리합니다. CNCF(Cloud Native Computing Foundation, 클라우드 네이티브 컴퓨팅 재단)의 졸업(graduated) 프로젝트입니다. 이 글은 공식 문서를 바탕으로 정리한 학습 자료이며, 제가 직접 운영하며 측정한 결과가 아닙니다. 본문의 명령 출력은 형식을 보여 주는 예시이므로 실제 환경에서는 버전과 값이 다를 수 있고, 적용 전에 시험 클러스터에서 확인하세요.

### Q. 그냥 YAML 파일에 `kubectl apply`를 하면 안 되나요?

A. 앱이 하나이고 환경이 하나라면 충분합니다. 하지만 개발·스테이징·운영마다 이미지 태그, 복제본 수, 도메인이 조금씩 다르면 YAML 파일을 복사해 고치게 되고, 시간이 지나면 복사본끼리 어긋납니다. Helm은 공통 뼈대(템플릿)는 한 벌만 두고 달라지는 부분만 값 파일로 분리하며, 설치 이력과 롤백까지 제공합니다. 차이는 아래 「기존 방식과 비교」 표와 「values: 환경마다 달라지는 값 분리하기」 절에서 확인합니다.

### Q. Helm과 Kustomize, Argo CD는 경쟁 관계인가요?

A. 역할이 다릅니다. Helm은 "템플릿 + 값으로 YAML을 만들고 릴리스로 관리"하는 도구이고, Kustomize는 템플릿 없이 기존 YAML 위에 덮어쓰기(패치)로 변형하는 도구입니다. Argo CD는 Git의 선언과 클러스터를 계속 맞추는 배포 자동화 도구인데, 내부적으로 Helm 차트를 렌더링해 쓸 수 있습니다. 즉 Helm과 Argo CD는 함께 쓰는 경우가 많습니다. 선택 기준은 아래 「한계와 적용 기준 Q&A」 절에서 정리합니다.

### Q. 남이 만든 공개 차트를 그대로 설치해도 안전한가요?

A. 그대로는 권하지 않습니다. 차트는 클러스터에 어떤 리소스든 만들 수 있는 코드와 같아서, 설치 전에 `helm template`으로 렌더링한 결과를 읽고 권한·네트워크·이미지 출처를 확인해야 합니다. 이 점검 절차는 아래 「설치 전 검증: lint, template, dry-run」 절과 「한계와 적용 기준 Q&A」 절에서 다룹니다.

## 먼저 알아둘 기반 기술

이 절은 본문을 읽는 데 필요한 지식을 가장 밑바닥(쿠버네티스 매니페스트의 반복 문제)에서부터 Helm 직전(레지스트리와 버전)까지 순서대로 쌓습니다. 각 소절 끝에는 그 개념이 본문의 어느 절에서 다시 쓰이는지 적었고, 절 마지막에 전체 연결 지도를 표로 정리했습니다.

### 쿠버네티스 매니페스트와 반복 문제

매니페스트(manifest)는 쿠버네티스에 "이런 리소스를 만들어 달라"고 선언하는 YAML 파일입니다. 웹 서비스 하나를 올리는 데도 Deployment(컨테이너 실행 선언), Service(내부 접속 주소), Ingress(외부 접속 규칙), ConfigMap(설정 값), ServiceAccount(실행 신원) 등 여러 파일이 필요합니다. 건물 한 채를 짓는 데 설계도 한 장이 아니라 전기·배관·구조 도면이 따로 있는 것과 같습니다.

문제는 이 파일들에 같은 값이 여러 번 나온다는 점입니다. 앱 이름은 Deployment, Service, Ingress의 라벨 선택기에서 모두 일치해야 하는데, 한 곳만 고치면 서비스가 파드(Pod, 컨테이너가 실행되는 가장 작은 단위)를 찾지 못합니다. 여기에 환경이 셋이면 파일이 세 벌이 되어 실수의 여지가 곱절로 늘어납니다. 이 개념은 아래 「차트의 구조」 절에서 한 벌의 템플릿으로 묶는 이유로, 「values: 환경마다 달라지는 값 분리하기」 절에서 달라지는 부분만 분리하는 방식으로 이어집니다.

### 템플릿과 변수 치환

템플릿(template)은 고정된 뼈대 안에 빈칸을 두고, 빈칸을 실행 때 값으로 채워 최종 문서를 만드는 방식입니다. 우편물 양식에 수신자 이름만 바꿔 찍는 "편지 병합"과 같습니다. Helm 템플릿은 Go 언어의 `text/template` 문법을 쓰며, 이중 중괄호 안에 값 참조나 간단한 함수·조건문을 적습니다. 예를 들어 이미지 태그 자리에 값 파일의 `image.tag` 항목을 넣으라고 적어 두면 렌더링(rendering, 템플릿을 실제 YAML로 바꾸는 일) 때 실제 문자열로 바뀝니다.

이 개념이 필요한 이유는 Helm의 모든 동작이 "템플릿 + 값 = 최종 YAML"이라는 한 줄 공식 위에 있기 때문입니다. 렌더링 결과가 틀리면 설치가 실패하거나 의도와 다르게 배포되므로, 렌더링만 따로 확인하는 습관이 중요합니다. 이 개념은 아래 「템플릿 작성의 기본」 절에서 문법으로, 「설치 전 검증: lint, template, dry-run」 절에서 렌더링 결과를 미리 보는 명령으로 이어집니다.

### 릴리스와 상태 저장: 설치 이력이라는 개념

패키지 관리자는 "무엇이 설치되어 있는가"를 기억해야 업그레이드와 삭제를 할 수 있습니다. 리눅스의 `dpkg`가 설치 목록을 보관하는 것처럼, Helm은 설치한 한 건 한 건을 릴리스로 기록합니다. Helm 3는 릴리스 정보(그때 쓴 차트, 값, 렌더링된 매니페스트)를 기본적으로 해당 네임스페이스(namespace, 클러스터 안의 논리적 구역)의 쿠버네티스 Secret 오브젝트에 저장합니다. 그래서 별도 서버 없이도 이력이 남고, 이전 리비전(revision, 같은 릴리스의 몇 번째 변경인지)으로 돌아갈 수 있습니다.

이 개념을 모르면 "왜 `helm rollback`이 가능한가", "왜 같은 이름으로 다시 설치하면 충돌하는가", "왜 클러스터에서 Secret을 지우면 Helm이 릴리스를 잊는가" 같은 현상이 이해되지 않습니다. 이 개념은 아래 「릴리스 수명주기: install, upgrade, rollback」 절에서 명령의 동작으로, 「문제 점검 절차」 절에서 릴리스 상태 진단으로 이어집니다.

### 시맨틱 버전과 컨테이너 레지스트리

시맨틱 버전(Semantic Versioning, SemVer)은 `주.부.수` 세 숫자로 변경 규모를 알리는 규칙입니다. 호환이 깨지면 주 버전을, 기능이 추가되면 부 버전을, 버그만 고치면 수 버전을 올립니다. 컨테이너 레지스트리(container registry)는 컨테이너 이미지를 올려 두고 내려받는 저장소이고, OCI(Open Container Initiative)는 이미지·배포물의 저장 형식을 정한 개방형 표준입니다. Helm은 차트도 이 OCI 표준 레지스트리에 올릴 수 있습니다.

차트에는 두 가지 버전이 따로 있는데, 이를 구분하지 못하면 업그레이드 기록이 혼란스러워집니다. 이 개념은 아래 「차트의 구조」 절에서 `version`과 `appVersion`의 차이로, 「의존성과 OCI 저장소」 절에서 차트를 배포·내려받는 방법으로 이어집니다.

### 기존 방식과 비교

| 항목 | 복사한 YAML + `kubectl apply` | Kustomize | Helm |
|---|---|---|---|
| 환경별 차이 | 파일 복사 후 수정 | 기본 + 오버레이 패치 | 템플릿 + 값 파일 |
| 설치 이력·롤백 | 직접 관리 | 없음(Git 이력에 의존) | 릴리스 리비전 제공 |
| 템플릿 문법 | 없음 | 없음(패치 방식) | Go 템플릿(학습 필요) |
| 외부 앱 배포 | 파일을 직접 가져옴 | 원격 베이스 참조 가능 | 공개 차트로 설치 |
| 단점 | 복사본 불일치 | 복잡한 조건 표현이 어려움 | 템플릿이 복잡해지면 읽기 어려움 |

### 기반 개념과 본문 연결 지도

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
|---|---|---|
| 매니페스트와 반복 문제 | 차트의 구조 | 여러 YAML을 한 묶음(차트)으로 관리하는 이유 |
| 매니페스트와 반복 문제 | values: 환경마다 달라지는 값 분리하기 | 달라지는 값만 분리해 복사본 불일치를 막음 |
| 템플릿과 변수 치환 | 템플릿 작성의 기본 | 이중 중괄호 문법과 조건·반복 사용 |
| 템플릿과 변수 치환 | 설치 전 검증: lint, template, dry-run | 렌더링 결과를 설치 전에 읽는 방법 |
| 릴리스와 상태 저장 | 릴리스 수명주기: install, upgrade, rollback | 리비전 기록으로 업그레이드·롤백 |
| 릴리스와 상태 저장 | 문제 점검 절차 | 릴리스 상태(failed, pending)와 이력 진단 |
| 시맨틱 버전과 레지스트리 | 차트의 구조 | `version`과 `appVersion` 구분 |
| 시맨틱 버전과 레지스트리 | 의존성과 OCI 저장소 | 차트 버전 고정과 레지스트리 배포 |

## 전체 구조 한눈에 보기

Helm을 이해하는 가장 쉬운 방법은 세 가지 이름을 구분하는 것입니다. 차트는 "설치 가능한 패키지 묶음"(템플릿과 기본 값), 값은 "이번 설치에 쓸 설정"(환경별 차이), 릴리스는 "차트와 값을 합쳐 클러스터에 실제로 설치한 결과물"입니다. 같은 차트를 서로 다른 이름과 값으로 여러 번 설치하면 릴리스가 여러 개 생깁니다. 붕어빵 틀이 차트, 반죽의 재료 선택이 값, 구워 낸 붕어빵이 릴리스입니다.

<figure class="article-figure"><img src="{{ '/assets/images/helm-chart-values-release-flow.svg' | relative_url }}" alt="차트의 템플릿과 values 파일이 렌더링되어 매니페스트가 되고, 쿠버네티스 API 서버에 적용되며 릴리스 리비전이 Secret에 저장되는 Helm 동작 흐름"><figcaption>Helm의 렌더링·설치·릴리스 기록 흐름. 이미지 출처: 직접 제작</figcaption></figure>

그림의 흐름은 이렇습니다. 사용자가 `helm install`을 실행하면 Helm 클라이언트가 차트의 템플릿과 값을 합쳐 최종 매니페스트를 만들고, 쿠버네티스 API 서버에 적용합니다. 적용이 끝나면 그때의 차트·값·매니페스트를 리비전 번호와 함께 Secret에 저장합니다. Helm 3는 클러스터 안에 상주하는 서버(Helm 2의 Tiller)가 없고 클라이언트가 사용자의 kubeconfig 권한으로 직접 API 서버와 통신하므로, 권한 범위는 실행하는 사용자의 RBAC(Role-Based Access Control, 역할 기반 접근 제어)가 결정합니다.

## 차트의 구조

차트는 정해진 디렉터리 구조를 가진 폴더입니다. `helm create web`을 실행하면 뼈대가 생성됩니다. 앞서 기반 기술에서 본 매니페스트 묶음이 이 폴더 안에 템플릿으로 들어가고, `Chart.yaml`이 이름과 버전을 적어 패키지로서의 신원을 만듭니다.

```text
web/
├── Chart.yaml          # 차트 이름, 버전, 설명, 의존성
├── values.yaml         # 기본 값 (사용자가 덮어쓸 수 있음)
├── values.schema.json  # (선택) 값 형식을 검증하는 JSON Schema
├── charts/             # 의존하는 서브차트가 내려받아지는 곳
├── crds/               # (선택) CustomResourceDefinition 원본
└── templates/
    ├── _helpers.tpl    # 재사용할 이름·라벨 조각 정의
    ├── deployment.yaml
    ├── service.yaml
    ├── ingress.yaml
    ├── NOTES.txt       # 설치 후 사용자에게 보여 줄 안내
    └── tests/
        └── test-connection.yaml
```

`Chart.yaml`에는 버전이 두 개 있습니다. `version`은 차트 자체(템플릿·구조)의 SemVer이고, `appVersion`은 차트가 배포하는 애플리케이션의 버전입니다. 템플릿만 고쳤고 앱 이미지는 같다면 `version`만 올리고, 앱 새 버전을 배포하는 변경이면 `appVersion`도 함께 갱신합니다. 이 둘을 같은 값으로 억지로 맞추는 팀도 있지만, 의미가 다르다는 점을 알고 팀 규칙을 정하면 됩니다.

```yaml
apiVersion: v2
name: web
description: 쇼핑몰 웹 프런트엔드 차트
type: application
version: 0.3.1        # 차트(템플릿) 버전
appVersion: "1.4.2"   # 배포되는 앱 버전
```

## 템플릿 작성의 기본

템플릿 파일은 평범한 쿠버네티스 YAML에 이중 중괄호로 빈칸을 뚫은 모양입니다. 값 참조는 `.Values`로, 릴리스 정보는 `.Release`로, 차트 정보는 `.Chart`로 접근합니다. 아래 Deployment 템플릿은 복제본 수와 이미지를 값 파일에서 받아 옵니다. 이미지 태그를 값이 비어 있으면 `appVersion`으로 대체하는 흔한 패턴도 담았습니다. 이 글의 템플릿 코드는 Jekyll이 이중 중괄호를 Liquid 문법으로 해석하지 않도록 원문 구간으로 감싸 표시했습니다.

{% raw %}
```yaml
# templates/deployment.yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: {{ include "web.fullname" . }}
  labels:
    {{- include "web.labels" . | nindent 4 }}
spec:
  replicas: {{ .Values.replicaCount }}
  selector:
    matchLabels:
      {{- include "web.selectorLabels" . | nindent 6 }}
  template:
    metadata:
      labels:
        {{- include "web.selectorLabels" . | nindent 8 }}
    spec:
      containers:
        - name: web
          image: "{{ .Values.image.repository }}:{{ .Values.image.tag | default .Chart.AppVersion }}"
          ports:
            - containerPort: {{ .Values.service.targetPort }}
          {{- with .Values.resources }}
          resources:
            {{- toYaml . | nindent 12 }}
          {{- end }}
```
{% endraw %}

여기서 `include "web.fullname" .`은 `_helpers.tpl`에 정의한 이름 조각을 불러오는 것이고, `nindent 4`는 줄을 바꾸고 4칸 들여쓰기를 하라는 뜻입니다. YAML은 들여쓰기가 문법이라 이 부분이 가장 자주 틀립니다. `with` 블록은 값이 비어 있지 않을 때만 그 안쪽을 출력하는 조건이고, `toYaml`은 값 파일의 맵 구조를 YAML 텍스트로 바꿉니다. 같은 이름 규칙을 모든 리소스가 공유하도록 `_helpers.tpl`에 한 번만 정의합니다.

{% raw %}
```yaml
# templates/_helpers.tpl
{{- define "web.fullname" -}}
{{- printf "%s-%s" .Release.Name .Chart.Name | trunc 63 | trimSuffix "-" -}}
{{- end }}

{{- define "web.selectorLabels" -}}
app.kubernetes.io/name: {{ .Chart.Name }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}
```
{% endraw %}

`trunc 63`은 쿠버네티스 이름의 길이 제한(일부 리소스는 63자) 때문에 넣는 것입니다. 릴리스 이름을 이름에 포함시키는 이유는 같은 차트를 한 네임스페이스에 두 번 설치해도 리소스 이름이 충돌하지 않게 하기 위해서입니다. 이 패턴은 `helm create`가 만드는 기본 뼈대에도 비슷하게 들어 있습니다.

## values: 환경마다 달라지는 값 분리하기

앞서 기반 기술에서 본 반복 문제는 값 파일로 풉니다. `values.yaml`에는 안전한 기본값을 두고, 환경별 파일에는 달라지는 항목만 적습니다. 기본 값 파일을 읽는 사람이 "이 차트가 어떤 설정을 받는지"를 한눈에 알 수 있게 주석을 충분히 답니다.

```yaml
# values.yaml (기본값)
replicaCount: 1
image:
  repository: registry.example.com/shop/web
  tag: ""            # 비우면 Chart.appVersion 사용
service:
  port: 80
  targetPort: 8080
resources:
  requests: { cpu: 100m, memory: 128Mi }
  limits: { memory: 256Mi }
```

```yaml
# values-prod.yaml (운영에서 달라지는 부분만)
replicaCount: 3
resources:
  requests: { cpu: 500m, memory: 512Mi }
  limits: { memory: 1Gi }
```

값이 여러 곳에서 들어올 때는 우선순위가 있습니다. 낮은 쪽부터 쓰면, 차트의 `values.yaml`, 부모 차트의 값, `-f`(또는 `--values`)로 준 파일(여러 개면 뒤에 준 것이 이김), 마지막으로 `--set` 명령행 값이 가장 높습니다. 값 파일은 맵을 깊게 병합하지만 리스트는 병합하지 않고 통째로 바뀐다는 점을 기억해야 합니다. 예를 들어 기본 파일에 환경 변수 목록이 있는데 운영 파일에 목록을 적으면, 두 목록이 합쳐지는 것이 아니라 운영 파일의 목록만 남습니다.

| 입력 방법 | 우선순위 | 권장 용도 |
|---|---|---|
| 차트의 `values.yaml` | 가장 낮음 | 안전한 기본값, 값 목록의 문서 |
| `-f values-prod.yaml` | 중간(나중에 준 파일이 이김) | 환경별 차이, Git에서 리뷰 |
| `--set image.tag=1.4.3` | 가장 높음 | CI가 주입하는 이미지 태그 같은 일시적 값 |
| `--set-file`, `--set-string` | 가장 높음 | 파일 내용·문자열 강제 지정 |

값의 오타를 일찍 잡으려면 `values.schema.json`에 JSON Schema(JSON 데이터의 형식을 선언하는 표준)를 두는 것이 좋습니다. 필수 항목이 빠졌거나 숫자가 와야 할 곳에 문자열이 오면 `install`, `upgrade`, `lint`, `template` 단계에서 실패하므로 렌더링된 YAML을 읽기도 전에 걸러집니다.

```json
{
  "$schema": "https://json-schema.org/draft-07/schema#",
  "type": "object",
  "required": ["image"],
  "properties": {
    "replicaCount": { "type": "integer", "minimum": 1 },
    "image": {
      "type": "object",
      "required": ["repository"],
      "properties": { "repository": { "type": "string" } }
    }
  }
}
```

## 설치 전 검증: lint, template, dry-run

앞서 기반 기술에서 본 "템플릿 + 값 = 최종 YAML" 공식을 이용해, 설치하기 전에 렌더링 결과를 직접 읽어 확인합니다. 세 가지 명령이 서로 다른 단계를 점검합니다. `helm lint`는 차트 구조와 문법의 명백한 오류를 찾고, `helm template`은 클러스터에 접속하지 않고 렌더링 결과를 표준 출력으로 보여 주며, `helm install --dry-run`은 서버와 통신해 검증 단계까지 거치되 실제로 저장하지 않습니다.

```bash
# 1) 구조·문법 점검 (값 파일을 함께 주면 그 값으로 검사)
helm lint ./web -f values-prod.yaml

# 2) 클러스터 없이 렌더링 결과 확인
helm template shop ./web -f values-prod.yaml --namespace shop > /tmp/rendered.yaml

# 3) 서버 쪽 검증까지 포함한 모의 설치
helm install shop ./web -f values-prod.yaml --namespace shop --dry-run --debug
```

렌더링 결과는 `kubectl apply --dry-run=server -f /tmp/rendered.yaml`처럼 쿠버네티스의 검증에도 보낼 수 있고, 정책 도구(Kyverno, OPA Conftest 등)나 `kubeconform` 같은 스키마 검증 도구에 파이프로 연결해 CI에서 자동 검사할 수도 있습니다. 한 가지 주의할 점은 `helm template`이 `lookup` 함수(클러스터의 기존 리소스를 조회하는 함수)에 빈 값을 돌려준다는 것입니다. 렌더링이 클러스터 상태에 의존하는 차트는 `template` 결과와 실제 설치 결과가 다를 수 있습니다.

변경 전후 차이를 눈으로 비교하고 싶다면 커뮤니티 플러그인 `helm-diff`가 유용합니다. 공식 기능이 아니라 플러그인이므로 도입 전에 팀에서 설치 방법과 신뢰성을 확인해야 합니다.

```bash
helm plugin install https://github.com/databus23/helm-diff
helm diff upgrade shop ./web -f values-prod.yaml --namespace shop
```

## 릴리스 수명주기: install, upgrade, rollback

앞서 기반 기술에서 본 릴리스와 리비전이 이 절에서 명령으로 나타납니다. 첫 설치는 리비전 1을 만들고, 이후 `upgrade`를 할 때마다 리비전이 하나씩 늘어납니다. 실무에서는 설치와 업그레이드를 한 명령으로 처리하는 `upgrade --install`이 흔한데, 릴리스가 없으면 설치하고 있으면 업그레이드하므로 CI 파이프라인에서 같은 명령을 반복 실행해도 안전합니다.

```bash
helm upgrade --install shop ./web \
  --namespace shop --create-namespace \
  -f values-prod.yaml \
  --set image.tag=1.4.3 \
  --atomic --timeout 5m --history-max 10
```

옵션의 뜻은 다음과 같습니다. `--atomic`은 업그레이드가 실패하거나 시간 안에 준비되지 않으면 자동으로 이전 리비전으로 되돌리고(내부적으로 `--wait`를 포함), `--timeout`은 그 대기 한도입니다. `--history-max`는 Secret에 남길 리비전 개수를 제한해 오래된 이력이 쌓여 용량을 차지하는 것을 막습니다. 이 옵션들이 무엇을 보장하는지는 파드가 준비 상태(Ready)가 되는지를 기준으로 하므로, 앱에 올바른 readiness probe(준비 상태 확인 설정)가 없으면 성공으로 잘못 판단될 수 있습니다.

```bash
helm list -n shop
helm history shop -n shop
helm get values shop -n shop           # 이 릴리스에 적용된 사용자 값
helm get manifest shop -n shop | head  # 실제 적용된 매니페스트
```

```text
REVISION  UPDATED                   STATUS      CHART      APP VERSION  DESCRIPTION
1         Mon Nov 24 10:02:11 2026  superseded  web-0.3.0  1.4.1        Install complete
2         Wed Nov 26 14:20:45 2026  superseded  web-0.3.1  1.4.2        Upgrade complete
3         Fri Nov 28 09:11:03 2026  deployed    web-0.3.1  1.4.3        Upgrade complete
```

위 출력은 형식을 보여 주기 위한 예시 값이며 실제 실행 결과가 아닙니다. 문제가 생기면 `helm rollback shop 2 -n shop`처럼 리비전 번호를 주어 되돌립니다. 중요한 점은 롤백이 "옛 리비전을 되살리는 것"이 아니라 "옛 리비전의 내용으로 새 리비전을 만드는 것"이라서 리비전 번호는 계속 늘어난다는 것입니다.

롤백이 되돌리지 못하는 것도 알아야 합니다. 데이터베이스에 이미 쓴 데이터, 외부 시스템의 변경, 삭제된 PVC(PersistentVolumeClaim, 저장소 요청)의 내용은 매니페스트를 되돌려도 돌아오지 않습니다. 스키마 마이그레이션이 있는 앱은 앱 버전만 되돌리면 새 스키마와 옛 앱이 충돌할 수 있으므로, 롤백 가능한 범위를 릴리스 계획 단계에서 정해 둡니다.

## 훅과 테스트

훅(hook)은 릴리스 수명주기의 특정 시점(설치 전, 업그레이드 후 등)에 별도의 리소스를 실행하는 기능입니다. 리소스에 `helm.sh/hook` 어노테이션(annotation, 부가 설명 표식)을 달아 지정합니다. 대표적인 쓰임은 업그레이드 전에 DB 마이그레이션 Job을 먼저 실행하는 것입니다. 훅으로 만든 리소스는 릴리스가 관리하는 매니페스트와 별개로 취급되어 `helm uninstall` 때 자동으로 지워지지 않을 수 있으니, 삭제 정책(`helm.sh/hook-delete-policy`)을 함께 정합니다.

{% raw %}
```yaml
# templates/migrate-job.yaml
apiVersion: batch/v1
kind: Job
metadata:
  name: {{ include "web.fullname" . }}-migrate
  annotations:
    "helm.sh/hook": pre-upgrade
    "helm.sh/hook-weight": "0"
    "helm.sh/hook-delete-policy": before-hook-creation,hook-succeeded
spec:
  backoffLimit: 0
  template:
    spec:
      restartPolicy: Never
      containers:
        - name: migrate
          image: "{{ .Values.image.repository }}:{{ .Values.image.tag | default .Chart.AppVersion }}"
          command: ["./migrate", "--up"]
```
{% endraw %}

`helm test`는 `templates/tests/` 아래에 `helm.sh/hook: test` 어노테이션이 붙은 파드를 실행해 설치 직후 연결 확인 같은 간단한 점검을 합니다. 이 테스트는 "서비스가 응답하는가" 정도의 스모크 테스트(smoke test, 가장 기본적인 동작 확인)이고, 앱의 기능 검증을 대신하지 않습니다. 훅 Job이 실패하면 업그레이드 전체가 실패 처리되므로 마이그레이션처럼 재실행해도 안전한(멱등한) 작업만 훅에 두는 것이 좋습니다.

## 의존성과 OCI 저장소

앱이 다른 차트(예: 캐시나 데이터베이스)에 의존하면 `Chart.yaml`의 `dependencies`에 적고 `helm dependency update`로 `charts/` 디렉터리에 내려받습니다. 의존 차트의 버전은 범위(`~1.2.0`)보다 정확한 버전으로 고정하는 편이 재현성에 좋습니다. 이때 앞서 기반 기술에서 본 SemVer의 의미를 알면 범위 표기를 안전하게 쓸 수 있습니다. 자세한 잠금은 `Chart.lock` 파일이 기록하며, CI에서는 `helm dependency build`로 잠금 파일 그대로 내려받습니다.

```yaml
# Chart.yaml 일부
dependencies:
  - name: redis
    version: "19.6.4"
    repository: "oci://registry-1.docker.io/bitnamicharts"
    condition: redis.enabled
```

위 의존 정의의 저장소 주소와 버전은 형식을 보여 주는 예시이며 실제 존재 여부와 현재 버전은 해당 저장소에서 확인해야 합니다. 완성한 차트를 배포할 때는 OCI 레지스트리에 올리는 방법이 현재 권장되는 흐름입니다. 이미지를 올리는 레지스트리를 그대로 쓸 수 있어 별도의 차트 저장소 서버를 운영하지 않아도 되고, 이미지와 같은 인증·접근 통제를 적용할 수 있습니다.

```bash
helm package ./web                        # web-0.3.1.tgz 생성
helm registry login registry.example.com
helm push web-0.3.1.tgz oci://registry.example.com/charts
helm install shop oci://registry.example.com/charts/web --version 0.3.1 -n shop
```

차트도 공급망의 일부이므로 서명과 출처 확인이 필요합니다. Helm은 `helm package --sign`과 `helm verify`로 PGP 서명 기반 출처 검증을 지원하고, OCI 환경에서는 서명 도구를 레지스트리와 함께 쓰는 방식이 쓰입니다. 어떤 방식을 택하든 외부 차트는 버전을 고정하고, 내부 레지스트리로 미러링(복제)한 뒤 검토를 거친 것만 쓰는 정책이 안전합니다.

## 업그레이드가 변경을 계산하는 방식

`helm upgrade`는 "이전 릴리스의 매니페스트", "이번에 렌더링한 매니페스트", "클러스터에 지금 떠 있는 리소스"를 함께 비교해 어떤 변경을 보낼지 정합니다. Helm 3는 쿠버네티스의 3방향 병합(three-way merge)과 비슷한 전략을 써서, 누군가 `kubectl edit`로 직접 바꾼 필드가 차트에 없는 항목이면 업그레이드 후에도 남을 수 있고, 차트가 관리하는 필드라면 덮어쓰입니다. 이 동작은 버전과 리소스 종류에 따라 세부가 다를 수 있으므로 정확한 규칙은 공식 문서로 확인해야 합니다. 실무 원칙은 단순합니다. 클러스터를 직접 고치지 말고 값 파일을 고쳐 `upgrade`로 반영하며, 예외적으로 긴급 수정을 했다면 곧바로 값 파일에 같은 변경을 남깁니다.

그래서 "수동 변경이 몰래 남아 있는" 상태를 찾으려면 `helm diff`나 `helm get manifest`와 `kubectl get -o yaml`의 결과를 비교해 보는 방법이 있습니다. 앞서 기반 기술에서 본 릴리스 기록은 "Helm이 마지막으로 적용한 내용"일 뿐 "지금 클러스터의 모습"을 보증하지 않는다는 점이 핵심입니다. 지속적으로 둘을 일치시키고 싶다면 GitOps 도구가 맡는 영역이며, 그 구조는 Argo CD 글에서 다룬 비교·동기화 개념과 이어집니다.

## 서브차트와 global 값

의존 차트(서브차트, subchart)는 부모 차트의 `values.yaml` 안에서 서브차트 이름 아래의 키로 값을 덮어씁니다. 예를 들어 서브차트 이름이 `redis`라면 부모의 값 파일에 `redis:` 항목을 두고 그 아래에 서브차트가 받는 값을 적습니다. 서브차트는 부모의 값을 직접 읽지 못하는 것이 기본이라, 여러 차트가 함께 써야 하는 값(예: 공통 이미지 레지스트리 주소)은 `global:` 항목에 두면 부모와 모든 서브차트에서 `.Values.global`로 읽을 수 있습니다.

```yaml
# 부모 차트 values.yaml
global:
  imageRegistry: registry.example.com
redis:
  enabled: true
  auth:
    existingSecret: shop-redis-auth   # 비밀번호 값 대신 Secret 이름만 참조
```

`condition` 필드(`redis.enabled`)를 쓰면 같은 차트로 개발에서는 캐시를 함께 설치하고 운영에서는 관리형 캐시를 쓰도록 선택할 수 있습니다. 다만 서브차트가 늘어날수록 업그레이드 때 영향 범위가 넓어지므로, 데이터 저장소처럼 수명이 긴 구성 요소는 앱 차트의 서브차트로 묶기보다 별도 릴리스로 분리해 독립적으로 올리는 편이 안전한 경우가 많습니다.

## CI에서 검증하고 배포하는 최소 파이프라인

앞의 점검 명령을 CI에 연결하면 사람의 기억에 기대지 않고 같은 검증이 매번 실행됩니다. 아래는 개념을 보여 주는 셸 스크립트 예시입니다. 병합 요청 단계에서는 렌더링과 검증만 하고, 배포 단계에서는 `--atomic`으로 업그레이드하도록 나누는 구성이 일반적입니다. 실제 CI 도구의 문법과 인증 설정은 팀 환경에 맞게 바꿔야 합니다.

```bash
#!/usr/bin/env bash
set -euo pipefail
ENV="${1:?환경 이름(dev|stg|prod)}"
TAG="${2:?이미지 태그}"

helm dependency build ./charts/web
helm lint ./charts/web -f "envs/${ENV}.yaml" --set image.tag="${TAG}"
helm template shop ./charts/web -f "envs/${ENV}.yaml" --set image.tag="${TAG}" \
  | kubectl apply --dry-run=server -f -

helm upgrade --install shop ./charts/web -n shop \
  -f "envs/${ENV}.yaml" --set image.tag="${TAG}" \
  --atomic --timeout 5m --history-max 10
```

이 스크립트에서 `set -euo pipefail`은 명령 하나라도 실패하면 즉시 멈추게 하는 안전장치이고, `kubectl apply --dry-run=server`는 쿠버네티스 서버의 검증만 통과시켜 보고 실제로 적용하지는 않습니다. 운영 배포 단계 앞에는 사람 승인 절차를 두고, 어떤 차트 버전과 이미지 태그를 어떤 값 파일로 올렸는지 배포 기록으로 남겨 두면 장애 때 원인 추적이 빨라집니다.

## 시크릿과 CRD, 그리고 흔한 함정

값 파일에 비밀번호를 그대로 적어 Git에 올리면 안 됩니다. 또 Helm이 릴리스 정보를 Secret에 저장할 때 그때 쓴 값도 함께 들어가므로, 릴리스 Secret을 읽을 수 있는 사람은 값의 내용을 볼 수 있다는 점도 알아야 합니다. 안전한 방식은 비밀을 값으로 넘기지 않고, 외부 비밀 저장소(예: External Secrets 계열 도구)나 클러스터에 미리 만든 Secret의 이름만 값으로 참조하는 것입니다.

CRD(CustomResourceDefinition, 쿠버네티스에 새 리소스 종류를 추가하는 정의)는 특별 취급됩니다. 차트의 `crds/` 디렉터리에 둔 CRD는 첫 설치 때만 적용되고, `helm upgrade`로 갱신되거나 `helm uninstall`로 삭제되지 않습니다. CRD를 지우면 그 종류의 모든 리소스가 함께 사라지는 위험 때문에 둔 안전 장치이므로, CRD를 갱신하려면 별도 절차(예: 별도 차트로 분리하거나 `kubectl apply`)를 마련해야 합니다.

마지막으로 ConfigMap이나 Secret이 바뀌어도 이를 참조하는 Deployment의 파드가 자동으로 재시작되지는 않습니다. 이를 보완하려고 파드 템플릿 어노테이션에 설정 파일의 해시(checksum)를 넣는 패턴이 흔히 쓰입니다. 해시가 바뀌면 파드 템플릿이 달라져 롤링 업데이트가 일어납니다.

{% raw %}
```yaml
  template:
    metadata:
      annotations:
        checksum/config: {{ include (print $.Template.BasePath "/configmap.yaml") . | sha256sum }}
```
{% endraw %}

## 업무 예시: 한 차트로 세 환경 배포하기

쇼핑몰 웹 프런트엔드를 개발·스테이징·운영 세 클러스터에 배포하는 상황을 가정합니다. 이 절의 흐름은 제가 직접 운영한 사례가 아니라 공식 문서의 기능을 조합한 설계 예시입니다. 저장소에는 `charts/web`(차트 한 벌)과 `envs/dev.yaml`, `envs/stg.yaml`, `envs/prod.yaml`(환경별 값)을 둡니다. 개발자가 코드를 병합하면 CI가 컨테이너 이미지를 만들어 레지스트리에 올리고, 이미지 태그를 `--set image.tag=<커밋 해시>`로 주입해 개발 환경에 `helm upgrade --install --atomic`을 실행합니다.

스테이징에는 같은 차트 버전과 같은 이미지 태그가 승격(promotion)되어 배포되고, 운영에는 사람의 승인 단계를 거친 뒤 같은 명령이 `envs/prod.yaml`로 실행됩니다. 이렇게 하면 환경 사이에서 달라지는 것이 값 파일뿐이어서 "스테이징에서 되었는데 운영에서 안 된다"는 원인 후보가 줄어듭니다. 배포 전에는 `helm lint`, `helm template | kubeconform` 단계를 CI에서 항상 돌려 렌더링 오류를 병합 전에 잡습니다.

장애가 났을 때의 절차도 미리 정합니다. 새 버전에서 오류율이 오르면 먼저 `helm history`로 직전 정상 리비전을 확인하고 `helm rollback`을 실행하되, DB 마이그레이션이 포함된 릴리스라면 롤백 전에 스키마 호환 여부를 확인합니다. 롤백 후에는 원인 조사와 재배포를 같은 파이프라인으로 진행하고, 수동으로 `kubectl edit`한 변경이 있었다면 다음 `upgrade`에서 덮어쓰여 사라지므로 변경은 반드시 값 파일에 반영합니다. Argo CD 같은 GitOps 도구를 쓰는 팀은 `helm` 명령을 직접 실행하는 대신 Argo CD가 차트를 렌더링해 적용하게 하며, 이 경우 `helm rollback` 대신 Git 되돌림이 롤백 수단이 됩니다.

## 문제 점검 절차

릴리스 상태가 `failed`나 `pending-upgrade`에서 멈추는 경우가 흔합니다. 다음 순서로 확인합니다.

1. `helm status shop -n shop`과 `helm history shop -n shop`으로 마지막 리비전의 상태와 설명(DESCRIPTION)을 읽는다.
2. `helm get manifest`와 `helm template`의 결과를 비교해, 렌더링이 의도와 같은지 확인한다.
3. `kubectl get events -n shop --sort-by=.lastTimestamp`와 `kubectl describe`로 파드 시작 실패 원인(이미지 못 받음, 프로브 실패, 자원 부족)을 찾는다.
4. 이전 업그레이드가 중단되어 `pending-upgrade` 상태로 남았다면 `helm rollback`으로 마지막 정상 리비전으로 되돌리고 다시 시도한다. 필요한 경우에만 릴리스 Secret을 직접 다루며, 다루기 전에 백업한다.
5. `rendered manifests contain a resource that already exists` 오류는 Helm 밖에서 만든 같은 이름의 리소스가 있다는 뜻이다. 기존 리소스를 릴리스로 편입하려면 Helm이 요구하는 라벨·어노테이션을 붙이는 절차가 필요하므로 공식 문서를 확인한다.

```bash
helm status shop -n shop
kubectl get secret -n shop -l owner=helm        # 릴리스 이력이 저장된 Secret
kubectl get events -n shop --sort-by=.lastTimestamp | tail -20
```

## 한계와 적용 기준 Q&A

### Q. Helm 템플릿이 너무 복잡해지면 어떻게 하나요?

A. 템플릿에 조건문과 반복문이 늘어 YAML이 읽히지 않는다면 신호입니다. 선택 가능한 옵션을 줄이고, 자주 바뀌지 않는 선택은 차트에서 고정하며, 정말 많은 분기가 필요하면 차트를 여러 개로 나누는 것을 고려합니다. 값 인터페이스(`values.yaml`)는 차트의 공개 API라고 생각하고 변경 때 하위 호환을 고민해야 합니다.

### Q. Helm과 Kustomize 중 무엇을 고를까요?

A. 외부에서 받은 공개 앱을 설치하거나 설치 이력·롤백이 필요하면 Helm이 편하고, 내부 앱을 단순한 환경별 차이로 관리하고 템플릿 문법을 피하고 싶으면 Kustomize가 단순합니다. 두 도구를 섞어 Helm 차트를 렌더링한 결과에 Kustomize 패치를 얹는 방식도 쓰이지만, 구조가 복잡해지므로 팀이 읽고 디버깅할 수 있는 수준에서 선택합니다.

### Q. 릴리스 이력이 클러스터 Secret에 있는데 안전한가요?

A. 이력에는 적용된 값이 들어 있으므로 해당 네임스페이스의 Secret 읽기 권한을 최소한으로 제한해야 합니다. 비밀 값은 값 파일로 넘기지 않는 설계가 우선이고, 클러스터의 저장 시 암호화(etcd encryption at rest) 설정도 함께 점검합니다.

### Q. `helm uninstall`을 하면 데이터도 사라지나요?

A. 릴리스가 만든 리소스는 삭제됩니다. StatefulSet이 만든 PVC는 쿠버네티스 기본 동작상 남는 경우가 많지만, 차트가 PVC를 직접 템플릿으로 만들었다면 함께 삭제될 수 있습니다. 중요한 데이터가 있는 릴리스는 삭제 전에 백업과 PV(PersistentVolume)의 회수 정책(reclaimPolicy)을 확인합니다.

### Q. 도입 전 체크리스트가 있나요?

- `values.schema.json`으로 값 형식을 검증하는가
- CI에서 `helm lint`와 `helm template` 렌더링 검증을 돌리는가
- 이미지 태그를 `latest`가 아닌 고정 태그나 다이제스트로 쓰는가
- 외부 차트와 의존성 버전을 고정하고 내부에서 검토했는가
- `--atomic`과 readiness probe가 함께 설정되어 실패 판정이 정확한가
- 비밀 값을 값 파일에 넣지 않고 외부 비밀 관리와 연결했는가
- CRD 갱신 절차와 롤백 불가 항목(DB 스키마 등)을 문서화했는가
- `--history-max`로 이력 크기를 제한했는가

## 마무리

Helm의 핵심은 "템플릿과 값을 합쳐 매니페스트를 만들고, 그 설치 결과를 이름 붙은 릴리스로 기록해 업그레이드와 롤백을 가능하게 한다"는 것입니다. 이 구조 덕분에 한 벌의 차트로 여러 환경을 일관되게 배포할 수 있습니다. 반대로 템플릿 복잡도, 값 우선순위, CRD와 시크릿 취급, 롤백이 되돌리지 못하는 것들을 이해하지 못하면 오히려 장애 원인이 됩니다. 처음에는 작은 차트 하나로 `lint`, `template`, `upgrade --install --atomic`, `rollback`을 시험 클러스터에서 직접 돌려 보고, 팀의 값 규칙과 CI 검증을 갖춘 뒤 운영에 넓히길 권합니다.

<h3 class="references-heading">참고 자료</h3>

- [Helm 공식 문서](https://helm.sh/docs/)
- [Helm: Chart Template Guide](https://helm.sh/docs/chart_template_guide/)
- [Helm: Charts (구조와 Chart.yaml)](https://helm.sh/docs/topics/charts/)
- [Helm: Chart Hooks](https://helm.sh/docs/topics/charts_hooks/)
- [Helm: Registries (OCI 지원)](https://helm.sh/docs/topics/registries/)
- [Helm: Provenance and Integrity](https://helm.sh/docs/topics/provenance/)
- [Helm: Best Practices — Custom Resource Definitions](https://helm.sh/docs/chart_best_practices/custom_resource_definitions/)
- [Kubernetes 공식 문서: Objects In Kubernetes](https://kubernetes.io/docs/concepts/overview/working-with-objects/)
- [Semantic Versioning 2.0.0](https://semver.org/)
