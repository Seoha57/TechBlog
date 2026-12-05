---
layout: post
title: "Appium으로 모바일 앱 UI 테스트 자동화 시작하기: 서버·드라이버 구조, 로케이터, 대기, 제스처"
categories: [QA]
tags: [qa, appium, mobile-testing, webdriver, uiautomator2, xcuitest, test-automation, pytest, locator]
description: "Appium이 무엇이고 W3C WebDriver 프로토콜 위에서 어떻게 안드로이드·iOS 앱을 조작하는지, Appium 2의 서버·드라이버·플러그인 구조, capabilities와 세션 시작, 로케이터 선택 기준, 명시적 대기, 제스처, Page Object 설계, CI 실행 시 주의점을 Python 예제와 함께 설명합니다."
---

## 먼저 답하기

### Q. Appium은 무엇이고, 어떤 문제를 풀어 주나요?

A. **Appium**은 모바일 앱(안드로이드·iOS)의 화면을 사람이 손으로 누르듯이 프로그램으로 조작하고 결과를 확인하게 해 주는 오픈소스 UI 자동화 도구입니다. 테스트 코드는 Python, Java, JavaScript 같은 익숙한 언어로 쓰고, "이 버튼을 찾아라, 눌러라, 이 글자가 보이는지 확인하라" 같은 명령을 서버로 보내면, 서버가 해당 플랫폼의 공식 자동화 프레임워크(안드로이드의 UiAutomator2, iOS의 XCUITest 등)를 통해 실제 기기나 에뮬레이터에서 동작시킵니다. 덕분에 같은 테스트 스타일로 두 플랫폼을 다룰 수 있고, 앱 소스 코드를 고치거나 테스트용 SDK를 넣지 않고도 배포용 앱 파일(APK, IPA)을 그대로 테스트할 수 있다는 점이 핵심 장점입니다.

### Q. 웹 브라우저 자동화 도구(Selenium, Playwright)와 무엇이 다른가요?

A. 자동화하는 대상이 다릅니다. 웹 도구는 브라우저 안의 DOM(문서 구조)을 다루고, Appium은 모바일 운영체제가 제공하는 **접근성 UI 트리**를 다룹니다. 다만 명령을 주고받는 규약은 웹 자동화의 표준인 **WebDriver 프로토콜**을 그대로 이어받아서, Selenium을 써 본 사람이라면 `find_element`, `click`, `send_keys` 같은 개념이 낯설지 않습니다. 반대로 Playwright의 자동 대기·네트워크 가로채기 같은 편의 기능은 Appium에 기본 제공되지 않으므로, 대기와 동기화는 테스트 작성자가 직접 설계해야 합니다.

### Q. 모든 모바일 테스트를 Appium으로 자동화하면 되나요?

A. 아닙니다. UI 자동화는 느리고 환경 의존성이 크며 깨지기 쉬운 편이라, 핵심 사용자 흐름 몇 개를 확인하는 용도로 제한하는 것이 일반적입니다. 로직 검증은 단위 테스트, 서버 연동은 API 테스트로 내려보내고, Appium은 "로그인부터 결제 완료까지 한 번 끝까지 이어지는가" 같은 화면 수준의 시나리오에 집중시키는 편이 비용 대비 효과가 큽니다. 이 글은 Appium의 구조와 작성법을 설명하며, 글에 나오는 코드는 공식 문서의 API를 바탕으로 작성한 예시입니다. 필자가 특정 앱에서 실행한 성능 측정이나 운영 경험을 담고 있지 않습니다.

## 먼저 알아둘 기반 기술

이 절은 본문의 「Appium이란 무엇이고 왜 필요한가」「Appium 2 구조」「환경 준비와 세션 시작」「요소 찾기」「대기와 동기화」를 이해하는 데 필요한 사전 개념을 가장 밑바닥부터 쌓습니다. 클라이언트와 서버가 HTTP로 대화하는 방식에서 출발해, 그 위에 올라간 WebDriver 규약, 모바일 운영체제가 앱 화면을 구조화해 노출하는 방식, 테스트가 돌아가는 기기의 종류, 마지막으로 화면이 비동기로 바뀐다는 사실 순서로 이어집니다. 끝의 연결 지도 표에서 각 개념이 본문 어느 절로 이어지는지 확인할 수 있습니다.

### 클라이언트-서버와 HTTP 요청: 명령을 주고받는 가장 기본 단위

**클라이언트-서버(client-server)** 구조는 요청을 보내는 쪽(클라이언트)과 받아서 처리하는 쪽(서버)이 나뉜 구조입니다. 식당에서 손님이 주문서를 주면 주방이 요리해 내보내는 모습과 같습니다. 웹에서 이 주문서 역할을 하는 약속이 **HTTP(HyperText Transfer Protocol)**입니다. 요청에는 `GET`(조회), `POST`(생성·실행), `DELETE`(삭제) 같은 동작과 주소(URL), 그리고 필요하면 JSON 형태의 본문이 들어 있고, 응답에는 성공·실패를 나타내는 상태 코드(200, 404 등)와 JSON 본문이 담깁니다.

```bash
# HTTP 요청의 모양: 서버 상태를 묻는 가장 단순한 예
curl -s http://127.0.0.1:4723/status
```

이 개념이 필요한 이유는 Appium이 바로 이 구조로 동작하기 때문입니다. 테스트 스크립트는 클라이언트이고, 기기를 직접 조작하는 쪽은 별도로 실행 중인 Appium 서버입니다. 둘은 같은 컴퓨터에 있어도 되고, 네트워크 너머의 장비에 있어도 됩니다. 이 사실은 아래 「Appium이란 무엇이고 왜 필요한가」 절에서 전체 구조를 볼 때, 그리고 「CI와 디바이스 팜」 절에서 서버를 원격에 두는 방식을 다룰 때 다시 쓰입니다.

### WebDriver 프로토콜: 브라우저 자동화에서 온 표준 명령 규약

**WebDriver**는 W3C(World Wide Web Consortium)가 표준으로 정한, "자동화 클라이언트가 HTTP로 이런 모양의 요청을 보내면 서버는 이렇게 동작해야 한다"는 규약입니다. 처음에는 Selenium이 브라우저를 조작하려고 만든 규약이었고, 표준이 된 뒤에는 브라우저가 아닌 대상에도 같은 규약을 쓸 수 있게 되었습니다. 대표 동작은 세션 만들기(`POST /session`), 요소 찾기(`POST /session/{id}/element`), 요소 클릭(`POST /session/{id}/element/{eid}/click`), 세션 종료(`DELETE /session/{id}`)입니다. 여기서 **세션(session)**은 "이 테스트가 이 기기와 맺은 대화 한 번"이라고 생각하면 됩니다.

