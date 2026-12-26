---
layout: post
title: "git bisect로 회귀 버그의 원인 커밋 찾기: 자동 판정 스크립트·skip·엉뚱한 커밋이 나오는 함정"
categories: [QA]
tags: [qa, git, git-bisect, regression, debugging, binary-search, bisect-run, exit-code, pytest, root-cause-analysis]
description: "지난 릴리스에서는 되던 기능이 언제부터 깨졌는지 git bisect로 찾는 방법을 정리합니다. 120개 커밋에서 7번 만에 원인 커밋을 찾는 실습, git bisect run의 종료 코드 규칙, 빌드가 깨진 커밋 skip, 병합 커밋 처리, 그리고 없는 테스트 파일·간헐 실패·파이썬 바이트코드 캐시 때문에 엉뚱한 커밋이 지목되는 사례를 실제 실행 결과로 비교합니다."
---

## 먼저 답하기

### Q. 지난 릴리스에서는 되던 기능이 깨졌습니다. 어느 커밋부터 문제인지 어떻게 찾나요?

정상이던 버전과 깨진 버전을 하나씩 알고, 버그를 판정하는 명령이 있다면 `git bisect`를 쓰면 됩니다. 두 줄이면 끝납니다.

```bash
git bisect start v1.1 v1.0          # 앞이 깨진 쪽(bad), 뒤가 정상인 쪽(good)
git bisect run ../check_fee.sh      # 0이면 정상, 1이면 버그로 읽고 알아서 좁힌다
```

이 글의 실습에서는 후보 커밋 119개 가운데 원인 커밋을 판정 7번 만에 찾았습니다. 후보를 매번 절반으로 줄이기 때문에, 커밋이 1,000개여도 10번 안팎이면 됩니다.

### Q. 그런데 엉뚱한 커밋이 나왔습니다. 왜 그런가요?

대부분 `git bisect`가 아니라 판정이 틀린 것입니다. 이 글에서 직접 재현한 원인은 세 가지입니다. 첫째, 옛 커밋에 테스트 파일이 없어서 나온 오류를 "버그 있음"으로 읽은 경우입니다. 둘째, 버그가 있어도 가끔 통과하는 테스트로 판정한 경우입니다. 셋째, 이전 커밋에서 만든 캐시가 남아 다른 코드를 검사한 경우입니다. 판정이 한 번만 틀려도 그 뒤의 탐색은 모두 잘못된 절반 안에서 이루어집니다.

### Q. 이 글의 실행 결과는 직접 돌려 본 것인가요?

네. Ubuntu 24.04 샌드박스에서 Git 2.43.0, Python 3.13.18, pytest 9.1.1로 실행한 출력입니다. 길이를 줄이려고 뺀 줄은 `...`로 표시했습니다. 저장소는 설명을 위해 만든 작은 예제이므로 실제 프로젝트에서는 빌드 시간과 환경 문제가 더 크게 작용합니다. GitHub Actions 설정만은 공식 문서를 근거로 쓴 예시이며 직접 실행하지 않았습니다.

## 먼저 알아둘 기반 기술

`git bisect` 명령 자체는 짧습니다. 결과를 믿을 수 있는지 판단하려면 커밋이 어떻게 이어지는지, 왜 절반씩 줄여도 되는지, 프로그램이 성공과 실패를 어떻게 알리는지를 알아야 합니다. 밑바닥부터 차례로 쌓아 보겠습니다.

### 커밋 그래프와 조상

커밋(commit)은 어느 시점의 프로젝트 전체 상태에 작성자·메시지·부모 커밋을 붙여 저장한 기록입니다. 각 커밋은 바로 앞 커밋을 부모로 가리키므로, 역사는 부모를 따라 거슬러 올라가는 그래프가 됩니다. 어떤 커밋에서 부모를 계속 따라가 만날 수 있는 커밋을 조상(ancestor)이라고 합니다. 두 갈래를 합친 병합 커밋(merge commit)은 부모가 둘 이상이고, 그중 첫 번째 부모는 병합 명령을 실행한 브랜치 쪽입니다.

족보를 떠올리면 쉽습니다. 버그가 어느 세대에서 생겼다면 그 후손은 버그를 물려받고 조상은 버그가 없습니다. 이 관계를 모르면 "정상 버전은 깨진 버전의 조상이어야 한다"는 요구가 이해되지 않습니다. 이 개념은 아래 「손으로 한 번: good과 bad로 좁히기」 절에서 후보 범위를 정하는 기준으로, 「병합이 많은 저장소: 첫 번째 부모만 따라가기」 절에서 어느 부모를 따라갈지 고르는 기준으로 쓰입니다.

### 체크아웃과 작업 트리

작업 트리(working tree)는 우리가 편집기로 여는 실제 파일들이고, 체크아웃(checkout)은 작업 트리를 특정 커밋의 상태로 바꾸는 일입니다. 브랜치가 아니라 커밋을 직접 체크아웃하면 "분리된 HEAD(detached HEAD)" 상태가 됩니다. HEAD는 지금 서 있는 커밋을 가리키는 표시입니다. Git은 자신이 추적하는 파일만 바꾸므로, 빌드 산출물이나 캐시처럼 추적하지 않는 파일은 체크아웃해도 그대로 남습니다.

책장을 옛날 배치로 되돌려도 바닥에 떨어진 메모지는 치워지지 않는 것과 같습니다. `git bisect`는 이 체크아웃을 자동으로 반복하는 도구라서, 남은 메모지가 다음 판정에 섞일 수 있습니다. 이 개념은 아래 「엉뚱한 커밋이 나오는 세 가지 함정」 절의 캐시 사례와 「작업하던 브랜치를 건드리지 않고 돌리기」 절에서 쓰입니다.

### 이진 탐색과 단조성

이진 탐색(binary search)은 정렬된 대상의 가운데를 확인하고 절반을 버리는 일을 반복하는 방법입니다. 후보가 N개면 대략 log₂N번이 필요합니다. 100개는 7번, 1,000개는 10번, 10,000개는 14번 정도입니다. 앞에서부터 하나씩 확인하는 방법과의 차이는 커밋이 많을수록 커집니다.

