---
layout: post
title: "쿠버네티스 영구 스토리지 입문: PV·PVC·StorageClass·CSI와 볼륨 스냅샷으로 데이터 지키기"
categories: [Infrastructure]
tags: [infrastructure, kubernetes, persistent-volume, pvc, storageclass, csi, volumesnapshot, statefulset, storage]
description: "쿠버네티스에서 Pod가 사라져도 데이터를 남기는 PersistentVolume·PersistentVolumeClaim·StorageClass의 관계, CSI 드라이버의 역할, 동적 프로비저닝과 WaitForFirstConsumer 바인딩, 접근 모드와 reclaimPolicy 함정, 볼륨 확장과 VolumeSnapshot 복원까지 YAML과 kubectl 예시로 처음 접하는 독자도 따라 할 수 있게 설명합니다."
---

## 먼저 답하기

### Q. 쿠버네티스에서 "영구 스토리지"는 무엇이고 왜 따로 배워야 하나요?

A. 쿠버네티스(Kubernetes, 컨테이너 오케스트레이션 플랫폼)의 Pod(파드, 컨테이너를 담는 최소 실행 단위)는 언제든 지워지고 다른 노드(node, 컨테이너가 실제로 도는 서버)에서 다시 만들어질 수 있는 소모품입니다. 컨테이너 안에 쓴 파일은 컨테이너가 재시작되면 사라지는 것이 기본 동작입니다. 데이터베이스나 업로드 파일처럼 Pod보다 오래 살아야 하는 데이터를 위해 쿠버네티스는 "Pod의 수명과 분리된 저장소"를 선언하는 리소스를 따로 둡니다. 그 중심이 PersistentVolume(PV, 영구 볼륨), PersistentVolumeClaim(PVC, 볼륨 요청서), StorageClass(스토리지 클래스, 볼륨을 만드는 방식의 템플릿)입니다. 이 글은 공식 문서를 바탕으로 개념과 절차를 정리한 학습 자료이며, 본문의 YAML과 명령은 제가 실제 클러스터에서 실행해 얻은 결과가 아니라 문서의 구조를 따른 예시입니다. 적용 전에 사용 중인 쿠버네티스 버전과 스토리지 드라이버의 문서와 대조해야 합니다.

### Q. PV, PVC, StorageClass는 서로 어떤 관계인가요?

A. 식당에 비유하면 PV는 "실제로 존재하는 테이블", PVC는 "4인석 하나 주세요라는 예약 요청", StorageClass는 "창가석·룸·바 같은 좌석 종류와 배정 규칙"입니다. 개발자는 PVC에 필요한 용량과 접근 방식만 적고, 클러스터가 그 요청에 맞는 PV를 연결(binding, 바인딩)합니다. StorageClass가 있으면 PV를 사람이 미리 만들지 않아도 PVC가 생기는 순간 저장소가 자동으로 만들어집니다. 세 리소스의 역할 분담은 아래 「핵심 리소스: PV, PVC, StorageClass」 절에서 YAML로 확인합니다.

### Q. CSI는 무엇이고 StorageClass와 무슨 관계인가요?

A. CSI(Container Storage Interface, 컨테이너 스토리지 인터페이스)는 쿠버네티스 같은 오케스트레이터와 스토리지 제품이 대화하는 표준 규격입니다. 예전에는 스토리지 연동 코드가 쿠버네티스 본체 안에 들어 있었지만, 지금은 스토리지 업체가 CSI 드라이버(driver, 규격을 구현한 프로그램)를 따로 배포하고 쿠버네티스가 그 드라이버에 "볼륨을 만들어라, 이 노드에 붙여라"라고 요청하는 구조로 바뀌었습니다. StorageClass의 `provisioner` 필드가 어느 CSI 드라이버를 쓸지 가리킵니다. 이 구조는 아래 「CSI: 쿠버네티스와 스토리지를 잇는 표준 규격」 절에서 다룹니다.

### Q. 스냅샷만 찍어 두면 백업이 끝난 건가요?

A. 아닙니다. VolumeSnapshot(볼륨 스냅샷)은 특정 시점의 볼륨 상태를 저장 장치 기능으로 빠르게 기록해 두는 수단이며, 같은 스토리지 시스템 안에 남아 있다면 그 시스템이 통째로 망가질 때 함께 사라질 수 있습니다. 또 스냅샷 시점에 데이터베이스가 쓰기를 마치지 않았다면 "전원이 갑자기 꺼진 시점"과 같은 상태(crash-consistent, 충돌 일관성)로 복원됩니다. 백업으로 쓰려면 별도 위치로 복제하고, 복원 훈련을 해 보아야 합니다. 이 한계는 아래 「VolumeSnapshot으로 시점 복사본 만들기」 절과 「한계와 적용 기준 Q&A」 절에서 구체적으로 설명합니다.

### Q. 입문자가 가장 먼저 조심할 함정은 무엇인가요?

A. 세 가지입니다. 첫째, 동적으로 만든 볼륨의 기본 회수 정책(reclaimPolicy)이 `Delete`여서 PVC를 지우면 실제 디스크까지 함께 지워질 수 있다는 점입니다. 둘째, 접근 모드 `ReadWriteOnce`를 "Pod 하나만"으로 오해하는 점입니다. 실제 의미는 "한 노드에서 읽기·쓰기 마운트"입니다. 셋째, 볼륨이 특정 가용 영역(availability zone, 데이터센터 내 물리적으로 분리된 구역)에 묶이는 스토리지에서 Pod가 다른 영역으로 스케줄되어 영원히 Pending에 머무는 문제입니다. 각각 아래 「회수 정책과 삭제 사고 막기」, 「접근 모드와 StatefulSet」, 「바인딩 시점과 가용 영역」 절에서 다룹니다.

## 먼저 알아둘 기반 기술

이 절은 본문을 읽는 데 필요한 지식을 가장 밑바닥(저장 장치와 파일시스템)에서부터 쌓아 올립니다. 각 소절 끝에는 그 개념이 본문의 어느 절로 이어지는지 적었고, 마지막에 연결 지도를 표로 정리했습니다. 이미 아는 소절은 건너뛰어도 됩니다.

### 블록 장치, 파일시스템, 마운트