```text
POST   /session                                   세션 시작 (capabilities 전달)
POST   /session/{id}/element                      요소 찾기 (using + value)
POST   /session/{id}/element/{elementId}/click    요소 클릭
GET    /session/{id}/screenshot                   스크린샷
DELETE /session/{id}                              세션 종료
```

Appium은 이 규약을 그대로 이어받고 모바일에만 필요한 명령을 확장해 얹은 서버입니다. 그래서 Selenium 경험이 있으면 코드 작성법이 비슷하게 느껴지고, 반대로 이 규약을 모르면 `capabilities`가 왜 필요한지, 요소 찾기에 왜 `using`과 `value`가 쌍으로 나오는지 이해하기 어렵습니다. 이 내용은 아래 「환경 준비와 세션 시작」 절에서 capabilities를 구성할 때, 「요소 찾기」 절에서 로케이터 전략을 고를 때 직접 쓰입니다.

### 모바일 앱의 UI 트리와 접근성: 화면을 "요소의 트리"로 보는 방법

화면에 보이는 버튼과 입력창은 운영체제 안에서 **UI 요소(element)**들이 부모-자식으로 연결된 **트리(tree)** 구조로 관리됩니다. 안드로이드와 iOS는 모두 시각장애인용 화면 읽기 프로그램을 지원하려고 이 트리를 **접근성(accessibility) 정보**로 바깥에 공개합니다. 각 요소는 종류(버튼, 텍스트 입력 등), 텍스트, 식별자, 화면상 위치와 크기, 활성 여부 같은 속성을 가집니다. UI 자동화 프레임워크는 이 정보를 읽어 "이 요소를 눌러라"는 명령을 수행합니다. 안드로이드에서는 Google의 UiAutomator2 계열 프레임워크가, iOS에서는 Apple의 XCTest 계열 UI 테스트 프레임워크(XCUITest)가 이 역할을 맡습니다.

```xml
<!-- 안드로이드 UI 트리를 XML로 본 단순화한 예시 (속성은 실제 앱마다 다름) -->
<android.widget.FrameLayout>
  <android.widget.EditText resource-id="com.example.shop:id/email" text="" />
  <android.widget.Button   resource-id="com.example.shop:id/login" content-desc="로그인" text="로그인" />
</android.widget.FrameLayout>
```

이 개념이 중요한 이유는 Appium에서 "요소를 찾는다"가 곧 이 트리에서 속성 값으로 검색한다는 뜻이기 때문입니다. 앱 개발자가 식별자(`resource-id`, `content-desc`, iOS의 `accessibilityIdentifier`)를 붙여 주지 않았다면 테스트 쪽에서 쓸 단단한 손잡이가 없고, 위치나 텍스트에 기대는 깨지기 쉬운 로케이터로 내려가게 됩니다. 이 내용은 아래 「Appium 2 구조」 절에서 드라이버가 플랫폼 프레임워크에 연결되는 모습으로, 「요소 찾기」 절에서 로케이터 선택 기준으로 이어집니다.

### 에뮬레이터·시뮬레이터·실기기와 adb: 테스트가 돌아가는 곳

모바일 테스트를 실행할 대상은 크게 세 가지입니다. 안드로이드 **에뮬레이터(emulator)**와 iOS **시뮬레이터(simulator)**는 컴퓨터 안에서 기기를 흉내 내는 가상 환경이라 준비가 빠르고 자동화하기 쉽지만 실제 하드웨어 동작(카메라, 센서, 제조사별 변형, 성능)을 완전히 대신하지는 못합니다. **실기기(real device)**는 현실에 가장 가깝지만 연결·권한·관리 비용이 듭니다. 안드로이드에서는 **adb(Android Debug Bridge)**라는 명령행 도구로 기기와 통신하며, 연결된 기기 목록을 확인하고 앱을 설치하거나 로그를 보는 데 씁니다.

```bash
adb devices                           # 연결된 기기·에뮬레이터 목록
adb shell getprop ro.build.version.release   # 안드로이드 버전 확인
adb shell dumpsys window | grep mCurrentFocus  # 지금 화면의 패키지/액티비티 확인
```

이 개념이 필요한 이유는 Appium 세션을 시작할 때 "어느 기기에서, 어떤 앱을"을 정확히 지정해야 하기 때문입니다. 기기를 어떻게 연결하고 식별하는지 모르면 세션 시작 단계에서 막힙니다. 이 내용은 아래 「환경 준비와 세션 시작」 절의 사전 점검과 capabilities 값 설정에서 쓰이고, 「CI와 디바이스 팜」 절에서 기기 종류별 장단점 비교로 이어집니다.

### 비동기 UI와 동기화: 화면은 명령보다 늦게 바뀐다

사람이 버튼을 누르면 화면이 바뀌기까지 시간이 걸립니다. 화면 전환 애니메이션, 서버 응답 대기, 로딩 스피너, 광고 같은 요소가 끼어들기 때문입니다. 이것이 **비동기(asynchronous)** 동작입니다. 자동화 스크립트는 사람보다 훨씬 빠르게 다음 명령을 보내므로, "아직 화면이 안 바뀌었는데 다음 요소를 찾으라고 명령"하는 일이 쉽게 생깁니다. 이때 요소가 없다는 오류가 나고, 같은 테스트가 어떤 때는 통과하고 어떤 때는 실패하는 **불안정한(flaky) 테스트**가 됩니다. 이를 막으려면 "원하는 상태가 될 때까지 정해진 시간 안에서 기다린 후 진행"하는 **동기화(synchronization)**가 필요합니다.

```python
import time
time.sleep(5)   # 고정 대기: 빠르면 시간 낭비, 느리면 여전히 실패 -> 좋은 동기화가 아님
```

이 개념은 아래 「대기와 동기화: 불안정 테스트 줄이기」 절의 출발점입니다. 고정 대기와 조건 대기의 차이, 암묵적 대기와 명시적 대기를 섞으면 생기는 문제까지 같은 뿌리에서 나옵니다. 앞서 기반 기술에서 본 비동기 UI의 성질을 이해하면 그 절의 규칙이 "왜 그렇게 해야 하는지"가 분명해집니다.