절반을 버려도 되는 이유는 단조성(monotonicity)이라는 전제 때문입니다. 여기서는 "한 번 깨진 뒤로는 계속 깨져 있다"는 뜻입니다. 상태가 정상, 정상, 불량, 불량처럼 한 번만 바뀌어야 가운데가 불량일 때 뒤쪽을 버릴 수 있습니다. 중간에 고쳐졌다가 다시 깨졌다면 경계가 여러 개이고, 탐색은 그중 하나를 답으로 내놓습니다. 이 전제는 아래 「손으로 한 번: good과 bad로 좁히기」 절의 횟수 계산과 「병합이 많은 저장소: 첫 번째 부모만 따라가기」 절의 사례를 이해하는 열쇠입니다.

### 종료 코드

종료 코드(exit code)는 프로그램이 끝나면서 운영체제에 남기는 0~255 사이의 숫자입니다. 관례상 0은 성공, 그 밖은 실패입니다. 셸(shell, 명령을 해석해 실행하는 프로그램)에서는 직전 명령의 종료 코드를 `$?`로 확인합니다. 셸은 명령을 찾지 못하면 127, 찾았지만 실행할 수 없으면 126을 돌려줍니다.

```bash
true;  echo $?     # 0
false; echo $?     # 1
```

중요한 점은 "버그가 있어서 실패"와 "검사 자체를 못 해서 실패"가 모두 0이 아닌 숫자라는 것입니다. 사람은 메시지를 읽고 구분하지만 자동화는 숫자만 봅니다. 이 개념은 아래 「자동으로 돌리기: git bisect run」 절에서 good·bad·skip을 전달하는 유일한 통로로 쓰이고, 「빌드가 깨진 커밋 건너뛰기: skip과 125」 절에서 특별한 값 125로 이어집니다.

### 회귀와 결정적인 테스트

회귀(regression)는 예전에 되던 기능이 변경 뒤에 안 되는 결함입니다. 처음부터 안 되던 기능에는 "정상이던 커밋"이 없으므로 회귀가 아니고, 경계를 찾을 수도 없습니다. 결정적(deterministic) 테스트는 같은 코드에서 몇 번을 돌려도 같은 결과가 나오는 테스트입니다.

탐색은 앞선 답을 다시 의심하지 않습니다. 스무고개에서 상대가 한 번 잘못 답하면 뒤의 질문을 아무리 잘해도 정답에 닿지 못하는 것과 같습니다. 이 개념은 아래 「엉뚱한 커밋이 나오는 세 가지 함정」 절에서 반복 횟수를 정하는 근거로, 「성능 저하와 고쳐진 시점도 찾기」 절에서 측정값의 흔들림을 다루는 근거로, 「찾은 다음: 검증하고 고치기」 절에서 되돌려 확인하는 이유로 쓰입니다.

### 기반 개념 연결 지도

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
|---|---|---|
| 종료 코드 | 실습 저장소와 판정 스크립트 | 정상·버그·판정 불가를 숫자로 구분 |
| 커밋 그래프와 조상 | 손으로 한 번: good과 bad로 좁히기 | bad의 조상 중 good의 조상을 뺀 것이 후보 |
| 이진 탐색과 단조성 | 손으로 한 번: good과 bad로 좁히기 | 남은 횟수 계산과 절반을 버리는 근거 |
| 종료 코드 | 자동으로 돌리기: git bisect run | 스크립트의 답을 good·bad로 변환 |
| 종료 코드 | 빌드가 깨진 커밋 건너뛰기: skip과 125 | 판정 불가를 버그와 분리 |
| 커밋 그래프와 조상 | 병합이 많은 저장소: 첫 번째 부모만 따라가기 | 첫 번째 부모만 따라가 범위를 줄임 |
| 체크아웃과 작업 트리 | 엉뚱한 커밋이 나오는 세 가지 함정 | 추적하지 않는 캐시가 남는 이유 |
| 회귀와 결정적인 테스트 | 엉뚱한 커밋이 나오는 세 가지 함정 | 틀린 판정 한 번이 결과를 바꾸는 이유 |
| 회귀와 결정적인 테스트 | 성능 저하와 고쳐진 시점도 찾기 | 흔들리는 측정값을 세 갈래로 판정 |
| 체크아웃과 작업 트리 | 작업하던 브랜치를 건드리지 않고 돌리기 | 별도 작업 트리로 분리 |
| 커밋 그래프와 조상 | CI에서 돌릴 때: 얕은 클론부터 확인 | 조상 기록이 없으면 탐색 불가 |
| 회귀와 결정적인 테스트 | 찾은 다음: 검증하고 고치기 | 변경을 되돌려 원인을 확인 |
| 회귀와 결정적인 테스트 | 업무 예시: 배포 다음 날 들어온 배송비 문의 | 회귀인지 먼저 가려 탐색 여부를 결정 |

## 실습 저장소와 판정 스크립트

상황은 이렇습니다. 5만 원 이상이면 배송비가 무료인데, v1.1 배포 뒤 "정확히 5만 원을 주문했는데 배송비 3,000원이 붙었다"는 문의가 들어왔습니다. v1.0에서는 문제가 없었습니다. 아래 스크립트는 커밋 120개짜리 저장소를 만들고, 지정한 번호의 커밋에서 비교 연산자를 `>=`에서 `>`로 바꿉니다. 세 번째와 네 번째 인자는 문법 오류를 넣을 구간이며, 0이면 넣지 않습니다.

```bash
#!/bin/bash
# make_repo.sh <디렉터리> <버그 커밋 번호> <깨진 구간 시작> <깨진 구간 끝>
set -eu
dir=$1; bug=$2; from=$3; to=$4
rm -rf "$dir"; git init -q -b main "$dir"; cd "$dir"
git config user.name demo; git config user.email demo@example.com
for i in $(seq 1 120); do
  op='>='; [ "$i" -ge "$bug" ] && op='>'
  tail=''; [ "$i" -ge "$from" ] && [ "$i" -le "$to" ] && tail='def broken(:'
  printf 'FREE_FROM = 50000\n\ndef shipping_fee(total):\n    return 0 if total %s FREE_FROM else 3000\n%s\n' "$op" "$tail" > fee.py
  echo "note $i" >> notes.txt
  msg="chore: update notes #$i"; [ "$i" = "$bug" ] && msg="refactor: tidy shipping fee condition #$i"
  export GIT_AUTHOR_DATE="2026-12-01T09:00:00+09:00" GIT_COMMITTER_DATE="2026-12-01T09:00:00+09:00"
  git add -A; git commit -q -m "$msg"
  [ "$i" = 1 ] && git tag v1.0
done
git tag v1.1
```

