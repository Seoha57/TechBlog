# TechBlog 작업 지침

이 문서는 `TechBlog` 저장소에서 글·사이트 변경을 수행하는 모든 Codex 세션의 공통 작업 기준이다. 기존 [`BLOG_WORKFLOW.md`](BLOG_WORKFLOW.md)는 배경 안내용으로 유지하되, 글 분량과 배포 완료 기준이 충돌하면 이 문서를 우선한다.

## 저장소와 사이트

- 기본 브랜치: `main`
- 원격: `origin` (`Seoha57/TechBlog`)
- 게시 주소: `https://seoha57.github.io/TechBlog/`
- Jekyll 게시글: `_posts/YYYY-MM-DD-slug.md`
- URL 규칙: `https://seoha57.github.io/TechBlog/{category}/{slug}/`
- 설정: `_config.yml`의 `baseurl: /TechBlog`를 바꾸지 않는다.

작업 전에는 `git status --short`와 최근 `_posts`를 확인한다. 다른 사람이 남긴 변경은 사용자 소유로 간주하며 되돌리거나 덮어쓰지 않는다.

## 일일 글 작성 기준

매일 작업 시 독립된 한국어 기술 글 **한 편**을 작성한다. 카테고리는 가장 최근 글의 날짜가 가장 오래된 카테고리를 고르고, 날짜가 같으면 `QA → DBA → Infrastructure → AI` 순서에서 앞선 것을 고른다. DBA는 Oracle, Tibero, MySQL/MariaDB, PostgreSQL 및 SQL·설계·성능·운영 주제를 특정 제품에 치우치지 않게 순환한다.

각 글은 다음을 모두 만족해야 한다.

- 기존 글과 제목·핵심 내용이 중복되지 않는 신규 주제 (아래 "주제 중복 금지" 규칙 필수)
- `title`, `categories`, `tags`, `description` Front Matter
- 본문 한국어 글자 수가 **8,000자 이상**. Front Matter를 제외한 본문에서 `[가-힣]` 글자 수를 계산한다. 바이트가 아니라 글자 수로 센다(아래 예시 또는 python `len(re.findall('[가-힣]', body))`). **한 편이라도 8,000자 미만이면 예외 없이 커밋·푸시하지 않고**, 내용을 보완해 다시 측정하는 과정을 기준을 넘을 때까지 반복한다. 완료 보고에 각 글의 글자 수를 적는다.
- 시각·실습 자료를 풍부하게 넣는다. 각 글마다 최소 기준:
  - 그림 1개 이상: 개념 구조·동작 흐름을 보여주는 직접 제작 SVG 도식(`assets/images/`에 저장, 캡션 `이미지 출처: 직접 제작`) 또는 라이선스가 확인된 공식 이미지(`assets/images/sources/`에 저장, 캡션에 원 출처 링크와 라이선스). 기존 글처럼 `<figure class="article-figure"><img src="{{ '/assets/images/...' | relative_url }}" alt="..."><figcaption>...</figcaption></figure>` 형식을 쓴다.
  - 코드 블록 4개 이상: SQL 쿼리, 명령어, 설정 파일, 스크립트, 실행 결과 예시 등을 본문 흐름에 맞게 자주 넣는다. DBA 글은 실제로 돌려볼 수 있는 조회·진단 쿼리를 중심으로 넣는다.
  - 비교 표 1개 이상(기존 방식과 차이, 선택 기준 등).
  - 신뢰할 수 있는 참고 자료 5개 이상(공식 문서, 표준, 논문, 공식 블로그).
- 시작 부분의 `## 먼저 답하기` Q&A
- `## 먼저 알아둘 기반 기술` (아래 "기반 기술 섹션 작성 기준" 필수)
- `## 한계와 적용 기준 Q&A`
- 구체적인 업무 예시, 코드 또는 명령어 예시(코드 블록 사용), 신뢰할 수 있는 출처 링크
- 참고 자료 제목은 정확히 `<h3 class="references-heading">참고 자료</h3>`

독자는 취업 준비생과 해당 기술을 처음 접하는 현업자다. 약어·제품명·프로토콜·프레임워크는 첫 등장 시 풀네임과 쉬운 정의를 쓴다. 무엇인지, 왜 등장했는지, 기존 방식과 차이, 구성 요소와 동작, 사용할 때와 피할 때를 설명한다.

직접 수행하지 않은 운영 경험·성능 측정·장애 대응을 한 것처럼 쓰지 않는다. 외부 이미지는 원 출처와 라이선스 또는 사용 조건을 캡션에 표기하고, 라이선스를 확인할 수 없는 이미지는 쓰지 않고 직접 도식으로 대신한다. 직접 도식은 `이미지 출처: 직접 제작`으로 표기한다. SVG는 XML로 올바른지 확인한다.