### 기반 개념과 본문 절의 연결 지도

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
|---|---|---|
| 클라이언트-서버와 HTTP | Appium이란 무엇이고 왜 필요한가 / CI와 디바이스 팜 | 스크립트와 Appium 서버가 분리된 구조, 원격 서버 연결 |
| WebDriver 프로토콜 | 환경 준비와 세션 시작 / 요소 찾기 | 세션·capabilities 구조, using+value 로케이터 쌍의 의미 |
| UI 트리와 접근성 | Appium 2 구조 / 요소 찾기 | 드라이버가 접근하는 대상, 식별자 속성 기반 로케이터 선택 |
| 에뮬레이터·시뮬레이터·실기기와 adb | 환경 준비와 세션 시작 / CI와 디바이스 팜 | 기기 식별·사전 점검, 기기 종류별 선택 기준 |
| 비동기 UI와 동기화 | 대기와 동기화: 불안정 테스트 줄이기 / 제스처 | 조건 대기 설계, 스크롤 후 요소 확인 |
| 위 개념 전체 | 테스트 설계 / 업무 예시 / 적용 체크리스트 | Page Object 설계와 시나리오 작성 시 개념 재사용 |

## Appium이란 무엇이고 왜 필요한가

모바일 앱 테스트를 수작업으로만 하면 릴리스마다 같은 확인을 반복해야 하고 기기와 OS 버전 조합이 늘수록 부담이 커집니다. 플랫폼 공식 도구(안드로이드의 Espresso, iOS의 XCUITest)도 있지만 이들은 각 플랫폼 전용 언어와 프로젝트에 묶이는 경우가 많습니다. Appium의 제안은 "앱 안에 무엇도 심지 않고(배포용 앱 그대로), 하나의 표준 규약(WebDriver)으로, 원하는 언어로 테스트를 쓴다"는 것입니다.

앞서 기반 기술에서 본 클라이언트-서버 구조를 Appium에 그대로 대입하면 아래 그림과 같습니다. 테스트 스크립트(클라이언트)는 HTTP로 WebDriver 명령을 Appium 서버에 보내고, 서버는 요청을 플랫폼별 **드라이버(driver)**에 넘기고, 드라이버는 기기 안에서 돌아가는 자동화 서버를 통해 앱을 조작한 뒤 결과를 거슬러 올려 돌려줍니다.

<figure class="article-figure"><img src="{{ '/assets/images/appium-architecture-flow.svg' | relative_url }}" alt="테스트 스크립트가 HTTP로 Appium 서버에 W3C WebDriver 명령을 보내고 서버가 UiAutomator2 또는 XCUITest 드라이버를 통해 기기 안의 자동화 서버가 앱을 조작하는 구조"><figcaption>그림. 테스트 스크립트 → Appium 서버 → 플랫폼 드라이버 → 기기 안 자동화 서버 → 앱 순서로 명령이 전달되고 결과가 되돌아온다. 이미지 출처: 직접 제작</figcaption></figure>

선택지를 비교하면 Appium의 위치가 더 분명해집니다. 아래 표는 일반적인 특성의 비교이며, 팀의 언어·플랫폼·앱 구조에 따라 판단이 달라집니다.

| 항목 | Appium | Espresso (안드로이드) | XCUITest (iOS) | 크로스 플랫폼 간단 도구(Maestro 등) |
|---|---|---|---|---|
| 지원 플랫폼 | 안드로이드·iOS 등 드라이버별 | 안드로이드 전용 | iOS 전용 | 도구에 따라 다름 |
| 테스트 작성 언어 | Python·Java·JS 등 클라이언트가 있는 언어 | 주로 Java/Kotlin | 주로 Swift/Objective-C | 선언형 파일(YAML 등) 위주 |
| 앱 수정 필요 | 보통 불필요(배포 앱 그대로) | 앱 프로젝트와 함께 빌드 | 앱 프로젝트와 함께 빌드 | 보통 불필요 |
| 실행 속도 | 서버·네트워크 경유로 상대적으로 느린 편 | 앱과 같은 프로세스에서 빠른 편 | 빠른 편 | 도구마다 다름 |
| 강점 | 언어 선택 자유, 두 플랫폼 공통 코드 구조 | 동기화가 안정적, 빠름 | 플랫폼 공식 도구 | 낮은 진입 장벽 |
| 약점 | 환경 구성이 복잡하고 동기화 직접 관리 | 안드로이드만 | iOS만 | 세밀한 제어·확장성 한계 가능 |

## Appium 2 구조: 서버·드라이버·플러그인

현재 Appium은 2.x 계열이 표준이며, 1.x와 가장 큰 차이는 **서버 본체와 드라이버를 분리**했다는 점입니다. Appium 2 서버는 WebDriver 요청을 받는 껍데기이고, 안드로이드를 조작하는 능력(UiAutomator2 드라이버)이나 iOS를 조작하는 능력(XCUITest 드라이버)은 필요한 것만 별도로 설치합니다. 여기에 서버 동작을 확장하는 **플러그인(plugin)**이 더해집니다. 이 구조 덕분에 서버를 업데이트하지 않고도 드라이버만 갱신할 수 있고, 쓰지 않는 플랫폼의 의존성을 설치하지 않아도 됩니다.

| 구성 요소 | 역할 | 대표 예 |
|---|---|---|
| Appium 서버 | WebDriver 요청 수신·세션 관리·드라이버 호출 | `appium` 명령으로 실행, 기본 포트 4723 |
| 드라이버 | 특정 플랫폼을 실제로 조작하는 구현 | UiAutomator2(안드로이드), XCUITest(iOS), Espresso(안드로이드) |
| 플러그인 | 서버 동작을 가로채거나 확장 | 이미지 비교, 명령 확장 등 선택 기능 |
| 클라이언트 라이브러리 | 테스트 코드에서 쓰는 언어별 API | Appium-Python-Client, java-client, WebdriverIO 등 |
| 기기 안 자동화 서버 | 기기 내부에서 UI 트리를 읽고 입력을 주입 | UiAutomator2 서버 앱, WebDriverAgent |

앞서 기반 기술에서 본 UI 접근성 트리와 연결해 보면, 안드로이드의 UiAutomator2 드라이버는 기기에 작은 자동화 서버 앱을 설치하고, 이 앱이 안드로이드가 공개하는 UI 정보를 읽어 요소 찾기와 클릭 요청을 처리합니다. iOS의 XCUITest 드라이버는 **WebDriverAgent**라는 보조 앱을 기기나 시뮬레이터에 올려 같은 역할을 하게 합니다. iOS 쪽은 Xcode와 개발자 서명 설정이 필요한 점이 환경 준비의 주요 장애물이 됩니다. 자세한 요구 사항은 각 드라이버의 공식 문서를 확인해야 합니다.

```bash
# Appium 2 서버 설치와 드라이버 설치 (Node.js가 먼저 필요하며, 지원 버전은 공식 문서 확인)
npm install -g appium

appium driver install uiautomator2      # 안드로이드용
appium driver install xcuitest          # iOS용 (macOS + Xcode 환경)
appium driver list --installed          # 설치된 드라이버 확인

appium                                  # 서버 시작 (기본 http://0.0.0.0:4723)
```