블록 장치(block device)는 디스크처럼 고정 크기 조각(블록)을 번호로 읽고 쓰는 저장 장치입니다. 클라우드의 EBS나 Persistent Disk, 서버에 꽂은 NVMe SSD가 모두 블록 장치로 보입니다. 블록 장치 자체는 "번호 붙은 빈 칸의 나열"일 뿐이라서, 그 위에 파일과 디렉터리라는 구조를 입히는 파일시스템(filesystem, 예: ext4, XFS)을 만들어야 사람이 쓰는 파일 경로로 접근할 수 있습니다. 서랍장(블록 장치)에 칸막이와 라벨(파일시스템)을 붙여야 "양말은 둘째 칸"처럼 찾을 수 있는 것과 같습니다.

마운트(mount)는 파일시스템을 디렉터리 트리의 특정 경로에 연결하는 동작입니다. 리눅스에서 `mount /dev/sdb1 /data`를 실행하면 `/data` 아래에서 그 디스크의 파일이 보입니다. 파일 단위로 네트워크를 통해 공유하는 NFS(Network File System) 같은 파일 스토리지는 블록 장치가 아니라 이미 파일시스템인 형태로 마운트됩니다.

이 개념이 이 글에 필요한 이유는, 쿠버네티스가 "볼륨을 Pod에 연결한다"고 말할 때 실제로는 노드에서 블록 장치를 붙이고, 필요하면 파일시스템을 만들고, 컨테이너 경로에 마운트하는 일을 하기 때문입니다. 이 개념은 아래 「CSI: 쿠버네티스와 스토리지를 잇는 표준 규격」 절에서 드라이버가 수행하는 단계로, 「볼륨 확장은 어디까지 되는가」 절에서 디스크 크기와 파일시스템 크기가 따로 늘어나야 하는 이유로 쓰입니다.

### 컨테이너 파일시스템의 휘발성과 Pod 수명

컨테이너는 이미지(image, 실행에 필요한 파일 묶음) 위에 얇은 쓰기 가능 계층을 얹어 실행됩니다. 이 쓰기 계층은 컨테이너와 운명을 같이해서, 컨테이너가 재시작되거나 Pod가 삭제되면 사라집니다. 쿠버네티스에는 `emptyDir`처럼 Pod가 살아 있는 동안만 유지되는 임시 볼륨도 있는데, 이것도 Pod가 노드에서 제거되면 함께 지워집니다. 호텔 객실의 서랍에 둔 짐은 체크아웃하면 치워지지만, 별도 보관소에 맡긴 짐은 객실과 상관없이 남는 것과 같습니다.

또 Pod는 노드 장애나 업데이트로 다른 노드에 새로 만들어질 수 있습니다. 새 Pod는 이름이 같아도 전혀 다른 컨테이너이므로, 이전 Pod가 로컬에 쓴 파일을 볼 수 없습니다. 그래서 "Pod와 별개로 존재하는 저장소"를 선언하고, 새 Pod가 그것을 다시 붙잡도록 하는 장치가 필요합니다.

이 개념은 아래 「왜 Pod 안의 디스크로는 부족한가」 절의 출발점이며, 「접근 모드와 StatefulSet」 절에서 Pod가 재생성되어도 같은 볼륨을 다시 쓰는 방법으로 이어집니다.

### 선언형 API와 컨트롤러

쿠버네티스는 "무엇을 원하는지"를 YAML로 선언하면, 컨트롤러(controller, 선언된 상태와 현재 상태의 차이를 계속 줄이는 프로그램)가 그 상태에 맞추는 방식으로 동작합니다. 온도 조절기에 희망 온도를 설정해 두면 현재 온도를 재면서 난방을 켰다 끄는 것과 같습니다. PVC를 만드는 것은 "이런 저장소가 필요하다"는 선언이고, PV 컨트롤러와 CSI 프로비저너(provisioner, 볼륨 생성기)가 그 선언을 현실로 만듭니다.

이 방식에서는 선언이 곧 계약이므로, 선언을 지우는 행위가 곧 현실의 삭제로 이어질 수 있습니다. PVC를 지우면 정책에 따라 연결된 디스크까지 지워지는 것이 대표적입니다. 또 선언이 만족되지 않으면 오류가 터지는 대신 리소스가 `Pending` 같은 상태로 조용히 대기합니다.

이 개념은 아래 「동적 프로비저닝 실습」 절에서 PVC 하나로 디스크가 만들어지는 과정으로, 「회수 정책과 삭제 사고 막기」 절에서 삭제의 전파 방식으로, 「바인딩이 멈췄을 때 점검 절차」 절에서 `Pending` 이유를 읽는 방법으로 쓰입니다.

### 노드, 가용 영역, 스케줄링 제약

쿠버네티스 스케줄러(scheduler, Pod를 어느 노드에 둘지 정하는 구성 요소)는 CPU·메모리 요청량과 노드 라벨(label, 이름표) 같은 조건을 보고 Pod를 배치합니다. 클라우드에서는 노드들이 가용 영역(AZ)별로 나뉘어 있고, 블록 디스크는 보통 만들어진 영역 안의 노드에만 붙일 수 있습니다. 서울 A구역에 만든 디스크를 B구역 서버에 꽂을 수 없는 것과 같습니다.

이 사실 때문에 "디스크가 먼저 만들어지고 나중에 Pod가 다른 영역에 배치되는" 순서가 문제를 만듭니다. 스케줄러가 볼륨 위치를 고려하도록 하는 설정과 디스크 생성 시점을 늦추는 설정이 이 글의 중요한 주제입니다.

이 개념은 아래 「바인딩 시점과 가용 영역」 절에서 `WaitForFirstConsumer`의 필요성으로, 「바인딩이 멈췄을 때 점검 절차」 절에서 `node affinity` 충돌을 읽는 방법으로 이어집니다.

### 기반 개념과 본문 연결 지도

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
| --- | --- | --- |
| 블록 장치·파일시스템·마운트 | CSI: 쿠버네티스와 스토리지를 잇는 표준 규격 | 드라이버가 디스크를 붙이고 포맷하고 마운트하는 단계를 이해하는 바탕 |
| 블록 장치·파일시스템·마운트 | 볼륨 확장은 어디까지 되는가 | 디스크 확장과 파일시스템 확장이 별개 단계인 이유 |
| 컨테이너 파일시스템의 휘발성 | 왜 Pod 안의 디스크로는 부족한가 | 영구 스토리지가 필요한 출발점 |
| Pod 수명과 재생성 | 접근 모드와 StatefulSet | Pod가 바뀌어도 같은 볼륨을 다시 연결하는 방법 |
| 선언형 API와 컨트롤러 | 동적 프로비저닝 실습 | PVC 선언 하나로 PV가 자동 생성되는 과정 |
| 선언형 API와 컨트롤러 | 회수 정책과 삭제 사고 막기 | 선언 삭제가 실제 디스크 삭제로 전파되는 규칙 |
| 가용 영역·스케줄링 제약 | 바인딩 시점과 가용 영역 | 디스크 생성 시점을 Pod 배치 이후로 미루는 이유 |
| 가용 영역·스케줄링 제약 | 바인딩이 멈췄을 때 점검 절차 | Pending 원인으로 영역 불일치를 찾는 기준 |