스크립트가 `rm -rf`로 대상 디렉터리를 지우고 시작하므로 빈 실습 폴더에서만 실행하세요. 다음은 판정 스크립트입니다. 문의 내용을 그대로 옮겨 5만 원의 배송비가 0원인지만 묻습니다.

```bash
#!/bin/sh
# check_fee.sh: 0=good, 1=bad, 125=판정 불가
export PYTHONDONTWRITEBYTECODE=1
python3 -c 'compile(open("fee.py").read(), "fee.py", "exec")' 2>/dev/null || exit 125
python3 - <<'PY'
import sys
sys.path.insert(0, ".")
from fee import shipping_fee
sys.exit(0 if shipping_fee(50000) == 0 else 1)
PY
```

판정 스크립트는 저장소 바깥에 둡니다. 안에 두면 체크아웃할 때마다 스크립트가 옛 버전으로 바뀌거나 사라질 수 있습니다. Git 공식 문서도 상호 간섭을 막으려면 저장소 밖에 두는 편이 안전하다고 설명합니다.

탐색 전에는 반드시 양 끝을 직접 확인합니다. 앞서 기반 기술에서 본 종료 코드가 여기서 처음 쓰입니다.

```bash
chmod +x make_repo.sh check_fee.sh
./make_repo.sh r1 83 0 0 && cd r1
for t in v1.0 v1.1; do git checkout -q $t; ../check_fee.sh; echo "$t: exit $?"; done
git checkout -q main
```

```text
v1.0: exit 0
v1.1: exit 1
```

정상 버전이 0, 깨진 버전이 1이므로 스크립트가 두 상태를 구분합니다. 둘 다 1이 나온다면 스크립트나 환경이 잘못되었거나 애초에 회귀가 아닙니다. 이 1분짜리 확인이 뒤에서 볼 함정의 상당수를 막아 줍니다.

## 손으로 한 번: good과 bad로 좁히기

자동화하기 전에 손으로 흐름을 보겠습니다. `git bisect start <bad> <good>` 순서로 시작하면 Git이 가운데 커밋을 체크아웃합니다. 직접 확인한 뒤 정상이면 `git bisect good`, 버그가 보이면 `git bisect bad`를 입력합니다.

```text
$ git bisect start v1.1 v1.0
Bisecting: 59 revisions left to test after this (roughly 6 steps)
[17a0b196fbc677f35aab5df557d3f402b3ec43d3] chore: update notes #60
$ git bisect good
Bisecting: 29 revisions left to test after this (roughly 5 steps)
[a048948f593d81592eb81f424fdbadc625237bc0] chore: update notes #90
```

"59 revisions left to test after this"는 이번 판정 뒤에 남을 커밋 수의 추정치이고, 괄호 안은 그 뒤에 필요한 대략의 횟수입니다. 그래서 첫 화면의 6에 이번 판정 1을 더하면 전체 약 7번이 됩니다.

<figure class="article-figure"><img src="{{ '/assets/images/git-bisect-regression-search.svg' | relative_url }}" alt="git bisect가 60번, 90번, 75번, 82번, 86번, 84번, 83번 커밋을 차례로 판정하며 후보 119개를 1개로 좁히는 과정과 종료 코드 해석 규칙"><figcaption>실습에서 후보가 줄어드는 과정과 종료 코드의 의미. 이미지 출처: 직접 제작</figcaption></figure>

Git이 고르는 후보는 bad의 조상(자신 포함)에서 good의 조상(자신 포함)을 뺀 집합입니다. 공식 해설 문서는 이것이 `git rev-list BAD --not GOOD`과 같다고 설명합니다. 직선 역사에서는 가운데를 고르면 되지만, 갈래가 있으면 조상 수를 세어 어떤 답이 나와도 많이 버릴 수 있는 커밋을 고릅니다. 시작하기 전에 규모를 보고 싶으면 다음처럼 조회합니다.

```text
$ git rev-list --count v1.1 --not v1.0
119
$ git rev-list --bisect-vars v1.1 --not v1.0
bisect_rev='17a0b196fbc677f35aab5df557d3f402b3ec43d3'
bisect_nr=59
bisect_good=59
bisect_bad=58
bisect_all=119
bisect_steps=6
```

good과 bad를 반대로 넣으면 어떻게 될까요? 앞서 본 조상 관계가 맞지 않으므로 Git이 바로 멈춥니다.

```text
$ git bisect start v1.0 v1.1
Some good revs are not ancestors of the bad rev.
git bisect cannot work properly in this case.
Maybe you mistook good and bad revs?
```

판정을 잘못 입력했다면 처음부터 다시 할 필요가 없습니다. 기록을 저장해 틀린 줄을 지우고 다시 재생하면 됩니다. 90번을 실수로 good이라고 한 뒤 바로잡은 과정입니다.

```bash
git bisect log > ../bisect.log   # 지금까지의 판정 저장
# 편집기로 ../bisect.log에서 틀린 'git bisect good <해시>' 줄을 지운다
git bisect reset                 # 세션을 끝내고 원래 브랜치로 복귀
git bisect replay ../bisect.log  # 남은 판정만 다시 적용
```

실습에서는 재생 후 60번의 good만 적용되고 90번이 다시 체크아웃되어, 이어서 올바른 답을 얻었습니다. 세션이 끝나면 `git bisect reset`을 실행해야 원래 브랜치로 돌아옵니다. 잊으면 옛 커밋 위에서 작업을 시작하게 됩니다.

## 자동으로 돌리기: git bisect run

손으로 하던 판정을 스크립트에 맡기는 명령이 `git bisect run`입니다. 앞에서 만든 `check_fee.sh`를 그대로 넘깁니다.

```text
$ git bisect start v1.1 v1.0
...
$ git bisect run ../check_fee.sh
running '../check_fee.sh'
Bisecting: 29 revisions left to test after this (roughly 5 steps)
[a048948f593d81592eb81f424fdbadc625237bc0] chore: update notes #90
running '../check_fee.sh'
...
fd0d38f37a3084a8377b805779654d6b19421060 is the first bad commit
commit fd0d38f37a3084a8377b805779654d6b19421060
Author: demo <demo@example.com>
Date:   Tue Dec 1 09:00:00 2026 +0900

    refactor: tidy shipping fee condition #83

 fee.py    | 2 +-
 notes.txt | 1 +
 2 files changed, 2 insertions(+), 1 deletion(-)
bisect found first bad commit
```