## 글 품질 기준

하루 한 편으로 줄인 이유는 한 편을 더 깊고 정확하게 쓰기 위해서다. 분량 기준은 최소선일 뿐이며, 다음을 모두 만족해야 커밋한다.

1. **독자의 질문 하나에서 출발한다.** 실제로 검색할 만한 질문이나 문제 상황(오류 메시지, 증상, 선택 고민)을 하나 정하고, `## 먼저 답하기`의 첫 답에서 바로 결론을 준다. 제목과 `description`에도 그 질문의 핵심어를 넣는다.
2. **직접 실행한 결과를 넣는다.** 작업 환경에 설치해 돌릴 수 있는 기술(PostgreSQL, MySQL/MariaDB, Linux 도구, Python 등)은 예제를 실제로 실행하고 출력을 그대로 싣는다. 제품 버전과 실행 환경, 샌드박스 결과라는 한계를 함께 적는다. 정상 동작만이 아니라 실패하거나 설정을 바꿨을 때의 결과도 하나 이상 비교한다.
3. **실행하지 못한 것은 그렇다고 밝힌다.** Oracle·Tibero처럼 실행하지 못한 제품의 쿼리와 출력은 공식 문서를 근거로 쓰고 "공식 문서 기반 예시, 직접 실행하지 않음"이라고 표시한다. 출력값을 지어내지 않는다.
4. **판단할 수 있게 쓴다.** 기능 나열로 끝내지 않고 언제 쓰고 언제 피하는지, 흔한 오해나 실수, 문제가 생겼을 때 확인 순서를 구체적인 조건과 함께 설명한다.
5. **분량을 채우려고 늘리지 않는다.** 같은 설명의 반복, 어느 글에나 붙일 수 있는 일반론, 의미 없는 마무리 문단은 지운다. 분량이 모자라면 새로운 예제, 실패 사례, 비교를 더한다.
6. **커밋 전에 처음부터 다시 읽는다.** 초안을 완성한 뒤 전체를 독자 입장에서 다시 읽으며 수치·기본값·버전별 차이·명령어 옵션을 공식 문서와 하나씩 대조하고, 틀리거나 모호하거나 반복되는 부분을 고친다. 고친 뒤 글자 수를 다시 잰다.

완료 보고에는 직접 실행한 예제와 실행하지 못한 예제, 다시 읽으며 고친 내용을 한두 줄로 적는다.

## 기반 기술 섹션 작성 기준

`## 먼저 알아둘 기반 기술`은 용어 몇 개를 나열하는 곳이 아니라, 본문을 읽기 위한 사전 지식을 본문과 연결해 놓는 곳이다. 다음 순서로 만든다.

1. **본문에서 거꾸로 뽑는다.** 본문 개요(H2·H3)를 먼저 정한 뒤, 각 절을 이해하는 데 필요한 사전 개념을 모두 적는다. 본문의 동작 원리·실습·문제 해결·운영 절에서 설명 없이 쓰이는 개념(예: WireGuard 글의 라우팅 테이블·NAT·UDP·MTU, MoE 글의 GPU 메모리·all-to-all 통신, 페이지네이션 글의 실행 계획·트랜잭션 스냅샷)이 기반 기술에 하나도 빠지지 않게 한다. 본문에서 처음 나오는 전문 개념이 기반 기술에 없으면 기반 기술에 추가한다.
2. **아래에서 위로 쌓는다.** 가장 밑바닥 개념에서 시작해 글의 주제 기술 직전까지 순서대로 배치한다. 뒤 소절은 앞 소절의 개념을 이용해 설명한다.
3. **소절마다 세 가지를 쓴다.** 소절은 4개 이상, 각 소절은 2문단 이상으로 다음을 담는다.
   - 무엇인가: 풀네임과 쉬운 정의, 일상 비유 또는 작은 예시(명령어·쿼리·수치 예시 등)
   - 왜 이 글에 필요한가: 이 개념을 모르면 본문의 어느 부분이 왜 이해되지 않는지
   - 어디로 이어지는가: "이 개념은 아래 「○○」 절에서 ~로 쓰입니다"처럼 본문 절 제목을 직접 가리키는 연결 문장
4. **연결 지도로 마무리한다.** 기반 기술 섹션 끝에 `기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할` 형식의 표를 넣어, 모든 기반 개념이 본문의 어느 절로 이어지는지 한눈에 보이게 한다. 이 표는 글의 비교 표 최소 기준과 별도로 센다.
5. **본문에서 되짚는다.** 본문에서 기반 개념을 처음 다시 쓸 때 "앞서 기반 기술에서 본 ○○처럼"과 같이 짧게 되짚어 두 부분이 이어져 읽히게 한다.