설치 후 `appium driver list --installed`의 출력은 아래와 같은 모양입니다. 버전 숫자는 설치 시점에 따라 다르므로 자리 표시로 적었습니다.

```text
✔ Listing installed drivers
- uiautomator2@x.y.z [installed (npm)]
```

1.x에서 2.x로 오면서 바뀐 점 중 실무에서 가장 자주 걸리는 것은 두 가지입니다. 첫째, 서버 기본 경로가 `/wd/hub`에서 `/`로 바뀌었습니다. 1.x 시절 예제를 복사하면 연결 주소가 어긋납니다. 둘째, 벤더 접두사가 없는 표준 외 capability 이름은 허용되지 않고 `appium:` 접두사를 붙여야 합니다. 두 번째 규칙은 다음 절에서 자세히 설명합니다.

## 환경 준비와 세션 시작

본격적으로 코드를 쓰기 전에 사전 점검 목록을 만들어 두면 시간 낭비를 크게 줄일 수 있습니다. 아래는 안드로이드 에뮬레이터 기준의 점검 순서입니다.

```bash
# 1. 안드로이드 SDK 경로 확인 (Appium이 adb를 찾는 데 사용)
echo $ANDROID_HOME            # 값이 비어 있으면 SDK 경로를 설정해야 함

# 2. 기기 연결 확인
adb devices
# List of devices attached
# emulator-5554   device      <- "device" 상태여야 한다 ("unauthorized"/"offline"이면 문제)

# 3. 테스트 대상 앱 파일 확인 (경로는 예시)
ls ./app/build/outputs/apk/debug/app-debug.apk

# 4. Appium 서버가 떠 있는지 확인
curl -s http://127.0.0.1:4723/status
```

세션을 시작할 때 서버에 전달하는 설정 묶음이 **capabilities**입니다. "어떤 플랫폼에서, 어떤 드라이버로, 어떤 앱을 실행해 달라"는 요청서입니다. 기반 기술에서 본 `POST /session` 요청의 본문에 해당합니다. WebDriver 표준이 정한 이름(`platformName` 등)은 그대로 쓰고, Appium이 추가한 이름은 `appium:` 접두사를 붙입니다.

| capability | 의미 | 예시 값 |
|---|---|---|
| `platformName` | 대상 플랫폼 (표준 이름) | `Android`, `iOS` |
| `appium:automationName` | 사용할 드라이버 | `UiAutomator2`, `XCUITest` |
| `appium:deviceName` | 기기 이름(안드로이드는 사실상 식별용 라벨) | `emulator-5554` |
| `appium:platformVersion` | OS 버전 | `14` |
| `appium:app` | 설치할 앱 파일 경로 또는 URL | `./app-debug.apk` |
| `appium:appPackage`, `appium:appActivity` | 이미 설치된 앱을 지정해 실행 | `com.example.shop`, `.MainActivity` |
| `appium:noReset` | 세션 시작 시 앱 상태 초기화를 건너뜀 | `true` / `false` |
| `appium:autoGrantPermissions` | 안드로이드 권한 자동 허용 | `true` |
| `appium:newCommandTimeout` | 명령이 없을 때 세션을 유지하는 시간(초) | `120` |

이 값들로 Python 클라이언트에서 세션을 시작하는 예시입니다. 필요한 패키지는 `pip install Appium-Python-Client pytest`로 설치합니다.

```python
from appium import webdriver
from appium.options.android import UiAutomator2Options

caps = {
    "platformName": "Android",
    "appium:automationName": "UiAutomator2",
    "appium:deviceName": "emulator-5554",
    "appium:app": "./app/build/outputs/apk/debug/app-debug.apk",
    "appium:autoGrantPermissions": True,
    "appium:newCommandTimeout": 120,
}

options = UiAutomator2Options().load_capabilities(caps)

# Appium 2의 서버 주소는 /wd/hub 없이 루트 경로를 사용한다
driver = webdriver.Remote("http://127.0.0.1:4723", options=options)
try:
    print(driver.current_activity)     # 현재 액티비티 (안드로이드 전용 속성)
finally:
    driver.quit()                      # 세션 종료는 반드시 보장한다
```

`driver.quit()`을 `finally`로 감싼 이유는 테스트가 실패해도 세션을 반드시 종료해야 기기와 서버 자원이 정리되기 때문입니다. 세션이 정리되지 않으면 다음 테스트가 같은 기기를 쓰지 못하거나 유령 세션이 남을 수 있습니다. 실제 프로젝트에서는 아래 「테스트 설계」 절에서 소개하는 pytest 픽스처로 이 정리를 자동화합니다.

세션 시작이 실패할 때는 서버 콘솔 로그가 가장 정확한 단서입니다. 흔한 원인과 확인 방법을 표로 정리합니다.

| 증상 | 가능한 원인 | 확인·조치 |
|---|---|---|
| 연결 거부 | 서버 미실행 또는 주소·포트 불일치 | `curl /status`로 확인, 1.x의 `/wd/hub` 경로를 쓰고 있지 않은지 점검 |
| 드라이버를 찾을 수 없다는 오류 | `automationName`에 해당하는 드라이버 미설치 | `appium driver list --installed` |
| 기기를 찾을 수 없다는 오류 | adb에 기기가 `device`로 보이지 않음 | `adb devices`, 에뮬레이터 부팅 완료 확인 |
| 잘못된 capability 오류 | `appium:` 접두사 누락 또는 오타 | capabilities 이름 재확인 |
| 앱 설치 실패 | APK 경로 오류, 서명·ABI 불일치 | 경로 확인, `adb install`로 직접 설치해 오류 메시지 확인 |

## 요소 찾기: 로케이터 전략과 선택 기준

세션을 만들었다면 다음은 화면의 요소를 찾는 일입니다. WebDriver는 요소를 "찾는 방법(using)"과 "찾을 값(value)"의 쌍으로 지정하고, Appium 클라이언트는 이를 `AppiumBy` 상수로 제공합니다. 앞서 기반 기술에서 본 UI 트리의 속성이 곧 검색 키입니다.

```python
from appium.webdriver.common.appiumby import AppiumBy

# 1. 접근성 ID: 안드로이드의 content-desc, iOS의 accessibilityIdentifier
driver.find_element(AppiumBy.ACCESSIBILITY_ID, "login_button")

# 2. 리소스 ID: 안드로이드의 resource-id (패키지명 접두사 포함)
driver.find_element(AppiumBy.ID, "com.example.shop:id/email")

# 3. 플랫폼 전용 선택자
driver.find_element(AppiumBy.ANDROID_UIAUTOMATOR,
                    'new UiSelector().text("로그인")')
driver.find_element(AppiumBy.IOS_PREDICATE, 'label == "로그인"')
driver.find_element(AppiumBy.IOS_CLASS_CHAIN,
                    '**/XCUIElementTypeButton[`label == "로그인"`]')

# 4. XPath: 마지막 수단. 느리고 구조 변경에 약하다
driver.find_element(AppiumBy.XPATH, '//android.widget.Button[@text="로그인"]')
```