판정은 60, 90, 75, 82, 86, 84, 83번 순서로 7번 실행되었습니다. "refactor"라는 제목이라 목록만 훑었다면 지나쳤을 커밋입니다. 종료 코드 해석 규칙은 다음과 같습니다.

| 종료 코드 | git bisect run의 해석 | 스크립트에서 쓸 때 |
|---|---|---|
| 0 | good(또는 old) | 버그가 없음을 확인했을 때 |
| 1~127 (125 제외) | bad(또는 new) | 찾는 버그가 재현됐을 때만. 보통 1 |
| 125 | 현재 커밋을 skip | 빌드 실패 등 판정할 수 없을 때 |
| 그 밖(128 이상) | 탐색 전체 중단 | 디스크 부족처럼 계속하면 안 될 때 |

255로 끝나는 명령을 넘기면 실제로 `exit code 255 ... is < 0 or >= 128`이라는 메시지와 함께 멈췄습니다. 테스트 환경이 죽었을 때 틀린 답을 쌓는 대신 멈추게 하는 장치로 쓸 수 있습니다.

실행 권한을 빼먹는 실수도 흔합니다. 셸이 돌려주는 126과 127은 규칙상 bad에 해당합니다. Git 2.36부터는 이 상황을 알아채도록 개선되어, 처음에 126이나 127이 나오면 good으로 표시한 커밋에서도 확인한 뒤 멈춥니다.

```text
$ git bisect run ../nox.sh
running '../nox.sh'
'../nox.sh': 1: ../nox.sh: Permission denied
[48cc153046c958b917d2edc22e747cba924894f5] chore: update notes #1
running '../nox.sh'
'../nox.sh': 1: ../nox.sh: Permission denied
error: bogus exit code 126 for good revision
```

이보다 오래된 Git이라면 모든 커밋이 bad로 처리될 수 있으니, 양 끝 확인을 더 꼼꼼히 해야 합니다.

의심되는 경로를 안다면 범위를 먼저 줄일 수 있습니다. `git bisect start v1.1 v1.0 -- fee.py`처럼 경로를 붙이면 그 파일을 건드린 커밋만 후보가 됩니다. 이 실습에서는 83번 하나만 남아 판정이 1번으로 끝났습니다. 다만 원인이 그 경로 밖(의존성 버전, 설정 파일)에 있으면 진짜 원인은 후보에서 빠집니다. 확신이 없으면 경로 없이 시작하세요. 후보가 두 배여도 판정은 한 번 늘 뿐입니다.

## 빌드가 깨진 커밋 건너뛰기: skip과 125

실제 역사에는 컴파일조차 안 되는 커밋이 섞여 있습니다. 이를 bad로 답하면 찾던 버그가 아니라 빌드 오류를 추적하게 됩니다. 앞서 종료 코드에서 본 "검사 자체를 못 한 실패"이므로 125로 답해야 합니다. 88~92번에 문법 오류를 넣은 저장소에서 같은 스크립트를 돌렸습니다.

```bash
./make_repo.sh r2 83 88 92 && cd r2
git bisect start v1.1 v1.0
git bisect run ../check_fee.sh
```

검사 순서는 60, 90, 96, 78, 87, 82, 85, 84, 83번이었습니다. 90번에서 125가 나오자 바로 옆이 아니라 떨어진 96번으로 건너갔고, 총 9번 만에 같은 83번을 찾았습니다. 공식 해설 문서에 따르면 깨진 커밋 주변은 함께 깨져 있을 때가 많아서, 건너뛸 때는 무작위 요소를 섞어 떨어진 후보를 고릅니다.

문제는 깨진 구간 안에 원인이 숨어 있을 때입니다. 81~84번을 깨뜨리면 결과가 달라집니다.

```text
$ ./make_repo.sh r3 83 81 84 && cd r3
$ git bisect start v1.1 v1.0 && git bisect run ../check_fee.sh
...
There are only 'skip'ped commits left to test.
The first bad commit could be any of:
c7f5051dff1ff9eef60854a90085af87e732a065
ee55433a012c8988967ce1c7955cfe79b64dd0d2
a07bf2548b27c515bb3325d70507bfcdf59ba74a
b3803509705654bffb106505633be49e4918b3c9
60fca07609f2235dc7765d71824c76e0a16da324
We cannot bisect more!
error: bisect run cannot continue any more
```

80번은 good, 85번은 bad이고 그 사이는 판정할 수 없으니 후보는 81~85번 다섯 개입니다. 실패처럼 보이지만 119개를 5개로 줄인 유효한 결과입니다. 여기서는 다섯 커밋의 변경 내용을 읽거나, 판정 스크립트에서 빌드 오류만 임시로 고친 뒤 검사합니다. 공식 문서는 핫픽스 브랜치를 `git merge --no-commit --no-ff`로 얹어 시험하고, 끝나면 `git reset --hard`로 되돌리는 예제를 제공합니다. 이 방법은 커밋하지 않은 작업을 지우므로 뒤에서 볼 별도 작업 트리에서만 쓰는 편이 안전합니다.

## 병합이 많은 저장소: 첫 번째 부모만 따라가기

기능 브랜치를 병합 커밋으로 합치는 팀에서는 브랜치 안의 "작업 중" 커밋이 탐색에 끼어듭니다. 다음 역사를 보겠습니다. 기능 브랜치의 2~4단계는 잠시 같은 버그가 있었지만 5단계에서 고친 뒤 병합했습니다. 지금 main을 깨뜨린 진짜 변경은 그 뒤의 `main #7`입니다.

```text
* a24cbb7 main #8
* e4d5f8c main #7            <- 현재 버그의 원인
* 97448c7 main #6
*   a96f439 Merge branch 'feature'
|\
| * f91665b wip: feature step 6
| * 53bb61b wip: feature step 5   <- 브랜치 안에서 고침
| * 231cb6e wip: feature step 4
| * 63fe596 wip: feature step 3
| * 8680562 wip: feature step 2   <- 잠깐 같은 버그가 있었음
| * b2f0586 wip: feature step 1
* | 1df24b5 main #5
* | 2009e7b main #4
|/
* 9e63121 main #3
...
```