## 왜 Pod 안의 디스크로는 부족한가

앞서 기반 기술에서 본 컨테이너 파일시스템의 휘발성을 실제 업무에 대입해 보겠습니다. 쿠버네티스에서 PostgreSQL이나 MySQL 같은 데이터베이스를 직접 운영하거나, 사용자 업로드 파일을 Pod 안 디렉터리에 저장하는 서비스를 생각해 봅니다. 이 Pod가 노드 점검으로 다른 노드에 옮겨지는 순간, 컨테이너 쓰기 계층에 있던 데이터는 사라집니다. "분명 저장했는데 배포하고 나니 없다"는 증상이 이렇게 생깁니다.

쿠버네티스 볼륨(volume)은 Pod 정의에 붙이는 저장소 연결 선언입니다. `emptyDir`은 Pod 수명 동안의 스크래치 공간이고, `hostPath`는 노드의 디렉터리를 그대로 연결합니다. `hostPath`는 데이터가 특정 노드에 묶이고 노드 파일시스템에 대한 접근을 열어 주므로, 보안과 이동성 모두에서 운영용으로는 권장되지 않는 방식입니다. 영구 저장이 필요하면 Pod 정의 안에 디스크 정보를 직접 적는 대신, 별도 리소스를 거쳐 간접적으로 참조하도록 만듭니다.

| 방식 | 데이터 수명 | 노드 이동 시 | 주된 용도 |
| --- | --- | --- | --- |
| 컨테이너 쓰기 계층 | 컨테이너 | 사라짐 | 일시적 캐시, 임시 파일 |
| emptyDir | Pod | Pod 삭제와 함께 사라짐 | 컨테이너 간 공유 스크래치 공간 |
| hostPath | 노드 디렉터리 | 다른 노드에서는 보이지 않음 | 노드 에이전트 등 특수 목적 |
| PersistentVolume | Pod와 독립 | 같은 볼륨을 새 Pod가 다시 연결 | 데이터베이스, 업로드, 상태 저장 서비스 |

이처럼 영구 볼륨은 "Pod가 아닌 클러스터가 저장소의 주인"이 되는 구조입니다. 그렇다면 어떤 리소스들이 이 소유권을 나눠 갖는지를 다음 절에서 한 장의 그림으로 먼저 보겠습니다.

## 전체 구조 한눈에 보기

<figure class="article-figure"><img src="{{ '/assets/images/kubernetes-pv-pvc-csi-snapshot-flow.svg' | relative_url }}" alt="Pod가 PVC를 참조하고 StorageClass가 CSI 드라이버를 통해 PV와 실제 디스크를 만들며 VolumeSnapshot이 그 볼륨의 시점 복사본을 만들어 새 PVC로 복원하는 구조"><figcaption>쿠버네티스 영구 스토리지의 요청·생성·연결·스냅샷 흐름. 이미지 출처: 직접 제작</figcaption></figure>

그림을 왼쪽에서 오른쪽으로 읽습니다. 애플리케이션 개발자는 Pod에서 PVC를 이름으로 참조합니다. PVC는 StorageClass를 지목하고, StorageClass의 `provisioner`가 가리키는 CSI 드라이버가 실제 스토리지(클라우드 디스크나 스토리지 어레이)에 볼륨을 만듭니다. 만들어진 볼륨은 PV 객체로 쿠버네티스에 등록되어 PVC와 1대1로 묶입니다. 그림 아래쪽 VolumeSnapshot은 이 볼륨의 한 시점 복사본을 만들고, 그 복사본을 `dataSource`로 지정한 새 PVC가 같은 내용의 새 볼륨을 만듭니다.

핵심은 책임의 분리입니다. 개발자는 "얼마나, 어떤 방식으로"만 선언하고, 어떤 제품이 어떻게 디스크를 만드는지는 StorageClass와 CSI 드라이버를 관리하는 클러스터 운영자의 몫입니다. 아래부터 각 리소스를 YAML로 하나씩 열어 봅니다.

## 핵심 리소스: PV, PVC, StorageClass

### PersistentVolume: 실제 저장소의 쿠버네티스 쪽 표지판

PV는 클러스터가 관리하는 저장소 한 조각을 나타내는 클러스터 범위 리소스입니다. 네임스페이스(namespace, 리소스를 나누는 논리적 칸막이)에 속하지 않으며, 용량, 접근 모드, 회수 정책, 실제 스토리지를 가리키는 정보(CSI 드라이버 이름과 볼륨 ID)를 담습니다. 사람이 직접 만드는 방식을 정적 프로비저닝(static provisioning)이라 하고, 아래에서 볼 StorageClass로 자동 생성하는 방식을 동적 프로비저닝(dynamic provisioning)이라 합니다.

```yaml
# 정적 프로비저닝 예시: NFS 서버의 경로를 PV로 등록(서버 주소와 경로는 가상의 값)
apiVersion: v1
kind: PersistentVolume
metadata:
  name: pv-nfs-reports
spec:
  capacity:
    storage: 50Gi
  accessModes:
    - ReadWriteMany
  persistentVolumeReclaimPolicy: Retain
  storageClassName: ""        # StorageClass 없이 수동으로 연결
  nfs:
    server: 10.0.0.20
    path: /exports/reports
```

### PersistentVolumeClaim: 개발자가 쓰는 요청서

PVC는 네임스페이스 안에서 만드는 요청서로, 필요한 용량·접근 모드·StorageClass를 적습니다. 클러스터는 이 조건을 만족하는 PV를 찾아 바인딩하거나, StorageClass가 있으면 새로 만듭니다. Pod는 PVC의 이름만 알면 되고, 뒤에 어떤 디스크가 있는지는 몰라도 됩니다. 이 간접 참조가 이식성(portability, 환경이 바뀌어도 같은 선언이 동작하는 성질)의 핵심입니다.