로케이터는 "어떤 것이 더 믿을 만한가"로 순서를 매길 수 있습니다. 핵심 기준은 **UI 구조나 문구가 바뀌어도 값이 유지되는가**입니다. 개발자와 합의해 테스트 전용 식별자를 붙이는 것이 가장 단단하고, 위치·문구·깊은 XPath에 기대는 것이 가장 약합니다.

| 로케이터 | 안정성 | 속도 | 크로스 플랫폼 공유 | 사용 판단 |
|---|---|---|---|---|
| 접근성 ID | 높음(개발자가 의도적으로 부여) | 빠름 | 가능(양 플랫폼 같은 이름으로 합의 시) | 1순위. 접근성 개선과 겸할 수 있다 |
| 리소스 ID | 높음 | 빠름 | 안드로이드 전용 | 접근성 ID가 없을 때 안드로이드에서 사용 |
| 플랫폼 전용 선택자 | 중간 | 빠른 편 | 불가 | 복합 조건이 필요할 때 |
| 텍스트 기반 | 낮음(문구·번역 변경에 취약) | 보통 | 부분적 | 다국어 앱에서는 피한다 |
| XPath | 낮음(구조 변경에 취약) | 느린 편 | 플랫폼별 다름 | 다른 방법이 없을 때만 최소 범위로 |

요소의 속성이 무엇인지 모를 때는 화면 구조를 XML로 내려받아 읽거나 **Appium Inspector**(화면 구조를 시각적으로 보여 주는 공식 도구)를 사용합니다.

```python
# 현재 화면의 UI 트리를 XML 문자열로 받아 로케이터 후보를 찾는다
xml = driver.page_source
with open("screen.xml", "w", encoding="utf-8") as f:
    f.write(xml)
```

텍스트 입력창을 찾아 값을 넣고 버튼을 누르는 가장 짧은 흐름은 다음과 같습니다. 이 코드는 화면이 이미 준비되었다는 가정이 들어 있어서, 다음 절의 대기 규칙 없이 그대로 쓰면 불안정해집니다.

```python
email = driver.find_element(AppiumBy.ACCESSIBILITY_ID, "email_input")
email.send_keys("tester@example.com")

driver.find_element(AppiumBy.ACCESSIBILITY_ID, "password_input").send_keys("pass1234!")
driver.find_element(AppiumBy.ACCESSIBILITY_ID, "login_button").click()
```

## 대기와 동기화: 불안정 테스트 줄이기

앞서 기반 기술에서 본 대로 화면은 명령보다 늦게 바뀝니다. 가장 흔한 임시방편은 `time.sleep(5)`처럼 고정 시간을 기다리는 것인데, 빠른 환경에서는 시간을 낭비하고 느린 환경에서는 여전히 실패합니다. 올바른 접근은 **"원하는 조건이 참이 될 때까지 최대 N초 동안 짧은 간격으로 확인하다가, 참이 되면 즉시 진행"**하는 명시적 대기(explicit wait)입니다. Selenium의 `WebDriverWait`를 Appium에서도 그대로 사용합니다.

```python
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from appium.webdriver.common.appiumby import AppiumBy

def wait_visible(driver, by, value, timeout=15):
    """요소가 화면에 보일 때까지 기다린 뒤 반환한다. 시간 안에 안 보이면 TimeoutException."""
    return WebDriverWait(driver, timeout).until(
        EC.visibility_of_element_located((by, value))
    )

def wait_clickable(driver, by, value, timeout=15):
    return WebDriverWait(driver, timeout).until(
        EC.element_to_be_clickable((by, value))
    )

wait_clickable(driver, AppiumBy.ACCESSIBILITY_ID, "login_button").click()
home_title = wait_visible(driver, AppiumBy.ACCESSIBILITY_ID, "home_title")
assert home_title.text == "홈"
```

대기에서 지켜야 할 원칙을 정리합니다.

| 원칙 | 이유 |
|---|---|
| 고정 `sleep` 대신 조건 대기를 쓴다 | 환경 속도에 관계없이 필요한 만큼만 기다린다 |
| 행동 직전이 아니라 "다음에 필요한 상태"를 기다린다 | 클릭 후 결과 화면의 핵심 요소를 기다리면 전환 완료까지 함께 확인된다 |
| 암묵적 대기(implicit wait)와 명시적 대기를 섞지 않는다 | 두 대기가 겹치면 실패 시 대기 시간이 예측 불가능해진다는 점이 알려져 있다. 하나만 고른다 |
| 타임아웃 값에 이유를 둔다 | 너무 짧으면 불안정, 너무 길면 실패 피드백이 느려진다. 화면별 기대 시간을 근거로 정한다 |
| 실패 시 증거를 남긴다 | 스크린샷과 `page_source`를 저장하면 재현 없이도 원인을 좁힐 수 있다 |

실패 증거를 자동으로 남기려면 pytest 훅을 쓸 수 있습니다. 아래는 테스트가 실패했을 때 스크린샷과 화면 구조를 저장하는 `conftest.py` 예시입니다. 이 코드는 구조를 설명하기 위한 예시이며, 프로젝트의 실제 디렉터리 구조에 맞게 조정해야 합니다.

```python
# conftest.py
import pytest
from appium import webdriver
from appium.options.android import UiAutomator2Options

@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if report.when == "call" and report.failed:
        driver = item.funcargs.get("driver")
        if driver is not None:
            safe = item.nodeid.replace("/", "_").replace("::", "__")
            driver.get_screenshot_as_file(f"artifacts/{safe}.png")
            with open(f"artifacts/{safe}.xml", "w", encoding="utf-8") as f:
                f.write(driver.page_source)

@pytest.fixture
def driver():
    caps = {
        "platformName": "Android",
        "appium:automationName": "UiAutomator2",
        "appium:deviceName": "emulator-5554",
        "appium:app": "./app/build/outputs/apk/debug/app-debug.apk",
        "appium:autoGrantPermissions": True,
    }
    drv = webdriver.Remote("http://127.0.0.1:4723",
                           options=UiAutomator2Options().load_capabilities(caps))
    yield drv
    drv.quit()          # 테스트 성공·실패와 관계없이 세션 정리
```

## 제스처: 스크롤·스와이프·탭