기본 옵션과 `--first-parent`의 결과는 서로 달랐습니다.

```text
$ git bisect start HEAD v1.0 && git bisect run ../check_fee.sh
...
868056275f21a0270b37741d1bb2dc49ea2e53b2 is the first bad commit
    wip: feature step 2

$ git bisect start --first-parent HEAD v1.0 && git bisect run ../check_fee.sh
...
e4d5f8c60747d6fc3cde39e7851b94f9b4c2edbb is the first bad commit
    main #7
```

기본 탐색은 가운데로 뽑힌 `feature step 4`가 bad라서 그 조상만 남겼고, 이미 고쳐진 버그의 시작점을 답으로 냈습니다. 기반 기술에서 말한 단조성이 깨져 경계가 두 개였던 것입니다. `--first-parent`는 병합 커밋에서 첫 번째 부모만 따라가므로 main에 실제로 반영된 상태만 검사합니다. 이 옵션은 Git 2.29에서 추가되었습니다.

대신 원인이 브랜치 안에 있으면 답은 병합 커밋까지만 나옵니다. 그때는 병합 커밋의 두 부모를 이용해 한 번 더 좁힙니다. 병합 커밋을 `M`이라고 하면 `M^1`은 main 쪽, `M^2`는 브랜치 쪽의 끝입니다.

```bash
# 1단계 답이 병합 커밋 M이고, M^2(브랜치 끝)에서도 버그가 재현될 때
git bisect start M^2 M^1
git bisect run ../check_fee.sh
```

버그를 기능 브랜치 4단계에 넣은 별도 저장소로 확인해 보니, 1단계는 병합 커밋을, 2단계는 `feature step 4`를 정확히 지목했습니다. 이때 good인 `M^1`은 `M^2`의 조상이 아니므로 Git은 `Bisecting: a merge base must be tested`라고 알리고 두 갈래가 나뉜 공통 조상부터 검사합니다.

`M^2`와 `M^1`이 모두 정상인데 `M`만 깨졌다면 두 변경이 합쳐지며 생긴 문제입니다. 이때는 더 좁힐 커밋이 없고 양쪽 변경을 함께 읽어야 합니다. 병합 커밋을 만들지 않고 스쿼시(squash, 여러 커밋을 하나로 합침) 병합만 하는 저장소라면 역사가 이미 직선이므로 이 옵션이 필요 없습니다.

## 엉뚱한 커밋이 나오는 세 가지 함정

`git bisect`는 틀린 판정을 받아도 경고 없이 그럴듯한 커밋을 내놓습니다. 재현한 세 사례를 보겠습니다.

### 함정 1. 새 테스트가 옛 커밋에는 없다

버그를 재현하는 pytest(파이썬 테스트 프레임워크) 테스트를 저장소에 커밋한 뒤, 그 파일로 탐색하는 경우입니다.

```text
$ git bisect run python3 -m pytest -q tests/test_fee.py
...
ERROR: file or directory not found: tests/test_fee.py
a20cc99804c74eea93cd47b61361e716f99356df is the first bad commit
    chore: update notes #2
```

답은 83번이 아니라 2번입니다. 옛 커밋에는 테스트 파일이 없고, pytest는 이런 사용법 오류에 종료 코드 4를 돌려줍니다. 4는 bad 범위이므로 모든 커밋이 불량으로 처리되었습니다. pytest 문서의 종료 코드 가운데 1만 "테스트가 실행되어 실패함"입니다. 2는 사용자 중단, 3은 내부 오류, 4는 사용법 오류, 5는 수집된 테스트 없음, 6은 경고 수 초과입니다. 그래서 0과 1만 통과시키고 나머지는 보류하는 감싸개를 둡니다.

```bash
#!/bin/sh
# run_pytest.sh: 테스트 파일도 저장소 밖의 최신본(test_fee_outside.py)을 쓴다
export PYTHONDONTWRITEBYTECODE=1
here=$(dirname "$0")
PYTHONPATH="$PWD" python3 -m pytest -q -p no:cacheprovider \
  --rootdir="$here" "$here/test_fee_outside.py"
rc=$?
case $rc in
  0|1) exit $rc ;;    # 통과·실패만 good·bad로 인정
  *)   exit 125 ;;    # 수집 실패·사용법 오류·내부 오류는 판정 보류
esac
```

이 스크립트로 바꾸자 83번이 나왔습니다. 그래도 빈틈은 있습니다. 테스트 안에서 옛 커밋에 없던 함수를 호출하면 `AttributeError`로 테스트가 실패해 1이 됩니다. 재현 테스트는 오래된 공개 함수나 명령줄, HTTP(HyperText Transfer Protocol, 웹 요청·응답 규약) 요청처럼 전 구간에 존재하는 접점으로 작성하는 것이 좋습니다.

### 함정 2. 버그가 있는데도 가끔 통과한다

경쟁 상태(race condition, 실행 순서에 따라 결과가 달라지는 결함)처럼 가끔만 나타나는 버그는 불량 커밋을 good으로 답하게 만듭니다. 얼마나 위험한지 모의실험을 했습니다. 후보 1,024개에서 원인 위치를 무작위로 정하고, 불량 커밋에서도 `miss` 확률로 테스트가 통과한다고 가정해 2만 번씩 탐색했습니다. `repeat`는 한 커밋에서 테스트를 최대 몇 번 돌리는지이며, 한 번이라도 실패하면 bad로 답합니다.

```python
def bisect_once(n, culprit, miss, repeat, rng):
    """커밋 0은 good, n은 bad. 버그가 있어도 miss 확률로 통과하는 테스트로 탐색."""
    good, bad = 0, n
    runs = 0
    while bad - good > 1:
        mid = (good + bad) // 2
        failed = False
        for _ in range(repeat):
            runs += 1
            if mid >= culprit and rng.random() >= miss:
                failed = True
                break
        if failed:
            bad = mid
        else:
            good = mid
    return bad == culprit, runs
```

```text
miss  repeat  정답률   평균 실행 횟수
0.1   1        60.2%    10.0
0.1   3        99.5%    20.6
0.1   5       100.0%    30.6
0.1   10      100.0%    55.7
0.3   1        19.5%    10.0
0.3   3        87.5%    21.5
0.3   5        98.7%    32.0
0.3   10      100.0%    57.1
0.5   1         5.4%    10.0
0.5   3        52.4%    22.3
0.5   5        85.5%    33.7
0.5   10       99.5%    59.9
```