```yaml
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: pg-data
  namespace: shop
spec:
  accessModes:
    - ReadWriteOnce
  resources:
    requests:
      storage: 20Gi
  storageClassName: fast-ssd
```

```yaml
# Pod에서 PVC 참조
apiVersion: v1
kind: Pod
metadata:
  name: pg
  namespace: shop
spec:
  containers:
    - name: postgres
      image: postgres:16
      env:
        - name: POSTGRES_PASSWORD
          valueFrom:
            secretKeyRef: { name: pg-secret, key: password }
        - name: PGDATA
          value: /var/lib/postgresql/data/pgdata
      volumeMounts:
        - name: data
          mountPath: /var/lib/postgresql/data
  volumes:
    - name: data
      persistentVolumeClaim:
        claimName: pg-data
```

위 예시에서 `PGDATA`를 마운트 경로의 하위 디렉터리로 지정한 이유는, 새 파일시스템 루트에 `lost+found` 디렉터리가 있으면 PostgreSQL 초기화가 "디렉터리가 비어 있지 않다"며 실패할 수 있기 때문입니다. 이런 세부는 이미지마다 다르므로 해당 이미지 문서를 확인해야 합니다.

### StorageClass: 볼륨을 만드는 방식의 템플릿

StorageClass는 "이 이름으로 요청이 오면 이 드라이버로, 이 파라미터로 볼륨을 만든다"는 규칙입니다. 클러스터 운영자가 `fast-ssd`, `standard-hdd`, `shared-nfs`처럼 이름과 성격을 정해 두면 개발자는 이름만 고르면 됩니다.

```yaml
apiVersion: storage.k8s.io/v1
kind: StorageClass
metadata:
  name: fast-ssd
provisioner: ebs.csi.aws.com        # 사용하는 CSI 드라이버 이름(환경마다 다름)
parameters:
  type: gp3                          # 드라이버가 해석하는 파라미터
reclaimPolicy: Delete                # 동적 생성 볼륨의 기본값과 같음
volumeBindingMode: WaitForFirstConsumer
allowVolumeExpansion: true
```

`parameters`의 키와 값은 드라이버마다 전혀 다르므로 위 예시의 `type: gp3`는 AWS EBS CSI 드라이버를 가정한 값입니다. 다른 클라우드나 온프레미스 스토리지에서는 해당 드라이버 문서를 따라야 합니다. 클러스터에는 기본 StorageClass를 하나 지정해 둘 수 있으며, PVC에서 `storageClassName`을 생략하면 기본 클래스가 쓰입니다. 반대로 `storageClassName: ""`처럼 빈 문자열을 적으면 "기본 클래스를 쓰지 않고 정적으로 미리 만든 PV에만 바인딩하겠다"는 뜻이 됩니다.

| 리소스 | 범위 | 누가 만드는가 | 담는 정보 |
| --- | --- | --- | --- |
| PV | 클러스터 | 운영자 또는 프로비저너 | 실제 볼륨 위치, 용량, 접근 모드, 회수 정책 |
| PVC | 네임스페이스 | 개발자 | 필요 용량, 접근 모드, StorageClass 이름 |
| StorageClass | 클러스터 | 운영자 | 드라이버, 파라미터, 회수 정책, 바인딩 모드, 확장 허용 |

이 표를 보면 한 가지 질문이 남습니다. StorageClass의 `provisioner`가 가리키는 CSI 드라이버는 정확히 무엇을 하는 프로그램일까요? 다음 절에서 설명합니다.

## CSI: 쿠버네티스와 스토리지를 잇는 표준 규격

앞서 기반 기술에서 본 블록 장치·파일시스템·마운트의 세 단계를 누가 담당하는지가 CSI의 구조입니다. CSI 드라이버는 크게 두 부분으로 배포됩니다. 컨트롤러 부분(보통 Deployment로 실행)은 스토리지 API를 호출해 볼륨을 만들고 지우고, 노드에 붙이고(attach) 떼며(detach), 스냅샷을 만듭니다. 노드 부분(보통 DaemonSet, 모든 노드에 하나씩 실행하는 방식)은 해당 노드에서 볼륨을 파일시스템으로 포맷하고 컨테이너가 볼 경로에 마운트합니다. 쿠버네티스 쪽에는 `external-provisioner`, `external-attacher`, `external-snapshotter`, `external-resizer` 같은 보조 컨테이너(사이드카, sidecar)가 있어 쿠버네티스 API의 변화를 지켜보다가 CSI 규격의 호출로 번역해 줍니다.

| 단계 | 담당 | 하는 일 |
| --- | --- | --- |
| 생성 | 컨트롤러 + external-provisioner | PVC를 보고 스토리지에 볼륨 생성, PV 등록 |
| 연결(attach) | 컨트롤러 + external-attacher | 볼륨을 대상 노드에 연결 |
| 마운트 | 노드 플러그인 | 필요 시 포맷 후 Pod 경로에 마운트 |
| 확장 | external-resizer + 노드 플러그인 | 디스크 확장, 파일시스템 확장 |
| 스냅샷 | external-snapshotter | VolumeSnapshot을 스토리지의 스냅샷 호출로 변환 |

CSI 덕분에 쿠버네티스는 스토리지 제품이 늘어도 본체를 고치지 않고, 스토리지 업체는 쿠버네티스 릴리스 주기와 무관하게 드라이버를 갱신할 수 있습니다. 대신 운영자는 드라이버 버전, 지원 기능(확장·스냅샷·복제·접근 모드)을 직접 확인해야 합니다. 같은 `ReadWriteMany`라고 적어도 드라이버가 지원하지 않으면 볼륨이 만들어지지 않습니다. 현재 클러스터에 설치된 드라이버는 다음 명령으로 확인합니다.

```bash
# 설치된 CSI 드라이버와 지원 정보 확인
kubectl get csidrivers
kubectl get storageclass
kubectl get pods -A | grep -i csi
```

```text
# 출력 형식 예시(드라이버와 환경마다 다름)
NAME              ATTACHREQUIRED   PODINFOONMOUNT   STORAGECAPACITY
ebs.csi.aws.com   true             false            false
```

## 동적 프로비저닝 실습

이제 PVC 한 장으로 디스크가 만들어지는 과정을 따라가 봅니다. 아래 순서는 개념을 확인하기 위한 예시이며, 어느 환경에서든 기본 StorageClass와 동작하는 CSI 드라이버가 있어야 재현됩니다.