모바일 앱에는 웹에는 없는 입력이 많습니다. 목록 스크롤, 화면 밀기(swipe), 길게 누르기, 두 손가락 확대 같은 **제스처(gesture)**입니다. WebDriver 표준에는 **Actions API**라는 저수준 방법이 있어 터치 포인터의 이동·누름·뗌을 조합해 어떤 제스처든 만들 수 있지만 코드가 길어집니다. 그래서 Appium 드라이버들은 자주 쓰는 제스처를 **`mobile:` 명령**으로 제공합니다. 이 명령은 드라이버마다 이름과 인자가 다르므로 사용하는 드라이버의 공식 문서를 기준으로 삼아야 합니다. 아래는 안드로이드 UiAutomator2 드라이버의 스크롤 제스처 예시입니다.

```python
def scroll_until_visible(driver, by, value, max_swipes=8):
    """아래로 스크롤하며 요소가 나타나는지 확인한다. 나타나면 요소를 반환한다."""
    for _ in range(max_swipes):
        found = driver.find_elements(by, value)
        if found and found[0].is_displayed():
            return found[0]
        # 화면 중앙 영역을 기준으로 아래 방향 스크롤 (좌표값은 해상도에 맞춰 조정 필요)
        driver.execute_script("mobile: scrollGesture", {
            "left": 100, "top": 400, "width": 600, "height": 1200,
            "direction": "down", "percent": 0.75,
        })
    raise AssertionError(f"{value} 요소를 {max_swipes}번 스크롤해도 찾지 못했습니다")
```

이 함수는 `find_element`가 아니라 `find_elements`(복수형)를 쓴다는 점에 주목하세요. 복수형은 요소가 없을 때 예외 대신 빈 리스트를 돌려주므로 "나타났는가"를 확인하는 반복문에 적합합니다. 또한 스크롤 후에는 화면이 안정될 때까지 짧은 시간이 필요할 수 있으니, 정말 필요하다면 스크롤 직후에도 위의 명시적 대기를 사용합니다.

좌표를 직접 지정하는 방식은 화면 크기가 다른 기기에서 깨지기 쉽습니다. 기기별 해상도에 따라 좌표를 계산하거나, 스크롤 가능한 컨테이너 요소를 먼저 찾아 그 요소를 기준으로 제스처를 지정하는 방식이 더 견고합니다.

```python
# 스크롤 컨테이너 요소를 기준으로 제스처 지정 (화면 해상도에 덜 의존)
container = driver.find_element(AppiumBy.ID, "com.example.shop:id/product_list")
driver.execute_script("mobile: scrollGesture", {
    "elementId": container.id,
    "direction": "down",
    "percent": 1.0,
})
```

iOS XCUITest 드라이버는 `mobile: scroll`, `mobile: swipe`처럼 다른 이름과 인자를 씁니다. 플랫폼마다 코드를 분기해야 하는 대표적인 부분이므로, 아래 「테스트 설계」 절에서 소개하는 구조처럼 제스처 구현을 한 곳에 모아 두는 편이 좋습니다.

## 테스트 설계: Page Object와 상태 초기화

기초 문법을 넘어서 유지보수 가능한 테스트를 만들려면 구조가 필요합니다. 로케이터와 동작이 테스트 곳곳에 흩어져 있으면, 화면의 식별자 하나가 바뀔 때 수십 곳을 고쳐야 합니다. **Page Object 패턴**은 화면 하나를 클래스 하나로 표현하고, 그 화면의 로케이터와 동작을 클래스 안에 모으는 설계 방식입니다. 테스트는 "로그인 화면에서 로그인한다" 같은 업무 언어로 읽히고, 로케이터가 바뀌면 클래스 한 곳만 고치면 됩니다.

```python
# pages/login_page.py
from appium.webdriver.common.appiumby import AppiumBy
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

class LoginPage:
    EMAIL = (AppiumBy.ACCESSIBILITY_ID, "email_input")
    PASSWORD = (AppiumBy.ACCESSIBILITY_ID, "password_input")
    SUBMIT = (AppiumBy.ACCESSIBILITY_ID, "login_button")
    ERROR = (AppiumBy.ACCESSIBILITY_ID, "login_error")

    def __init__(self, driver, timeout=15):
        self.driver = driver
        self.wait = WebDriverWait(driver, timeout)

    def login(self, email, password):
        self.wait.until(EC.visibility_of_element_located(self.EMAIL)).send_keys(email)
        self.driver.find_element(*self.PASSWORD).send_keys(password)
        self.wait.until(EC.element_to_be_clickable(self.SUBMIT)).click()

    def error_text(self):
        return self.wait.until(EC.visibility_of_element_located(self.ERROR)).text
```

```python
# tests/test_login.py
from pages.login_page import LoginPage

def test_login_with_wrong_password_shows_error(driver):
    page = LoginPage(driver)
    page.login("tester@example.com", "wrong-password")
    assert "일치하지" in page.error_text()
```

앱 상태를 어떻게 초기화할지도 설계 결정입니다. 매 테스트마다 앱을 새로 설치·초기화하면 격리는 확실하지만 느리고, 상태를 유지하면 빠르지만 테스트끼리 영향을 주고받기 쉽습니다. 아래 표는 선택지를 정리한 것입니다.

| 방식 | 격리 | 속도 | 적합한 상황 |
|---|---|---|---|
| 테스트마다 새 세션과 앱 초기화(`noReset=false`) | 높음 | 느림 | 로그인 상태 등이 결과에 영향을 주는 핵심 시나리오 |
| 세션 유지, 테스트 사이에 앱만 재시작 | 중간 | 중간 | 서로 독립적인 화면 확인 테스트 |
| 딥링크로 원하는 화면에 바로 진입 | 중간 | 빠름 | 로그인 이후 화면을 반복 검증할 때(앱이 딥링크를 지원해야 함) |
| API로 테스트 데이터를 미리 만든 뒤 UI는 확인만 | 높음 | 빠름 | 장바구니·주문처럼 데이터 준비가 오래 걸리는 시나리오 |

마지막 방식은 특히 효과적입니다. 앞서 서두에서 UI 자동화를 핵심 흐름에 집중시키라고 했듯이, 데이터 준비는 API나 DB 시드로 처리하고 UI 테스트는 "화면이 올바르게 보여 주는가"에만 시간을 쓰는 구조가 가장 안정적입니다. 이 접근은 이미 있는 계정·상품 데이터를 사용하는 경우에도 같은 원칙으로 적용됩니다. 테스트 데이터와 개인정보를 어떻게 다룰지는 별도의 주제이므로, 운영 계정이나 실제 고객 데이터를 테스트에 쓰지 않는 것을 기본 원칙으로 삼으세요.

## CI와 디바이스 팜