버그를 놓칠 확률이 10%뿐이어도 한 번씩만 돌리면 열 번 중 네 번은 틀린 커밋이 나옵니다. 반면 세 번씩 반복하면 비용은 두 배 남짓인데 정답률은 99.5%가 됩니다. 시작 전에 bad 커밋에서 테스트를 20번쯤 돌려 놓치는 비율을 재고, `miss`를 반복 횟수만큼 거듭제곱한 값이 1%보다 충분히 작도록 정하세요. 절반을 놓치는 테스트라면 10번 반복해야 약 0.1%입니다.

```bash
#!/bin/sh
# 최대 10번 반복해 한 번이라도 버그가 보이면 bad
i=0
while [ $i -lt 10 ]; do
  ../check_fee.sh; rc=$?
  [ $rc -ne 0 ] && exit $rc    # 1은 bad, 125는 skip으로 그대로 전달
  i=$((i + 1))
done
exit 0
```

이 방법은 "정상 커밋은 절대 실패하지 않는다"고 가정합니다. 네트워크 문제로 정상 커밋도 가끔 실패한다면 반복할수록 오히려 틀린 bad가 늘어납니다. 그때는 오류 메시지까지 확인해 찾는 증상일 때만 1을 돌려주어야 합니다.

### 함정 3. 이전 커밋의 캐시로 판정한다

가장 알아채기 어려운 사례입니다. 커밋 64개 중 23번에서 `BUG = 0`을 `BUG = 1`로 바꾼 저장소를 만들고, 그 값을 종료 코드로 쓰는 한 줄짜리 스크립트로 10번씩 탐색했습니다.

```bash
git init -q -b main p && cd p
for i in $(seq 1 64); do
  v=0; [ $i -ge 23 ] && v=1
  printf 'BUILD = %d\nBUG = %s\n' $((1000+i)) $v > mod.py
  git add -A; git commit -qm "c$i"; [ $i = 1 ] && git tag s
done
git bisect start main s
git bisect run python3 -c 'import mod, sys; sys.exit(mod.BUG)'
```

두 조건의 결과를 세면 다음과 같습니다.

```text
바이트코드 캐시 사용(기본값):              c2 지목 9번, c3 지목 1번
PYTHONDONTWRITEBYTECODE=1로 캐시를 끔:   c23 지목 10번
```

기본 설정에서는 열 번 모두 틀렸습니다. 파이썬은 컴파일 결과를 `__pycache__`의 `.pyc` 파일에 저장하고, 기본적으로 원본의 수정 시각과 크기가 같으면 재사용합니다. 저장되는 시각은 초 단위입니다. 이 실습에서는 판정이 순식간에 끝나 여러 커밋이 같은 초에 체크아웃되었고, `0`과 `1`은 글자 수가 같아 파일 크기도 같았습니다. 그래서 앞 커밋의 `.pyc`가 다음 커밋에서 그대로 쓰였습니다.

앞서 기반 기술에서 본 "추적하지 않는 파일은 남는다"가 원인입니다. 파이썬만의 문제가 아니라 수정 시각으로 변경 여부를 판단하는 빌드 도구, 설치된 의존성 폴더, 이미 변경된 테스트 데이터베이스에서도 같은 일이 생길 수 있습니다. 결과가 이상하면 캐시를 끄고 의존성을 커밋마다 새로 설치하며 데이터베이스를 초기화해 다시 돌려 보세요. `git clean -fdx`는 무시 대상까지 모두 지우므로 `.env` 같은 파일이 있는 원래 폴더에서 쓰면 안 됩니다.

## 성능 저하와 고쳐진 시점도 찾기

찾는 변화가 "정상에서 버그로"가 아닐 때도 있습니다. `good`·`bad` 대신 원하는 이름을 붙이면 헷갈리지 않습니다. 다음은 VIP 주문을 세는 함수가 41번 커밋에서 집합(set) 대신 목록(list)을 쓰게 되어(`vip = set(vip_ids)`가 `vip = list(vip_ids)`로) 느려진 저장소입니다. 목록은 값이 있는지 확인할 때 앞에서부터 하나씩 비교합니다. 앞서 기반 기술에서 본 결정적인 테스트와 달리 시간은 매번 흔들리므로, 5번 중 가장 빠른 값을 쓰고 애매한 구간은 125로 보류합니다.

```python
# perf.py
import sys, timeit
sys.path.insert(0, ".")
from vip import count_vip

orders = list(range(3000))
vip_ids = list(range(0, 6000, 2))
best = min(timeit.repeat(lambda: count_vip(orders, vip_ids), number=1, repeat=5)) * 1000
print(f"best of 5: {best:.2f} ms")
if best < 5:
    sys.exit(0)      # 확실히 빠름
if best > 15:
    sys.exit(1)      # 확실히 느림
sys.exit(125)        # 애매하면 판정 보류
```

다음은 측정값과 결론 줄만 추린 출력입니다.

```text
$ git bisect start --term-old fast --term-new slow
$ git bisect slow HEAD
$ git bisect fast fast-ref
$ git bisect run python3 ../perf.py
best of 5: 0.10 ms
best of 5: 24.05 ms
best of 5: 0.10 ms
best of 5: 23.70 ms
best of 5: 24.79 ms
best of 5: 24.33 ms
...
a3816820d042b7cb8129616334ae961af9d69d0d is the first slow commit
```

이 숫자는 샌드박스에서 잰 값이라 기준값 5와 15는 그대로 옮겨 쓰면 안 됩니다. 양 끝 커밋을 여러 번 재서 겹치지 않는 구간을 확인한 뒤 정하세요. 예제처럼 200배 넘게 차이 나면 쉽지만, 5% 느려진 정도는 측정 흔들림에 묻힙니다. 여러 커밋에 걸쳐 조금씩 느려졌다면 경계가 없으므로 이 방법이 맞지 않습니다.

반대로 "언제 고쳐졌는지"도 찾을 수 있습니다. 옛 버전에 고객 패치를 내려고 수정 커밋을 찾을 때 유용합니다. 옛 상태가 버그이므로 스크립트의 답을 뒤집습니다.