```bash
# 1) 사용 가능한 StorageClass와 기본 클래스(default) 표시 확인
kubectl get storageclass

# 2) PVC 생성
kubectl apply -f pvc.yaml

# 3) 상태 확인: Pending → Bound
kubectl get pvc pg-data -n shop
kubectl get pv

# 4) 이벤트로 진행 상황 읽기
kubectl describe pvc pg-data -n shop
```

```text
# 정상 흐름의 형태 예시
NAME      STATUS   VOLUME                                     CAPACITY   ACCESS MODES   STORAGECLASS   AGE
pg-data   Bound    pvc-3f1c...(자동 생성된 PV 이름)            20Gi       RWO            fast-ssd       12s
```

`Bound`는 PVC와 PV가 서로를 가리키며 묶였다는 뜻입니다. 바인딩은 1대1이며, 한 PV가 두 PVC에 동시에 묶이지 않습니다. 이 PVC를 참조하는 Pod를 만들면 스케줄러가 노드를 정하고, 드라이버가 그 노드에 디스크를 붙이고 마운트합니다. 이 흐름이 선언형 API의 장점이지만, 선언이 만족되지 않으면 오류 대신 대기 상태로 머문다는 단점도 함께 가집니다. 다음 절에서 가장 흔한 대기 원인인 바인딩 시점을 봅니다.

## 바인딩 시점과 가용 영역

StorageClass의 `volumeBindingMode`는 두 값을 가집니다. `Immediate`는 PVC가 만들어지는 즉시 볼륨을 만들고 바인딩하며, `WaitForFirstConsumer`는 이 PVC를 쓰는 Pod가 실제로 스케줄될 때까지 볼륨 생성을 미룹니다. 앞서 기반 기술에서 본 가용 영역 제약을 떠올려 보면 차이가 분명해집니다.

`Immediate`에서는 Pod가 어디에 배치될지 모르는 상태에서 디스크가 먼저 특정 영역(예: A)에 만들어집니다. 이후 스케줄러가 CPU 여유가 있는 B 영역 노드에 Pod를 두려 해도, 볼륨은 A 영역 노드에만 붙을 수 있으므로 배치가 어긋나 Pod가 `Pending`에 머물 수 있습니다. `WaitForFirstConsumer`에서는 스케줄러가 Pod의 다른 조건(리소스, 어피니티, 톨러레이션)과 함께 볼륨 위치를 고려해 노드를 먼저 정하고, 그 노드가 속한 영역에 디스크를 만듭니다.

| 항목 | Immediate | WaitForFirstConsumer |
| --- | --- | --- |
| 볼륨 생성 시점 | PVC 생성 즉시 | Pod가 스케줄된 뒤 |
| 위치 결정 | 스토리지 드라이버 기본 판단 | 선택된 노드의 영역 |
| 영역 제약이 있는 디스크 | 스케줄 불일치 위험 | 위험 낮음 |
| PVC만 만들고 Pod는 아직 없을 때 | 곧바로 Bound | Pending(정상 대기) |
| 적합한 경우 | 위치 제약이 없는 NFS 등 | 영역에 묶이는 블록 스토리지 |

`WaitForFirstConsumer`에서는 Pod 없이 PVC만 만들면 `Pending`으로 보이는 것이 정상입니다. 이를 오류로 오해해 PVC를 지웠다 다시 만드는 실수를 하기 쉬워, 이벤트에 `waiting for first consumer to be created before binding`이 보이는지 먼저 확인해야 합니다. 이 설정은 이미 만들어진 StorageClass에서는 바꿀 수 없는 필드이므로, 바꾸려면 새 클래스를 만들어 이후 PVC부터 사용해야 합니다.

## 접근 모드와 StatefulSet

접근 모드(access mode)는 볼륨을 누가 어떻게 마운트할 수 있는지를 나타냅니다. 이름이 비슷해서 자주 오해합니다.

| 접근 모드 | 약어 | 실제 의미 | 흔한 오해 |
| --- | --- | --- | --- |
| ReadWriteOnce | RWO | 한 노드가 읽기·쓰기로 마운트 | "Pod 하나만"이 아님. 같은 노드의 여러 Pod는 가능 |
| ReadOnlyMany | ROX | 여러 노드가 읽기 전용으로 마운트 | 쓰기는 불가 |
| ReadWriteMany | RWX | 여러 노드가 읽기·쓰기로 마운트 | 모든 드라이버가 지원하는 것은 아님 |
| ReadWriteOncePod | RWOP | 클러스터 전체에서 Pod 하나만 읽기·쓰기 | 단일 Pod 보장이 필요할 때 사용 |

`ReadWriteOnce`로 만든 블록 디스크를 쓰는 Deployment를 두 개 이상의 복제본(replica)으로 늘리면, 복제본이 서로 다른 노드에 배치될 때 두 번째 Pod가 볼륨을 붙이지 못해 멈추는 일이 생깁니다. 롤링 업데이트(새 Pod를 먼저 띄우고 옛 Pod를 나중에 내리는 방식) 중에도 새 Pod가 다른 노드에 뜨면 같은 이유로 대기합니다. 이런 상태 저장 워크로드에는 보통 Deployment가 아니라 StatefulSet을 씁니다.

StatefulSet은 Pod마다 고정된 이름과 순번(`db-0`, `db-1`)을 부여하고, `volumeClaimTemplates`로 Pod마다 전용 PVC를 자동으로 만들어 줍니다. Pod `db-0`가 지워져 다시 만들어지면 같은 이름의 PVC(`data-db-0`)를 다시 붙잡습니다. 앞서 기반 기술에서 본 "Pod는 바뀌어도 저장소는 같은 것을 다시 쓴다"는 요구를 직접 구현하는 구조입니다.

```yaml
apiVersion: apps/v1
kind: StatefulSet
metadata:
  name: db
  namespace: shop
spec:
  serviceName: db
  replicas: 2
  selector:
    matchLabels: { app: db }
  template:
    metadata:
      labels: { app: db }
    spec:
      containers:
        - name: mysql
          image: mysql:8.4
          env:
            - name: MYSQL_ROOT_PASSWORD
              valueFrom:
                secretKeyRef: { name: db-secret, key: root-password }
          volumeMounts:
            - name: data
              mountPath: /var/lib/mysql
  volumeClaimTemplates:
    - metadata:
        name: data
      spec:
        accessModes: ["ReadWriteOnce"]
        storageClassName: fast-ssd
        resources:
          requests:
            storage: 30Gi
```