검증 단계에서 연결 지도 표의 "쓰이는 본문 절"이 실제 본문 헤딩과 일치하는지, 그리고 본문 각 H2 절이 최소 하나의 기반 개념과 연결되는지 확인한다.

## 기존 글을 수정할 때

이미 게시한 글의 본문을 고치면 Front Matter에 `last_modified_at: YYYY-MM-DD HH:MM:SS +0900`(수정 시각, KST)을 넣거나 갱신한다. `jekyll-sitemap`이 이 값을 `sitemap.xml`의 `<lastmod>`로, `jekyll-seo-tag`가 `dateModified`로 내보내므로 검색엔진(네이버·구글)이 수정된 글을 다시 수집할 근거가 된다. 오탈자 수준이 아닌 내용 변경에만 적용하고, 새 글에는 넣지 않는다.

## 주제 중복 금지 (절대 규칙)

지금까지 게시한 어떤 글과도 주제가 겹치면 안 된다. 주제를 정하기 전에 다음을 반드시 수행한다.

- 최근 글만이 아니라 `_posts` 전체 파일의 파일명(slug)·`title`·`tags`·`description`을 모두 뽑아 대조한다.
- 후보 주제마다 핵심 기술·키워드를 영문·한글 표기 모두로 `_posts` 전체에서 검색한다. 같은 기술을 핵심으로 다룬 글이 하나라도 있으면 그 후보는 버린다.
- 각도만 바꾼 재탕(같은 기능의 "운영편", "심화편", "실전편" 등)도 중복으로 본다.
- 겹치지 않음이 확인된 주제만 작성하고, 완료 보고에 어떤 키워드로 검색해 중복 없음을 확인했는지 한 줄 남긴다.

중복 확인 예시:

```powershell
Get-ChildItem _posts/*.md | ForEach-Object {
  $fm = ((Get-Content -Raw -Encoding utf8 $_.FullName) -split '(?m)^---\r?$')[1]
  "$($_.BaseName) | " + (($fm -split "`n" | Where-Object { $_ -match '^(title|tags):' }) -join ' ')
}
Select-String -Encoding utf8 -Path _posts/*.md -Pattern 'keyword|키워드' -List | Select-Object Path
```

## 작성·검증 순서

1. 위 "주제 중복 금지" 규칙에 따라 `_posts` 전체와 대조해 겹치지 않는 주제를 고른다.
2. 공식 문서, 표준, 논문 등 신뢰할 수 있는 원문을 실제로 열어 읽는다. 글의 핵심 주장마다 근거가 되는 문서를 최소 하나 확인한다. 링크의 HTTP 상태 확인은 조사로 치지 않는다.
3. 예제를 실행해 보며 초안을 실제 `_posts` 파일로 작성한다.
4. "글 품질 기준"에 따라 전체를 다시 읽고 고친다. 8,000자 이상이 될 때까지 새로운 예제·비교·적용 기준으로 보완한다. 분량 미달 상태로 커밋하지 않는다.
5. Front Matter, 필수 섹션, 참고 자료 헤딩, 링크, 이미지 캡션, 시각·실습 자료 최소 기준(그림·코드 블록·표·참고 자료 수)을 확인한다. 이미지 파일 경로가 실제로 존재하는지도 확인한다. 기반 기술 섹션이 "기반 기술 섹션 작성 기준"(소절 4개 이상, 본문 연결 문장, 연결 지도 표)을 만족하는지 확인한다.
6. 모든 외부 참고 링크의 HTTP 상태를 확인하고, 실패 링크는 교체하거나 제거한다.
7. `git diff --check`를 통과시킨다. Markdown 공백 오류, SVG/XML 변경, 링크를 함께 점검한다.
8. Liquid 충돌을 막는다. Jekyll은 본문의 이중 중괄호 출력 태그와 중괄호+퍼센트 블록 태그를 Liquid로 해석하므로, Ansible·Jinja2·Helm·Go 템플릿처럼 이 문법을 쓰는 코드 블록이나 인라인 코드는 반드시 Liquid `raw` 태그와 `endraw` 태그 사이에 넣는다(예: `_posts/2026-11-21-ansible-idempotent-configuration-management.md`). 단, `relative_url` 같은 이미지 경로용 Liquid는 raw 구간 밖에 둔다. 커밋 전 `Select-String -Encoding utf8 -Path _posts/<새 글>.md -Pattern '\x7B\x7B|\x7B%'`로 해당 문법 위치를 모두 확인한다. 이 AGENTS.md도 GitHub Pages가 렌더링하므로 여기에 Liquid 태그를 그대로 적지 않는다.
9. 커밋 전에 GitHub Pages와 같은 `github-pages` gem으로 로컬 빌드를 돌려 통과시킨다. 저장소에 Gemfile을 추가하지 않고 임시 디렉터리를 쓴다(Linux 클라우드 환경 기준).

```bash
command -v ruby >/dev/null || { sudo apt-get update -qq && sudo apt-get install -y -qq ruby-full build-essential zlib1g-dev; }
command -v bundle >/dev/null || sudo gem install bundler --no-document
mkdir -p /tmp/pages
printf "source 'https://rubygems.org'\ngem 'github-pages', group: :jekyll_plugins\ngem 'webrick'\ngem 'csv'\ngem 'base64'\ngem 'bigdecimal'\ngem 'logger'\n" > /tmp/pages/Gemfile
export BUNDLE_GEMFILE=/tmp/pages/Gemfile BUNDLE_PATH=/tmp/pages/vendor PAGES_REPO_NWO=Seoha57/TechBlog
bundle install --quiet
bundle exec jekyll build --destination /tmp/pages/_site
```

빌드가 글 내용(Liquid, YAML Front Matter 등) 때문에 실패하면 고치고 다시 빌드해 통과할 때까지 커밋하지 않는다. Ruby·gem 설치 자체가 환경 문제로 끝내 실패할 때만 이 단계를 건너뛰고 완료 보고에 그 사실을 적으며, 그 경우에도 아래 Pages 성공 확인은 그대로 수행한다.

본문 글자 수 확인 예시:

```powershell
$t = Get-Content -Raw -Encoding utf8 _posts/YYYY-MM-DD-slug.md
$body = ($t -split '(?m)^---\r?$')[2]
[regex]::Matches($body, '[가-힣]').Count
```

## 커밋과 배포 완료 기준

초안 저장이나 `git push`만으로 작업을 완료로 보고하지 않는다. 다음이 모두 성공해야 완료다.

1. `git diff --check` 및 스테이징된 변경의 `git diff --cached --check` 통과
2. `main`에 커밋하고 `git push origin main` 성공
3. 해당 **전체 커밋 SHA**의 GitHub Pages Actions 워크플로가 `completed/success`
4. 새 글의 정확한 라이브 URL을 직접 요청해 HTTP 200 확인

네 가지가 모두 성공한 뒤 네이버에 새 글 주소를 IndexNow로 알린다. 기존 글 본문을 고쳤을 때도 그 글 주소로 똑같이 실행한다. 응답이 200 또는 202면 성공이다. 실패하면 한 번만 다시 시도하고, 그래도 안 되면 응답 코드를 완료 보고에 적는다. 이 단계의 실패는 글 게시 완료를 막지 않는다. `--all`(사이트맵 전체 전송)은 사용자가 요청할 때만 쓰고, 루트의 32자리 `.txt` 키 파일은 지우지 않는다.

```bash
python3 _scripts/indexnow.py https://seoha57.github.io/TechBlog/{category}/{slug}/
```

Pages 확인 예시:

```powershell
$sha = git rev-parse HEAD
$headers = @{ 'User-Agent' = 'Codex' }
$runs = Invoke-RestMethod -Uri 'https://api.github.com/repos/Seoha57/TechBlog/actions/runs?per_page=50' -Headers $headers
$runs.workflow_runs | Where-Object { $_.head_sha -eq $sha } | Select-Object -First 1 status, conclusion, html_url
```

라이브 URL 확인 예시:

```powershell
Invoke-WebRequest -UseBasicParsing -Uri 'https://seoha57.github.io/TechBlog/{category}/{slug}/'
```

분량, 링크, 마크다운, 빌드, 배포 검증에서 오류가 나면 가능한 범위에서 수정하고 해당 검증부터 다시 수행한다. 저장소 접근·푸시 권한·GitHub Pages 자체 장애처럼 스스로 고칠 수 없는 외부 문제일 때만 실패를 보고한다.

## 완료 보고 형식

완료 후에는 글의 카테고리, 제목, 한 줄 핵심 주제, 본문 글자 수, 그림·코드 블록 수, 라이브 URL, 전체 커밋 SHA, Pages 성공 및 HTTP 200 확인 사실, IndexNow 응답 코드를 짧게 남긴다. 아직 모든 기준을 통과하지 못했다면 완료 보고를 남기지 말고 작업을 계속한다.

## 세션 인수인계

새 세션은 이 파일과 최근 Git 로그·`_posts`를 먼저 읽어 작업을 이어간다. 대화의 임시 판단보다 저장소의 파일·커밋·배포 검증 결과를 우선 사실로 사용한다. 일일 카테고리 순서는 고정 날짜표가 아니라 최근 커밋된 게시글을 기준으로 다시 계산한다.