```text
$ git bisect start --term-old broken --term-new fixed
$ git bisect fixed HEAD
$ git bisect broken v1.1
$ git bisect run sh -c '! ../check_fee.sh'
...
6a9b4c17422aa1586bec3e5dc5e928847aaf8926 is the first fixed commit
    fix: free shipping at exact threshold
```

단순한 `!`는 125도 0으로 뒤집습니다. 깨진 커밋이 섞인 저장소라면 0과 1만 바꾸고 125는 그대로 돌려주는 스크립트를 따로 만들어야 합니다.

## 작업하던 브랜치를 건드리지 않고 돌리기

탐색 중에는 작업 트리가 계속 바뀝니다. 커밋하지 않은 수정이 있으면 다음처럼 중간에 막힙니다.

```text
$ git bisect good
Bisecting: 29 revisions left to test after this (roughly 5 steps)
error: Your local changes to the following files would be overwritten by checkout:
	notes.txt
Please commit your changes or stash them before you switch branches.
Aborting
```

`git worktree`는 한 저장소에 작업 트리를 하나 더 만드는 기능입니다. Git 문서에 따르면 대부분의 참조는 작업 트리끼리 공유되지만 `refs/bisect/`는 작업 트리마다 따로 관리됩니다. 그래서 옆 폴더에서 탐색하는 동안 원래 폴더에서 계속 개발할 수 있습니다.

```bash
git worktree add --detach ../wt v1.1   # 탐색 전용 폴더 만들기
cd ../wt
git bisect start v1.1 v1.0
git bisect run ../check_fee.sh
git bisect reset
cd ../r1
git worktree remove ../wt              # 다 쓰면 정리
```

원래 폴더의 `notes.txt`를 고쳐 둔 채 실행해 보니, 탐색은 83번을 찾았고 `git status --short`에는 `M notes.txt`가 그대로 남아 있었습니다. 새 폴더에는 `.env`나 설치된 패키지처럼 추적하지 않는 파일이 없으므로 준비 과정을 스크립트에 넣어야 합니다. 추적하지 않는 파일이 생겼다면 `git worktree remove`가 거부하니, 내용을 확인한 뒤 `--force`를 붙입니다.

## CI에서 돌릴 때: 얕은 클론부터 확인

CI(Continuous Integration, 변경할 때마다 자동으로 빌드·테스트하는 체계)는 시간을 아끼려고 최근 커밋 하나만 받는 얕은 클론(shallow clone)을 자주 씁니다. 앞서 본 커밋 그래프가 없으니 탐색할 후보도 없습니다. 깊이 1로 복제한 저장소에서 확인했습니다.

```text
$ git clone -q --depth 1 file:///.../b shal && cd shal
$ git log --oneline | wc -l
1
$ git bisect start HEAD v1.0
status: waiting for good commit(s), bad commit known
$ git fetch -q --unshallow --tags
$ git log --oneline | wc -l
120
```

오류로 끝나지 않고 good 커밋을 기다린다고만 나온 점에 주의하세요. `v1.0` 태그가 없으니 Git이 이 값을 커밋이 아니라 경로 이름으로 받아들였기 때문입니다. GitHub Actions의 `actions/checkout`도 `fetch-depth` 기본값이 1이며, 0으로 바꾸면 모든 브랜치와 태그의 전체 역사를 받습니다. 다음은 공식 문서 기반 예시이며 직접 실행하지 않았습니다.

```yaml
name: bisect
on: workflow_dispatch
jobs:
  bisect:
    runs-on: ubuntu-latest
    timeout-minutes: 60
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0
      - name: 판정 스크립트를 저장소 밖으로 복사
        run: install -m 755 ci/check_fee.sh "$RUNNER_TEMP/check_fee.sh"
      - name: 탐색
        run: |
          git bisect start v1.1 v1.0
          git bisect run "$RUNNER_TEMP/check_fee.sh"
          git bisect log
```

모든 실패에 자동으로 붙이기보다 수동 실행으로 시작하는 편이 낫습니다. 간헐 실패까지 탐색하면 관계없는 작성자에게 잘못된 알림이 가기 때문입니다.

## 찾은 다음: 검증하고 고치기

"first bad commit"은 "이 커밋부터 판정이 바뀌었다"는 뜻이지 근본 원인의 증명이 아닙니다. 원래 있던 결함이 이 커밋 때문에 드러났을 수도 있습니다. 앞서 본 회귀의 정의로 돌아가, 그 변경만 최신 코드에서 빼면 증상이 사라지는지 확인합니다. Linux 커널 문서도 최신 코드에서 원인 커밋을 되돌려 결과를 검증하는 단계를 둡니다.

```text
$ git checkout -q -b verify v1.1
$ git revert --no-edit fd0d38f
Auto-merging notes.txt
CONFLICT (content): Merge conflict in notes.txt
error: could not revert fd0d38f... refactor: tidy shipping fee condition #83
```

실습에서는 되돌리기가 바로 충돌했습니다. 이후 커밋들이 `notes.txt`의 같은 부분을 계속 고쳤기 때문입니다. `git revert --abort`로 취소하고, 의심되는 파일의 변경만 거꾸로 적용했습니다.

```text
$ git show fd0d38f -- fee.py | git apply -R
$ git diff
...
-    return 0 if total > FREE_FROM else 3000
+    return 0 if total >= FREE_FROM else 3000
$ ../check_fee.sh; echo $?
0
```

연산자 하나를 되돌리자 판정이 1에서 0으로 바뀌었으므로 원인이 확인됐습니다. 이제 경계값 테스트를 추가하고 수정과 함께 커밋합니다. 결함 기록에는 원인 커밋, 사용한 판정 스크립트, `git bisect log` 출력을 남깁니다. 다른 사람이 `git bisect replay`로 같은 과정을 재현할 수 있습니다.

항상 `git bisect`가 첫 번째 선택은 아닙니다. 무엇을 아는지에 따라 고르면 됩니다.

| 아는 것 | 먼저 쓸 도구 | 한계 |
|---|---|---|
| 의심되는 줄 | `git blame -L 4,4 fee.py` | 기본 출력은 줄마다 마지막으로 고친 커밋만 보임. 삭제된 줄은 안 보임 |
| 추가·삭제된 문자열 | `git log -S'total > FREE_FROM' -- fee.py` | 정확한 문자열을 알아야 함 |
| 증상과 정상 버전만 | `git bisect` | 재현 가능한 판정과 실행 가능한 옛 커밋이 필요 |
| 배포 시각만 | 배포 기록과 `git log v1.0..v1.1` | 커밋이 많으면 눈으로 찾기 어려움 |