로컬에서 돌아가는 테스트를 CI(지속적 통합) 서버에서 돌리려면 두 가지가 필요합니다. 기기(또는 에뮬레이터)와 Appium 서버를 CI 환경 안에서 준비하는 일입니다. 앞서 기반 기술에서 본 대로 서버와 클라이언트는 분리되어 있으므로 서버가 어디에 있든 주소만 맞으면 됩니다. 아래는 CI 작업 안에서 서버를 백그라운드로 띄우고 준비를 기다린 뒤 테스트를 실행하는 쉘 스크립트의 구조 예시입니다. 안드로이드 에뮬레이터 부팅과 같은 단계는 CI 제공자와 러너 종류에 따라 다르므로 생략했습니다.

```bash
#!/usr/bin/env bash
set -euo pipefail

# 1) Appium 서버를 백그라운드로 시작하고 로그를 파일로 남긴다
appium --log-level info > appium.log 2>&1 &
APPIUM_PID=$!
trap 'kill $APPIUM_PID || true' EXIT

# 2) 서버가 응답할 때까지 최대 30초 기다린다 (고정 sleep 대신 조건 대기)
for i in $(seq 1 30); do
  if curl -sf http://127.0.0.1:4723/status > /dev/null; then break; fi
  sleep 1
done

# 3) 기기가 준비되었는지 확인한다
adb wait-for-device
adb shell 'while [ "$(getprop sys.boot_completed)" != "1" ]; do sleep 1; done'

# 4) 테스트 실행, 실패 증거는 artifacts/에 모은다
mkdir -p artifacts
pytest -v tests/
```

여러 기기·OS 버전 조합을 확인하려면 **디바이스 팜(device farm)**, 즉 실기기나 에뮬레이터를 클라우드에서 대여해 주는 서비스를 고려할 수 있습니다. 이런 서비스는 보통 자신들의 Appium 호환 주소를 제공하고, 테스트 코드에서는 서버 주소와 capabilities만 바꾸면 됩니다. 기기 종류별 장단점은 다음과 같습니다.

| 실행 환경 | 장점 | 한계 | 어울리는 용도 |
|---|---|---|---|
| 안드로이드 에뮬레이터 | 무료, 자동화·초기화 쉬움, CI에 올리기 쉬움 | 하드웨어 기능·제조사 변형 재현 한계 | 기본 회귀 테스트 |
| iOS 시뮬레이터 | 빠르고 준비 쉬움(macOS 필요) | 실제 기기 센서·성능과 차이 | 화면·흐름 검증 |
| 실기기(자체 보유) | 현실에 가장 가까움 | 연결·전원·업데이트 관리 부담 | 출시 전 핵심 검증 |
| 클라우드 디바이스 팜 | 다양한 기기 조합을 빠르게 확보 | 비용, 네트워크 지연, 외부 서비스에 앱 업로드 | 기기 호환성 확인 |

외부 디바이스 팜에 앱을 올릴 때는 보안 정책을 먼저 확인해야 합니다. 배포 전 앱 파일에 내부 주소나 키가 들어 있을 수 있으므로, 조직의 외부 반출 규정에 맞는지 점검하고 필요하면 테스트 전용 빌드를 따로 만들어 올리세요.

## 업무 예시: 쇼핑 앱의 로그인에서 장바구니까지

가상의 쇼핑 앱에서 "로그인 → 상품 검색 → 장바구니 담기 → 장바구니 개수 확인" 흐름을 하나의 시나리오로 만든다고 가정해 보겠습니다. 이 시나리오는 설명을 위한 가상의 예이며, 아래 식별자와 문구는 실제 앱의 것이 아닙니다. 설계 순서는 다음과 같습니다.

1. **무엇을 확인할지 먼저 정한다.** 이 시나리오의 목적은 "로그인한 사용자가 상품을 장바구니에 담으면 장바구니 아이콘의 개수가 1이 된다"를 확인하는 것입니다. 가격 계산 규칙이나 재고 로직은 API·단위 테스트에서 이미 검증한다고 가정하고 UI 테스트에서는 제외합니다.
2. **로케이터를 개발팀과 합의한다.** 검색창, 첫 번째 상품, 담기 버튼, 장바구니 배지에 접근성 ID를 붙여 달라고 요청합니다. 이름은 두 플랫폼에서 같게 맞춥니다.
3. **데이터 준비는 UI 밖에서 한다.** 테스트 계정은 사전에 만들어 두고, 장바구니는 시나리오 시작 시 비어 있도록 API로 비웁니다(앱·서버가 제공하는 방법에 따라 달라짐).
4. **각 단계의 결과 상태를 기다린다.** 클릭마다 다음 화면의 핵심 요소가 보일 때까지 명시적으로 기다립니다.

```python
# tests/test_cart_flow.py
from appium.webdriver.common.appiumby import AppiumBy
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from pages.login_page import LoginPage

A11Y = AppiumBy.ACCESSIBILITY_ID

def test_add_first_search_result_to_cart(driver):
    wait = WebDriverWait(driver, 15)

    LoginPage(driver).login("tester@example.com", "pass1234!")
    wait.until(EC.visibility_of_element_located((A11Y, "home_title")))

    wait.until(EC.element_to_be_clickable((A11Y, "search_input"))).send_keys("keyboard")
    driver.find_element(A11Y, "search_submit").click()

    wait.until(EC.element_to_be_clickable((A11Y, "product_item_0"))).click()
    wait.until(EC.element_to_be_clickable((A11Y, "add_to_cart"))).click()

    badge = wait.until(EC.visibility_of_element_located((A11Y, "cart_badge")))
    assert badge.text == "1"
```

테스트가 통과했을 때의 pytest 출력은 대략 다음 모양입니다. 시간 값은 설명용 자리 표시이며 실제 측정값이 아닙니다.

```text
tests/test_cart_flow.py::test_add_first_search_result_to_cart PASSED          [100%]
============================== 1 passed in XX.XXs ==============================
```

이 테스트를 리뷰할 때는 "이 테스트가 실패하면 어떤 결함을 의미하는가"를 스스로 묻는 습관이 도움이 됩니다. 실패 메시지가 "cart_badge 요소를 15초 안에 찾지 못함"이라면 원인 후보는 장바구니 담기 동작 실패, 배지 식별자 변경, 서버 응답 지연, 네트워크 문제로 나뉩니다. 앞의 `conftest.py`가 저장해 주는 스크린샷과 화면 구조 XML을 보면 후보를 빠르게 좁힐 수 있고, 서버 쪽 로그나 Appium 서버 로그를 함께 보면 앱 문제와 자동화 환경 문제를 구분할 수 있습니다.

## 적용 체크리스트

도입이나 리뷰 시 다음 항목을 순서대로 점검하세요.