주의할 점이 있습니다. 위 StatefulSet은 저장소를 붙여 줄 뿐, MySQL 두 인스턴스 사이의 복제(replication)나 장애 조치(failover)를 설정해 주지 않습니다. 데이터베이스의 고가용성은 데이터베이스 자체의 기능이나 오퍼레이터(operator, 특정 소프트웨어의 운영 지식을 코드로 담은 쿠버네티스 컨트롤러)가 맡아야 합니다. 또 StatefulSet을 지울 때 PVC가 자동으로 지워지는지는 `persistentVolumeClaimRetentionPolicy` 설정에 달려 있으며, 기본은 삭제하지 않고 남겨 두는 쪽입니다. 지원 여부와 기본값은 사용 중인 버전의 문서로 확인해야 합니다.

## 회수 정책과 삭제 사고 막기

PVC가 지워지면 연결된 PV와 실제 디스크는 어떻게 될까요? 이를 정하는 것이 `persistentVolumeReclaimPolicy`(StorageClass에서는 `reclaimPolicy`)입니다. 앞서 기반 기술에서 본 "선언의 삭제가 현실의 삭제로 전파된다"는 성질이 가장 위험하게 드러나는 지점입니다.

| 정책 | PVC 삭제 후 PV·디스크 | 적합한 경우 | 주의 |
| --- | --- | --- | --- |
| Delete | PV와 실제 디스크가 함께 삭제 | 개발·테스트, 재생성 가능한 데이터 | 동적 생성 볼륨의 기본값. 실수 삭제 시 데이터 소실 |
| Retain | PV와 디스크가 남고 `Released` 상태 | 운영 데이터, 감사·복구 필요 | 재사용하려면 운영자가 수동으로 정리해야 함 |

운영 데이터를 담는 StorageClass는 `Retain`으로 따로 만드는 것이 일반적인 안전 장치입니다. 이미 만들어진 PV의 정책은 다음처럼 바꿀 수 있습니다.

```bash
# 중요한 PV의 회수 정책을 Retain으로 변경
kubectl patch pv <pv-name> -p '{"spec":{"persistentVolumeReclaimPolicy":"Retain"}}'

# 확인
kubectl get pv <pv-name> -o jsonpath='{.spec.persistentVolumeReclaimPolicy}{"\n"}'
```

`Retain` 정책 아래 PVC를 지우면 PV는 `Released`로 바뀌지만 이전 PVC 정보(`claimRef`)가 남아 있어 새 PVC가 자동으로 연결되지 않습니다. 데이터를 되살려 새 PVC에 붙이려면 `claimRef`를 정리하는 수동 절차가 필요합니다. 또 쿠버네티스는 사용 중인 PVC가 Pod에 마운트된 동안 삭제 요청이 와도 바로 지우지 않고 `kubernetes.io/pvc-protection`이라는 보호 장치(finalizer, 삭제를 막는 표식)로 대기시킵니다. 이 보호는 "사용 중 삭제"를 막을 뿐 "의도한 삭제"를 막지는 못하므로, 네임스페이스 통째 삭제나 GitOps 도구의 자동 정리(prune)가 PVC를 지우는 경로를 함께 점검해야 합니다.

## 볼륨 확장은 어디까지 되는가

데이터가 늘어 디스크가 가득 차 가면 PVC의 `requests.storage` 값을 키워 용량을 늘릴 수 있습니다. 단, StorageClass에 `allowVolumeExpansion: true`가 있고 CSI 드라이버가 확장을 지원해야 합니다. 앞서 기반 기술에서 본 대로 디스크(블록 장치) 크기를 늘리는 단계와 그 위 파일시스템 크기를 늘리는 단계가 따로 있어, 두 단계가 모두 끝나야 Pod 안에서 `df`에 늘어난 용량이 보입니다.

```bash
# 20Gi → 50Gi 확장 요청
kubectl patch pvc pg-data -n shop \
  -p '{"spec":{"resources":{"requests":{"storage":"50Gi"}}}}'

# 진행 상태 확인: Conditions에 FileSystemResizePending 등이 보일 수 있음
kubectl describe pvc pg-data -n shop

# Pod 안에서 실제 파일시스템 크기 확인
kubectl exec -n shop pg -- df -h /var/lib/postgresql/data
```

확장은 늘리는 방향만 지원하며 줄이는 것은 지원하지 않습니다. 따라서 처음부터 지나치게 크게 잡아 비용을 낭비하는 것도, 너무 작게 잡아 긴급 확장을 반복하는 것도 좋지 않습니다. 스토리지 종류에 따라 확장 직후 일정 시간 동안 추가 확장이 제한되는 경우도 있으므로 드라이버 문서를 확인합니다. 실행 중인 Pod를 재시작하지 않고 파일시스템까지 확장할 수 있는지(온라인 확장)도 드라이버와 파일시스템에 따라 다릅니다.

## VolumeSnapshot으로 시점 복사본 만들기

VolumeSnapshot은 PVC가 가리키는 볼륨의 특정 시점 복사본을 만드는 API입니다. 구조는 PV·PVC·StorageClass와 닮았습니다. `VolumeSnapshot`(요청서, 네임스페이스 범위), `VolumeSnapshotContent`(실제 스냅샷을 나타내는 클러스터 범위 리소스), `VolumeSnapshotClass`(스냅샷을 만드는 방식의 템플릿)가 각각 PVC·PV·StorageClass에 대응합니다. 이 API는 쿠버네티스 기본 설치에 포함되지 않는 CRD(Custom Resource Definition, 쿠버네티스에 새 리소스 종류를 추가하는 확장)와 snapshot-controller를 클러스터 운영자가 따로 설치해야 하며, CSI 드라이버가 스냅샷 기능을 지원해야 합니다.

```yaml
apiVersion: snapshot.storage.k8s.io/v1
kind: VolumeSnapshotClass
metadata:
  name: csi-snapclass
driver: ebs.csi.aws.com        # CSI 드라이버 이름(환경마다 다름)
deletionPolicy: Delete
---
apiVersion: snapshot.storage.k8s.io/v1
kind: VolumeSnapshot
metadata:
  name: pg-data-snap-20261203
  namespace: shop
spec:
  volumeSnapshotClassName: csi-snapclass
  source:
    persistentVolumeClaimName: pg-data
```