이 실습의 버그는 줄을 안다면 `git blame`과 `git log -S`로도 바로 `fd0d38f`가 나왔습니다. 하지만 실제 신고는 "배송비가 이상하다"에서 시작합니다. 어느 파일인지 모르거나, 저장소에 커밋된 의존성 버전·설정 파일의 변경이 의심될 때 `git bisect`의 가치가 커집니다.

## 업무 예시: 배포 다음 날 들어온 배송비 문의

QA 담당자가 문의를 받았다고 가정하고 순서를 정리하면 다음과 같습니다.

1. 증상을 한 문장으로 고정합니다. "50,000원 주문의 배송비가 0원이 아니라 3,000원이다."
2. v1.1에서 재현하고 v1.0에서는 재현되지 않는지 같은 환경에서 확인합니다. 둘 다 재현되면 회귀가 아니므로 탐색을 멈추고 설정이나 데이터 변경을 조사합니다.
3. 판정 명령의 실행 시간을 잽니다. 한 번에 10분이고 후보가 1,000개면 약 100분이 걸립니다. 너무 길면 E2E(End-to-End, 사용자 흐름 전체를 검사하는 방식) 대신 함수나 API 수준으로 줄입니다.
4. 별도 작업 트리에서 자동 탐색을 돌리고, 원인 변경을 되돌려 검증합니다.
5. 원인 커밋 작성자에게는 "이 커밋부터 증상이 재현되고, 이 변경을 되돌리면 사라진다"는 사실과 재현 명령을 전달합니다. 잘못을 가리는 자료가 아니라 가장 잘 아는 사람에게 맥락을 묻는 자료로 씁니다.

탐색이 쉬운 저장소를 만드는 습관도 있습니다. 한 커밋에 한 가지 논리적 변경만 담고, main의 모든 커밋이 빌드되도록 유지하는 것입니다. 수천 줄짜리 커밋이 답으로 나오면 탐색은 성공해도 원인 분석은 그때부터 시작입니다.

## 한계와 적용 기준 Q&A

### Q. 어떤 상황에서는 쓰지 않는 편이 좋나요?

코드가 아닌 것이 바뀌었을 때입니다. 외부 API 응답, 운영 데이터, 서버 설정, 고정하지 않은 의존성의 새 버전이 원인이면 옛 커밋에서도 증상이 나타납니다. 정상이던 커밋을 지금 다시 돌려 여전히 정상인지 보는 것이 가장 빠른 판별법입니다.

### Q. 정상이던 커밋을 모르면 어떻게 하나요?

릴리스 태그를 거꾸로 두 배씩 건너뛰며 확인합니다. 하나 전, 둘 전, 넷 전 순서로 보면 금방 정상 버전을 찾습니다. 범위가 넓어지는 비용은 작으므로 확실히 정상인 오래된 버전을 고르는 편이 안전합니다. 단, 너무 오래되면 지금 환경에서 빌드되지 않아 skip이 늘어납니다.

### Q. 데이터베이스 스키마가 커밋마다 다르면요?

판정할 때마다 빈 데이터베이스를 새로 만들고 그 커밋의 마이그레이션(스키마 변경 스크립트)을 처음부터 적용해야 합니다. 한 데이터베이스를 계속 쓰면 새 스키마 위에서 옛 코드를 검사하게 되어 함정 3과 같은 문제가 생깁니다. 공유 개발 데이터베이스에는 절대 연결하지 마세요.

### Q. 버그가 두 개 섞여 있으면 어떻게 하나요?

판정 스크립트가 찾는 버그 하나만 정확히 식별해야 합니다. 전체 테스트를 돌려 하나라도 실패하면 bad로 답하면 다른 버그의 시작점이 나올 수 있습니다. 테스트 하나를 지정하고, 같은 테스트가 다른 이유로 실패할 수 있으면 오류 메시지까지 확인하세요. 버그가 둘이면 탐색도 두 번 합니다.

### Q. 결과가 의심스러울 때는 무엇부터 확인하나요?

다음 순서를 권합니다. 먼저 지목된 커밋과 그 부모에서 판정 스크립트를 각각 여러 번 직접 돌립니다. 부모는 항상 0, 지목된 커밋은 항상 1이어야 합니다. 다르면 간헐 실패나 캐시를 의심합니다. 그다음 출력에서 `ERROR`나 "not found"처럼 검사 자체가 실패한 흔적을 찾습니다. 둘 다 깨끗한데 변경 내용이 증상과 무관해 보이면 병합 전 브랜치의 옛 버그인지 보고 `--first-parent`로 다시 돌립니다.

### Q. 최신 Git에서 달라진 점이 있나요?

이 글은 2.43.0 기준입니다. 공식 문서 기준으로 2.56.0에는 원인을 찾으면 자동으로 `git bisect reset`을 수행하는 `--reset-when-found` 옵션이 추가되었습니다. 이 옵션은 직접 실행해 보지 않았으며, 구버전에서는 쓸 수 없습니다. 종료 코드 규칙과 기본 흐름은 같습니다.

<h3 class="references-heading">참고 자료</h3>

- [Git Documentation: git-bisect](https://git-scm.com/docs/git-bisect)
- [Git Documentation: Fighting regressions with git bisect](https://git-scm.com/docs/git-bisect-lk2009)
- [Git Documentation: git-worktree](https://git-scm.com/docs/git-worktree)
- [Pro Git: Debugging with Git](https://git-scm.com/book/en/v2/Git-Tools-Debugging-with-Git)
- [Git 2.36 Release Notes](https://raw.githubusercontent.com/git/git/v2.36.0/Documentation/RelNotes/2.36.0.txt)
- [The Linux Kernel Documentation: Bisecting a regression](https://docs.kernel.org/admin-guide/bug-bisect.html)
- [LLVM Documentation: Bisecting LLVM code](https://llvm.org/docs/GitBisecting.html)
- [pytest Documentation: Exit codes](https://docs.pytest.org/en/stable/reference/exit-codes.html)
- [Python Documentation: Cached bytecode invalidation](https://docs.python.org/3/reference/import.html#cached-bytecode-invalidation)
- [actions/checkout README](https://raw.githubusercontent.com/actions/checkout/main/README.md)