1. Appium으로 자동화할 시나리오가 "핵심 사용자 흐름"으로 제한되어 있는가? 로직 검증은 더 아래 층으로 내려 보냈는가?
2. Appium 2 기준으로 서버 주소(`/wd/hub` 없음), `appium:` 접두사, 드라이버 별도 설치가 반영되었는가?
3. 두 플랫폼에서 공유하는 접근성 ID를 개발팀과 합의했는가? XPath는 최후 수단으로만 쓰는가?
4. 고정 `sleep` 대신 명시적 대기를 쓰고, 암묵적 대기와 섞지 않았는가?
5. 좌표 기반 제스처가 해상도 의존성을 갖지 않도록 컨테이너 기준이나 계산식으로 작성했는가?
6. Page Object 등으로 로케이터와 동작이 한곳에 모여 있는가?
7. 테스트 데이터는 UI 밖(API·시드)에서 준비하고, 운영 계정이나 실제 고객 정보를 쓰지 않는가?
8. 실패 시 스크린샷, 화면 구조 XML, Appium 서버 로그를 자동으로 보관하는가?
9. 세션 종료(`quit`)가 실패 경로에서도 보장되는가?
10. 에뮬레이터와 실기기의 역할 분담, 외부 디바이스 팜 사용 시 보안 규정을 정했는가?

## 한계와 적용 기준 Q&A

### Q. Appium 테스트가 자꾸 깨집니다. 가장 먼저 무엇을 점검하나요?

A. 실패 원인을 "앱 결함", "자동화 코드 문제", "환경 문제" 세 가지로 먼저 나누세요. 요소를 찾지 못했다는 오류가 가장 흔한데, 이때 저장된 스크린샷으로 화면이 정말 기대한 상태인지부터 확인합니다. 화면이 기대와 같고 요소만 못 찾았다면 로케이터 변경이나 대기 부족, 화면이 다르다면 앱 흐름 변경이나 서버 응답 지연, 아예 세션이 안 열렸다면 환경 문제입니다. 같은 테스트를 몇 번 반복했을 때 결과가 달라진다면 동기화 문제일 가능성이 높으므로 고정 대기를 조건 대기로 바꾸는 것이 첫 처방입니다.

### Q. 앱 개발자가 접근성 ID를 붙여 주지 않으면 어떻게 하나요?

A. 가장 좋은 해결은 개발팀과 합의해 식별자를 추가하는 것입니다. 접근성 ID는 시각장애 사용자를 위한 접근성 품질 개선과도 맞닿아 있어 설득의 명분이 되기도 합니다. 당장 불가능하다면 리소스 ID, 플랫폼 전용 선택자 순으로 대안을 찾고, XPath와 좌표 기반 접근은 가장 마지막에 최소 범위로 사용합니다. 이런 임시 로케이터는 Page Object 안에 격리해 두어야 나중에 식별자가 추가되었을 때 한 곳만 바꿀 수 있습니다.

### Q. 에뮬레이터에서 통과하면 실기기에서도 통과한다고 봐도 되나요?

A. 보장되지 않습니다. 에뮬레이터는 제조사별 UI 변형, 실제 센서·카메라, 성능, 배터리·네트워크 조건을 완전히 재현하지 못합니다. 에뮬레이터는 빠른 회귀 확인용으로, 실기기는 출시 전 핵심 시나리오 확인용으로 역할을 나누는 것이 현실적입니다. 어떤 기기·OS 조합이 사용자 비율이 높은지는 서비스의 사용 통계를 근거로 정해야 하며 이 글에서는 특정 비율을 제시하지 않습니다.

### Q. Selenium 경험자가 Appium으로 넘어올 때 가장 조심할 점은 무엇인가요?

A. 두 가지입니다. 첫째, 웹과 달리 모바일은 앱 상태(권한 팝업, 알림, 업데이트 안내, 키보드)가 테스트 흐름에 끼어드는 일이 잦아서 예외 상황을 설계에 포함해야 합니다. 둘째, 플랫폼별 차이(제스처 명령, 로케이터, 권한 처리)가 크므로 "하나의 코드로 두 플랫폼"을 처음부터 목표로 삼기보다, 공통 인터페이스는 Page Object로 정하고 플랫폼별 구현은 분리하는 방식으로 시작하는 것이 안전합니다.

### Q. Appium이 다른 도구보다 항상 나은 선택인가요?

A. 아닙니다. 안드로이드만 대상이고 개발자가 테스트를 함께 유지한다면 Espresso가 더 빠르고 동기화가 안정적일 수 있고, iOS만 대상이라면 XCUITest가 공식 도구로서 이점이 있습니다. React Native나 Flutter처럼 프레임워크가 자체 UI 테스트 도구를 제공하면 그쪽이 더 자연스러운 경우도 있습니다. Appium은 "두 플랫폼을 같은 방식으로, 앱을 수정하지 않고, 선택한 언어로 테스트한다"는 요구에 가장 잘 맞는 선택입니다.

### Q. 이 글의 코드를 그대로 복사해 실행하면 되나요?

A. 구조와 API 사용법을 설명하기 위한 예시입니다. 앱 식별자, 파일 경로, 화면 좌표, 문구는 가상의 값이고, 드라이버·클라이언트 라이브러리의 버전에 따라 세부 API(특히 `mobile:` 명령의 인자와 `Options` 클래스 속성)가 달라질 수 있습니다. 글에 나온 실행 결과는 형태를 보여 주는 자리 표시이며 필자가 특정 앱에서 측정한 값이 아닙니다. 실제 적용 전에는 사용하는 버전의 공식 문서로 인자를 확인하고, 작은 화면 하나부터 직접 실행해 동작을 확인하세요.

<h3 class="references-heading">참고 자료</h3>

- [Appium 공식 문서](https://appium.io/docs/en/latest/)
- [Appium 공식 문서: Appium 소개와 설계 철학](https://appium.io/docs/en/latest/intro/appium/)
- [Appium 공식 문서: Appium 1.x에서 2.x로 마이그레이션](https://appium.io/docs/en/latest/guides/migrating-1-to-2/)
- [W3C: WebDriver 표준 (Level 2)](https://www.w3.org/TR/webdriver2/)
- [Appium UiAutomator2 Driver 문서](https://appium.github.io/appium-uiautomator2-driver/latest/)
- [Appium XCUITest Driver 문서](https://appium.github.io/appium-xcuitest-driver/latest/)
- [Appium Python Client (PyPI)](https://pypi.org/project/Appium-Python-Client/)
- [Appium Inspector 문서](https://appium.github.io/appium-inspector/latest/)
- [Android Developers: UI Automator](https://developer.android.com/training/testing/other-components/ui-automator)