```bash
# 스냅샷이 사용 가능한 상태가 되었는지 확인(READYTOUSE가 true일 때까지 기다림)
kubectl get volumesnapshot -n shop
kubectl get volumesnapshotcontent
```

복원은 새 PVC를 만들면서 `dataSource`로 스냅샷을 지정하는 방식입니다. 기존 PVC를 되돌리는 것이 아니라 "스냅샷 내용으로 시작하는 새 볼륨"을 만드는 것이므로, 복원본에서 데이터를 확인한 뒤 애플리케이션이 새 PVC를 쓰도록 바꾸는 절차가 필요합니다.

```yaml
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: pg-data-restored
  namespace: shop
spec:
  storageClassName: fast-ssd
  dataSource:
    name: pg-data-snap-20261203
    kind: VolumeSnapshot
    apiGroup: snapshot.storage.k8s.io
  accessModes:
    - ReadWriteOnce
  resources:
    requests:
      storage: 20Gi        # 스냅샷 원본 이상의 크기
```

| 구분 | 볼륨 스냅샷 | 애플리케이션 수준 백업(덤프 등) |
| --- | --- | --- |
| 속도 | 저장소 기능에 따라 빠른 편 | 데이터 양에 비례해 오래 걸릴 수 있음 |
| 일관성 | 기본은 충돌 일관성. 쓰기 정지(quiesce)를 따로 해야 애플리케이션 일관성 확보 | 도구가 일관성을 보장하도록 설계됨 |
| 보관 위치 | 보통 같은 스토리지 시스템 | 별도 저장소로 옮기기 쉬움 |
| 복원 단위 | 볼륨 전체 | 테이블·객체 등 세밀한 단위 가능 |
| 이식성 | 스토리지 제품에 종속될 수 있음 | 제품이 달라도 복원 가능한 경우 많음 |

데이터베이스 볼륨은 스냅샷 직전에 체크포인트를 강제하거나 쓰기를 잠시 멈추는 훅(hook)을 두는 경우가 많고, 이를 자동화하는 백업 도구도 있습니다. 어떤 방식이든 "스냅샷이 만들어졌다"가 아니라 "복원해서 데이터베이스가 정상 기동하고 데이터가 맞는지 확인했다"가 백업의 완료 기준입니다. 이 점은 앞서 다룬 etcd 백업·복구 글에서 강조한 복구 훈련의 원칙과 같습니다.

## 업무 예시: 상품 이미지 저장소와 주문 DB를 나누어 설계하기

가상의 쇼핑몰 서비스를 가정합니다. 이 서비스는 두 가지 상태 저장 요소를 가지고 있습니다. 하나는 여러 웹 Pod가 함께 읽고 쓰는 상품 이미지 디렉터리, 다른 하나는 단일 쓰기 노드가 필요한 주문 데이터베이스입니다. 이 예시는 설계 판단의 순서를 보이기 위한 가상 시나리오이며 실제 측정 결과가 아닙니다.

| 대상 | 요구 | 선택 | 이유 |
| --- | --- | --- | --- |
| 상품 이미지 | 여러 Pod 동시 쓰기 | RWX를 지원하는 파일 스토리지 StorageClass | RWO 블록 디스크는 다른 노드 Pod가 붙이지 못함 |
| 주문 DB | 낮은 지연, 단일 노드 쓰기 | RWO 블록 SSD + StatefulSet | 데이터베이스는 블록 스토리지가 일반적 |
| 주문 DB 정책 | 삭제 실수 방지 | `Retain` 전용 StorageClass | PVC 삭제 실수가 디스크 삭제로 이어지지 않게 함 |
| 바인딩 | 영역 불일치 방지 | `WaitForFirstConsumer` | 스케줄러가 노드를 정한 뒤 그 영역에 디스크 생성 |
| 보호 | 변경 전 시점 복사 | 배포·마이그레이션 전 VolumeSnapshot + 별도 덤프 | 스냅샷은 빠른 되돌리기용, 덤프는 외부 보관용 |

운영 절차는 다음과 같이 정리할 수 있습니다. 첫째, 스키마 변경 배포 전 쓰기 정지 또는 체크포인트 후 스냅샷을 만든다. 둘째, 스냅샷에서 새 PVC를 만들어 별도 네임스페이스의 검증용 Pod에서 기동해 본다. 셋째, 같은 시점의 논리 덤프를 다른 저장소로 보낸다. 넷째, 분기마다 복원 훈련 결과(걸린 시간, 확인한 항목)를 기록한다. 이렇게 하면 "스냅샷이 있다"는 사실이 아니라 "복원할 수 있다"는 증거가 남습니다.

## 바인딩이 멈췄을 때 점검 절차

PVC가 `Pending`이거나 Pod가 `ContainerCreating`에서 오래 머물 때는 위에서 아래로 층을 따라 확인합니다. 앞서 선언형 API에서 본 대로 오류 메시지는 주로 이벤트에 남습니다.

```bash
# 1) PVC 상태와 이벤트
kubectl get pvc -n shop
kubectl describe pvc pg-data -n shop

# 2) Pod 이벤트(볼륨 attach/mount 실패는 여기에 표시)
kubectl describe pod pg -n shop

# 3) StorageClass가 존재하는지, 기본 클래스는 무엇인지
kubectl get storageclass

# 4) CSI 컨트롤러 로그(컨테이너 이름은 드라이버마다 다름)
kubectl logs -n kube-system deploy/<csi-controller> -c csi-provisioner --tail=50

# 5) PV의 노드 어피니티(영역 제약) 확인
kubectl get pv <pv-name> -o yaml | grep -A8 nodeAffinity
```

| 증상 | 가능한 원인 | 확인 방법 |
| --- | --- | --- |
| PVC가 계속 Pending | StorageClass 이름 오타, 기본 클래스 없음, 드라이버 미설치 | `kubectl get sc`, 이벤트의 provisioning 오류 |
| PVC Pending + first consumer 문구 | `WaitForFirstConsumer`의 정상 대기 | 이를 쓰는 Pod를 만들면 진행됨 |
| Pod Pending, volume node affinity conflict | 볼륨이 다른 영역에 있음 | PV의 `nodeAffinity`, 노드의 영역 라벨 비교 |
| Pod ContainerCreating, attach 실패 | 이전 노드에서 볼륨이 아직 분리되지 않음, 노드당 연결 한도 | 이벤트 메시지, 드라이버 로그 |
| 확장이 끝나지 않음 | 드라이버 미지원, 파일시스템 확장 대기 | PVC Conditions, Pod 재시작 필요 여부 |
| Released 상태 PV가 재사용 안 됨 | Retain 정책과 남아 있는 claimRef | PV의 `claimRef` 정리 절차 확인 |

한 가지 주의할 점은 이벤트 메시지가 드라이버와 클라우드에 따라 다르다는 것입니다. 위 표는 점검 순서를 잡는 틀이며, 최종 판단은 해당 드라이버의 문서와 로그로 해야 합니다. 또 문제를 서둘러 해결하려고 PV나 PVC를 지우기 전에 `reclaimPolicy`가 `Delete`가 아닌지 먼저 확인해야 합니다. 이 순서를 지키지 않으면 문제 해결이 데이터 삭제 사고로 바뀝니다.

## 운영 시 주의점

첫째, 스토리지 기능을 StorageClass 이름만 보고 믿지 않습니다. `fast-ssd`라는 이름은 사람이 붙인 것이므로 실제 매개변수와 드라이버를 확인합니다. 둘째, 용량·IOPS(초당 입출력 횟수)·지연 시간에 대한 기준은 측정으로 확인해야 하며, 이 글은 특정 수치를 제시하지 않습니다. 셋째, PVC를 지우는 경로(사람의 kubectl, GitOps의 prune, 네임스페이스 삭제, 헬름 릴리스 삭제)를 목록으로 만들고 운영 데이터에는 `Retain`과 별도 백업을 둡니다. 넷째, 스냅샷과 PV는 클러스터가 사라지면 접근하기 어려울 수 있으므로 재해 복구 계획에는 클러스터 밖 보관본을 포함합니다. 다섯째, 암호화(저장 시 암호화)와 접근 통제는 스토리지 쪽 설정과 쿠버네티스 RBAC(Role-Based Access Control, 역할 기반 접근 제어)를 함께 점검합니다. 여섯째, 노드 업그레이드나 드레인(drain, 노드에서 Pod를 안전하게 내보내는 작업) 때 볼륨 분리·연결에 걸리는 시간을 미리 고려해 PodDisruptionBudget과 함께 계획합니다.

## 한계와 적용 기준 Q&A

### Q. 쿠버네티스에서 데이터베이스를 운영해도 되나요?

A. 가능은 하지만 기본 선택지가 항상 정답은 아닙니다. 영구 볼륨은 저장소를 붙여 줄 뿐, 복제 구성·장애 조치·백업·업그레이드 같은 데이터베이스 운영 책임을 대신해 주지 않습니다. 운영 경험이 있는 팀이 검증된 오퍼레이터를 쓰거나, 관리형 데이터베이스 서비스를 쓰고 쿠버네티스는 무상태 애플리케이션에 집중하는 구성이 모두 현실적입니다. 판단 기준은 장애 시 복구 목표 시간, 팀의 숙련도, 데이터 규모와 규정 요건입니다.

### Q. 스냅샷만으로 재해 복구가 되나요?

A. 대개 되지 않습니다. 같은 스토리지 시스템이나 같은 클라우드 계정·리전 안의 스냅샷은 그 단위의 장애에 함께 영향을 받을 수 있습니다. 별도 위치로 복제하거나 애플리케이션 수준 백업을 병행해야 하고, 복원 훈련으로 확인하기 전에는 복구 가능하다고 말할 수 없습니다.

### Q. RWX가 필요하면 NFS를 쓰면 되나요?

A. 선택지 중 하나입니다. NFS 계열 파일 스토리지나 분산 파일시스템은 RWX를 지원하지만, 지연 시간과 파일 잠금 동작, 장애 시 동작이 블록 디스크와 다릅니다. 데이터베이스 같은 지연에 민감한 쓰기 부하를 NFS에 올리는 것은 제품 지원 여부와 성능을 확인한 뒤에만 고려합니다.

### Q. 도입하지 않는 편이 나은 경우는?

A. 데이터가 외부 객체 저장소나 관리형 데이터베이스에 있고 Pod는 완전히 무상태이면 영구 볼륨이 필요 없습니다. 이 경우 볼륨을 붙이면 노드 이동성과 스케줄링 유연성만 잃습니다. 임시 작업 공간은 `emptyDir`로 충분한지부터 확인합니다.

### Q. 입문자는 어떤 순서로 연습하면 좋을까요?

A. 먼저 로컬 학습용 클러스터에서 PVC를 만들고 Pod에 마운트해 파일을 쓴 뒤 Pod를 지우고 다시 만들어 파일이 남는지 확인합니다. 다음으로 `reclaimPolicy`를 바꿔 PVC 삭제 시 PV가 어떻게 되는지 관찰하고, StatefulSet으로 Pod별 PVC가 생기는 것을 확인합니다. 마지막으로 스냅샷을 지원하는 드라이버가 있는 환경에서 스냅샷과 복원을 연습합니다. 이때 중요한 데이터가 없는 연습용 네임스페이스에서만 삭제 실험을 합니다.

<h3 class="references-heading">참고 자료</h3>

- [Kubernetes 문서: Persistent Volumes](https://kubernetes.io/docs/concepts/storage/persistent-volumes/)
- [Kubernetes 문서: Storage Classes](https://kubernetes.io/docs/concepts/storage/storage-classes/)
- [Kubernetes 문서: Volume Snapshots](https://kubernetes.io/docs/concepts/storage/volume-snapshots/)
- [Kubernetes 문서: StatefulSets](https://kubernetes.io/docs/concepts/workloads/controllers/statefulset/)
- [Kubernetes 문서: Dynamic Volume Provisioning](https://kubernetes.io/docs/concepts/storage/dynamic-provisioning/)
- [Kubernetes 문서: Expanding Persistent Volumes Claims](https://kubernetes.io/docs/concepts/storage/persistent-volumes/#expanding-persistent-volumes-claims)
- [Kubernetes CSI Developer Documentation](https://kubernetes-csi.github.io/docs/)
- [Kubernetes CSI: Introduction](https://kubernetes-csi.github.io/docs/introduction.html)
- [Kubernetes 문서: Change the Reclaim Policy of a PersistentVolume](https://kubernetes.io/docs/tasks/administer-cluster/change-pv-reclaim-policy/)
