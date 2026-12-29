---
layout: post
title: "검증 점수는 높은데 배포하면 무너지는 이유: 데이터 누수(Data Leakage) 입문과 분할·파이프라인·시점 정합으로 막는 법"
categories: [AI]
tags: [ai, machine-learning, data-leakage, cross-validation, scikit-learn, pipeline, groupkfold, timeseriessplit, target-encoding, point-in-time-join, postgresql]
description: "교차 검증 AUC는 0.78인데 운영에서는 0.60으로 떨어지는 데이터 누수를 직접 실행한 결과로 설명합니다. 분할 전에 호출한 fit, 같은 고객이 섞이는 KFold, 미래를 읽는 SQL 조인, 타깃 인코딩과 오버샘플링의 함정을 재현하고 Pipeline·GroupKFold·TimeSeriesSplit·시점 정합 조인으로 막는 방법과 진단 순서를 정리합니다."
---

## 먼저 답하기

이 글은 "교차 검증 점수는 아주 좋았는데 배포하니 왜 엉망이지?"라는 질문에서 출발합니다. 모델이 갑자기 나빠진 것이 아니라 **처음부터 검증 점수가 부풀려져 있었을 가능성**을 먼저 의심해야 합니다. 예측하는 순간에는 알 수 없는 정보가 학습이나 평가에 섞이는 현상을 **데이터 누수(data leakage)** 라고 합니다.

본문의 코드와 출력은 Ubuntu 24.04 샌드박스에서 Python 3.13.18, scikit-learn 1.10.0, NumPy 2.6.0, pandas 3.1.2로 직접 실행한 결과입니다. SQL은 PostgreSQL 16.16에서 실행했습니다. 데이터는 모두 누수가 잘 드러나도록 만든 합성 데이터입니다. 실제 업무에서 점수가 이만큼 벌어진다는 뜻이 아니라, 어떤 실수가 점수를 어느 방향으로 움직이는지를 보는 용도입니다.

### Q. 검증 점수가 부풀려졌는지 가장 빨리 확인하는 방법은 무엇인가요?

특성마다 "이 값은 예측하는 순간에 이미 존재했는가?"를 묻습니다. 그다음 분할을 봅니다. 같은 고객이나 같은 문서가 학습과 시험 양쪽에 있는지, 학습 데이터에 시험 기간보다 나중의 행이 있는지 셉니다. 코드에서는 분할보다 먼저 호출된 `fit`이나 `fit_transform`을 찾습니다.

### Q. 분할 전에 표준화하면 안 된다는데, 그렇게 큰 문제인가요?

원칙적으로는 잘못이지만 피해의 크기는 전처리마다 크게 다릅니다. 이 글의 실험에서 표준화를 전체 데이터로 했을 때는 AUC가 0.492로 올바른 방식과 같았습니다. 반면 정답을 보고 특성을 고르는 작업을 전체 데이터로 하자, 순수한 난수에서 AUC 0.856이 나왔습니다. **정답을 사용하는 전처리**가 가장 위험합니다.

### Q. 교차 검증을 쓰면 누수가 막히나요?

아닙니다. 교차 검증은 분할을 여러 번 하는 방법일 뿐입니다. 같은 고객의 행을 여러 조각에 나누어 넣으면 모든 조각에서 똑같이 누수가 생깁니다. 아래 실험에서는 무작위 교차 검증 AUC가 1.000이었지만, 처음 보는 고객 5,000명에게는 0.608이었습니다.

### Q. 무엇부터 고치면 되나요?

예측 시각을 데이터의 열로 명시하고, SQL에서 그 시각보다 앞선 기록만 읽게 합니다. 그다음 운영 상황과 닮은 분할을 고르고, 모든 전처리를 `Pipeline` 안에 넣습니다. 이 순서가 중요합니다. `Pipeline`은 이미 미래 정보가 들어간 열까지 고쳐 주지 못합니다.

## 먼저 알아둘 기반 기술

누수는 "언제 무엇을 알 수 있었는가"의 문제입니다. 예측 시점이라는 가장 밑바닥 개념에서 시작해, 학습이 숫자를 기억하는 방식, 데이터를 나누는 이유, 나눌 때의 가정, 점수 읽는 법, 데이터베이스의 시각 순서로 쌓아 올립니다.

### 특성·정답·예측 시점: 시험을 보는 순간을 정하기

**특성(feature)** 은 모델에 넣는 입력값이고, **정답(label 또는 target)** 은 맞히려는 값입니다. 고객 이탈 예측이라면 최근 로그인 일수와 문의 건수가 특성, 30일 안에 해지했는지가 정답입니다. 여기에 하나를 더 정해야 합니다. 바로 **예측 시점**, 즉 모델이 답을 내야 하는 시각입니다. 6월 1일 0시에 예측한다면 특성은 그 전까지의 기록에서, 정답은 그 뒤 30일의 기록에서 나와야 합니다.

시험장에 들어가는 순간을 떠올리면 쉽습니다. 입장 전에 공부한 내용은 써도 되지만, 시험이 끝난 뒤 공개된 정답지를 들고 들어가면 안 됩니다. 문제는 과거 데이터를 모아 학습할 때는 공부한 내용과 정답지가 같은 표에 나란히 들어 있다는 점입니다. 이 구분은 아래 「데이터 누수란: 예측 시점에 없던 정보를 쓴 것」 절의 정의가 되고, 「특성 누수: SQL이 미래를 읽는다」 절에서 조회 조건으로 바뀝니다.

### fit과 transform: 전처리도 데이터를 기억한다

scikit-learn에서 **`fit`** 은 데이터를 보고 값을 배우는 동작이고, **`transform`** 은 배운 값으로 데이터를 바꾸는 동작입니다. 표준화를 예로 들면 `fit`은 평균과 표준편차를 계산해 기억하고, `transform`은 각 값에서 그 평균을 빼고 표준편차로 나눕니다. 두 동작을 한 번에 하는 것이 `fit_transform`입니다.

학습은 모델만 하는 일이라고 생각하기 쉽지만 전처리도 무언가를 배웁니다. 학습 데이터 `[1, 2, 3]`의 평균은 2인데 시험 데이터 `[100]`까지 넣고 `fit`하면 평균이 26.5가 됩니다. 시험 데이터가 학습 과정에 흔적을 남긴 것입니다. 이 개념을 모르면 모델에는 시험 데이터를 넣지 않았는데 왜 누수인지 이해하기 어렵습니다. 아래 「전처리 누수: 분할보다 먼저 호출한 fit」 절에서 이 흔적이 점수를 얼마나 바꾸는지 비교합니다.

### 학습·시험 분리와 교차 검증: 모의고사로 실력을 재는 법

모델은 학습 데이터의 우연한 특징까지 외울 수 있습니다. 이를 **과적합(overfitting)** 이라고 합니다. 그래서 일부를 **시험 데이터(test set)** 로 떼어 놓고, 처음 보는 문제에서의 점수를 잽니다. **교차 검증(cross-validation)** 은 데이터를 여러 조각으로 나누고, 한 조각을 시험용으로 두고 나머지로 학습하는 일을 조각 수만큼 반복해 평균을 냅니다. 조각이 다섯 개면 5겹(5-fold)이라고 부릅니다.

본문 실험에는 세 종류의 모델이 나옵니다. **로지스틱 회귀(logistic regression)** 는 특성마다 가중치를 곱해 더하는 단순한 모델입니다. **랜덤 포레스트(random forest)** 는 질문을 이어 가는 결정 트리를 여러 개 만들어 평균을 내고, **그래디언트 부스팅(gradient boosting)** 은 앞 트리의 오차를 다음 트리가 줄여 나갑니다. 뒤의 두 모델은 복잡한 규칙을 배울 수 있는 만큼, 새어 든 정보도 잘 찾아냅니다.

모의고사가 실력을 재려면 문제를 미리 보지 않아야 합니다. 같은 모의고사를 200번 보고 가장 높은 점수만 보고하는 것도 정당한 측정이 아닙니다. 이 개념은 아래 「분할 누수: 같은 고객과 미래가 섞인다」 절에서 조각을 나누는 기준으로, 「시험 데이터를 여러 번 들여다보는 누수」 절에서 반복 선택의 문제로 이어집니다.

### 독립 동일 분포: 무작위로 섞어도 된다는 가정

무작위 분할은 각 행이 **독립 동일 분포(independent and identically distributed, i.i.d.)** 를 따른다고 가정합니다. 모든 행이 같은 규칙에서 나왔고, 한 행을 안다고 다른 행에 대한 힌트가 생기지 않는다는 뜻입니다. 주사위를 천 번 던진 기록이라면 어떻게 섞어도 괜찮습니다.

업무 데이터는 대개 그렇지 않습니다. 한 고객의 1월 행과 2월 행은 나이, 지역, 사용 습관이 거의 같습니다. 오늘 매출은 어제 매출과 비슷합니다. scikit-learn 문서도 이 가정이 실제로는 잘 성립하지 않으며, 시간에 의존하거나 그룹 구조가 있으면 그에 맞는 분할이 더 안전하다고 설명합니다. 이 개념은 아래 「분할 누수: 같은 고객과 미래가 섞인다」 절에서 `GroupKFold`와 `TimeSeriesSplit`이 필요한 이유가 되고, 「LLM 평가와 미세 조정에서 생기는 누수」 절에서 비슷한 문서를 한 묶음으로 다루는 근거가 됩니다.

### AUC와 MAE: 우연 수준을 알아야 수상함이 보인다

**AUC(Area Under the ROC Curve, ROC 곡선 아래 면적)** 는 무작위로 고른 양성과 음성 한 쌍에서 양성에 더 높은 점수를 줄 확률입니다. 동전을 던져 답하면 0.5, 완벽하면 1.0입니다. **MAE(Mean Absolute Error, 평균 절대 오차)** 는 예측이 실제 값에서 평균 얼마나 벗어났는지이며 작을수록 좋습니다. 이 글에는 드문 양성을 얼마나 잘 골라내는지 보는 **평균 정밀도(average precision, AP)** 도 나오는데, 무작위로 답할 때의 값은 대략 양성 비율입니다.

점수는 비교 대상이 있어야 읽을 수 있습니다. 난수 데이터라면 AUC가 0.5 근처여야 하므로 0.856은 그 자체로 누수의 증거입니다. 매출 예측이라면 "평균만 답하기" 같은 단순한 기준과 견줍니다. 이 감각은 아래 「누수를 찾는 순서」 절에서 특성 하나만으로 계산한 AUC를 해석할 때 직접 쓰입니다.

### 사건 시각과 적재 시각: 일어난 때와 알게 된 때는 다르다

데이터베이스의 한 행에는 시각이 둘 이상 있을 수 있습니다. **사건 시각(event time)** 은 일이 실제로 일어난 때이고, **적재 시각(ingestion time)** 은 그 기록이 우리 데이터베이스에 들어온 때입니다. 5월 31일 밤 문의가 6월 2일 배치로 적재되었다면, 6월 1일의 모델은 그 문의를 볼 수 없었습니다.

여기에 **조인(JOIN)**, 즉 두 표를 키로 연결하는 연산이 더해집니다. `customer_id`만으로 문의 표를 연결하면 그 고객의 과거와 미래 문의가 모두 붙습니다. 예측 시각 이전에 알 수 있던 행만 붙이는 방식을 **시점 정합 조인(point-in-time join)** 이라고 합니다. 이 개념은 아래 「특성 누수: SQL이 미래를 읽는다」 절의 실습 전체에서 쓰입니다.

### 기반 개념과 본문 연결 지도

| 기반 개념 | 쓰이는 본문 절 | 그 절에서의 역할 |
|---|---|---|
| 특성·정답·예측 시점 | 데이터 누수란: 예측 시점에 없던 정보를 쓴 것 | 누수와 정당한 정보를 가르는 기준 |
| fit과 transform | 전처리 누수: 분할보다 먼저 호출한 fit | 시험 데이터의 흔적이 남는 경로 |
| 학습·시험 분리와 교차 검증 | 시험 데이터를 여러 번 들여다보는 누수 | 반복 선택이 점수를 올리는 이유 |
| 독립 동일 분포 | 분할 누수: 같은 고객과 미래가 섞인다 | 무작위 분할이 깨지는 조건 |
| 독립 동일 분포 | LLM 평가와 미세 조정에서 생기는 누수 | 비슷한 문서를 한 묶음으로 나누는 이유 |
| AUC와 MAE | 누수를 찾는 순서 | 수상하게 높은 점수를 알아보는 기준 |
| 사건 시각과 적재 시각 | 특성 누수: SQL이 미래를 읽는다 | 조인 조건에 넣을 시각 선택 |
| 특성·정답·예측 시점 | 한계와 적용 기준 Q&A | 모호한 특성을 판정하는 질문 |

## 데이터 누수란: 예측 시점에 없던 정보를 쓴 것

scikit-learn 문서는 데이터 누수를 "예측 시점에 사용할 수 없는 정보가 모델을 만들 때 쓰이는 것"으로 정의합니다. 결과는 두 단계로 나타납니다. 먼저 교차 검증 점수가 지나치게 좋아지고, 나중에 새 데이터에서 성능이 떨어집니다. 앞서 기반 기술에서 본 시험장 비유로 말하면, 정답지를 들고 본 모의고사 점수를 실력으로 착각한 상태입니다.

보안 분야의 개인정보 유출(data breach)과는 다른 말입니다. 외부로 데이터가 새는 것이 아니라 **정답에 관한 정보가 모델 안으로 새어 드는 것**입니다.

이 문제는 초보자만 겪지 않습니다. 프린스턴대학교의 카푸어(Kapoor)와 나라야난(Narayanan)은 머신러닝을 사용한 연구 논문들의 누수 사례를 모았습니다. 2024년 5월에 갱신된 공개 표에는 30개 분야에서 오류를 지적한 논문 41편, 영향을 받은 논문 648편이 올라 있습니다. 두 저자가 내전 발생 예측 연구를 다시 분석했을 때는 한 논문에서 에이다부스트(AdaBoost)와 로지스틱 회귀의 AUC 차이가 0.14에서 0.01로 줄었습니다. 복잡한 모델이 뛰어나 보였던 이유가 누수였던 셈입니다.

두 저자는 누수를 여덟 가지로 나눕니다. 이 글은 이를 실무에서 고치는 위치에 따라 다시 묶어 설명합니다.

| 고치는 위치 | 논문의 분류 | 흔한 모습 | 주된 해결책 |
|---|---|---|---|
| 전처리 코드 | 시험 데이터 없음, 전체 데이터로 전처리, 전체 데이터로 특성 선택 | 분할 전 `fit_transform`, 분할 전 오버샘플링 | 먼저 분할하고 `Pipeline` 사용 |
| 분할 방식 | 중복 행, 시간 누수, 학습·시험의 비독립 | 같은 고객이 양쪽에 존재, 미래로 과거를 예측 | 중복 제거, 그룹 분할, 시간 분할 |
| 특성 추출 | 정당하지 않은 특성 | 해지 후에 생긴 환불 건수 | 시점 정합 조인, 특성 제외 |
| 시험 표본 선정 | 표본 편향 | 애매한 사례를 뺀 시험 데이터 | 운영 모집단에서 다시 추출 |

네 줄 가운데 마지막 줄은 의외일 수 있습니다. 판정하기 어려운 사례를 미리 빼고 평가하면 운영에서 만날 분포와 달라집니다. 미래 정보를 쓰지는 않았지만 점수가 부풀려진다는 결과는 같습니다.

## 전처리 누수: 분할보다 먼저 호출한 fit

앞서 기반 기술에서 본 것처럼 `fit`은 데이터를 기억합니다. 어떤 기억이 위험한지 보기 위해 정답과 아무 관계가 없는 난수 2,000개를 특성으로 만들었습니다. 제대로 평가하면 AUC는 0.5 근처여야 합니다. 같은 실험을 난수 시드 20개로 반복해 평균과 표준편차를 냈습니다.

```python
import numpy as np
from sklearn.feature_selection import SelectKBest
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold, cross_val_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

def auc(model, X, y, seed):
    cv = StratifiedKFold(5, shuffle=True, random_state=seed)
    return cross_val_score(model, X, y, cv=cv, scoring="roc_auc").mean()

rows = []
for seed in range(20):
    rng = np.random.default_rng(seed)
    X = rng.normal(size=(200, 2000))      # 정답과 아무 관계가 없는 난수
    y = rng.integers(0, 2, 200)
    clf = LogisticRegression(max_iter=1000)

    X_sel = SelectKBest(k=20).fit_transform(X, y)      # 잘못: 전체 데이터로 선택
    X_std = StandardScaler().fit_transform(X[:, :20])  # 잘못: 전체 데이터로 표준화
    rows.append([
        auc(clf, X_sel, y, seed),
        auc(make_pipeline(SelectKBest(k=20), clf), X, y, seed),
        auc(clf, X_std, y, seed),
        auc(make_pipeline(StandardScaler(), clf), X[:, :20], y, seed),
    ])
m, s = np.mean(rows, axis=0), np.std(rows, axis=0)
for name, a, b in zip(["특성 선택을 전체로", "특성 선택을 파이프라인으로",
                       "표준화를 전체로", "표준화를 파이프라인으로"], m, s):
    print(f"AUC {a:.3f} ± {b:.3f}  {name}")
```

```text
AUC 0.856 ± 0.026  특성 선택을 전체로
AUC 0.513 ± 0.070  특성 선택을 파이프라인으로
AUC 0.492 ± 0.071  표준화를 전체로
AUC 0.492 ± 0.071  표준화를 파이프라인으로
```

특성 선택을 전체 데이터로 하면 난수에서도 0.856이 나옵니다. 특성이 2,000개나 되면 우연히 정답과 비슷하게 움직이는 열이 생깁니다. `SelectKBest`는 정답과 통계적으로 가장 관련 있어 보이는 열을 `k`개 고르는 도구입니다. 여기서는 시험 조각의 정답까지 보고 골랐으므로, 시험 조각에서도 당연히 잘 맞습니다. `Pipeline`으로 묶으면 교차 검증의 각 회차가 학습 조각만으로 특성을 다시 고르고, AUC는 0.513으로 돌아옵니다.

표준화의 결과도 중요합니다. 전체로 하든 파이프라인으로 하든 소수 셋째 자리까지 같았습니다. 표준화는 정답을 보지 않고, 표본 200개의 평균은 일부를 빼도 별로 변하지 않기 때문입니다. 그렇다고 분할 전에 해도 된다는 뜻은 아닙니다. 표본이 적거나 극단값이 있으면 영향이 커질 수 있고, 운영 코드에서 어떤 평균을 써야 하는지도 모호해집니다. 다만 점수가 크게 무너진 원인을 찾을 때 표준화부터 의심하는 것은 순서가 좋지 않습니다. **정답을 쓰는 단계, 즉 특성 선택, 타깃 인코딩, 정답을 보고 구간을 나누는 작업**을 먼저 봅니다.

### 타깃 인코딩: 자기 정답을 특성으로 되돌려 받는다

**타깃 인코딩(target encoding)** 은 매장 번호처럼 종류가 많은 범주를 "그 범주의 평균 정답"으로 바꾸는 방법입니다. 매장에 거래가 한 건뿐이라면 평균 정답이 곧 그 거래의 정답입니다. 분할을 올바르게 했더라도 **학습 데이터 안에서** 자기 정답이 특성으로 들어옵니다.

아래에서는 정답과 무관한 매장 번호 2,500개를 만들었습니다. 학습 행을 `fit` 후 `transform`한 경우, `fit_transform`한 경우, 매장 번호를 아예 뺀 경우를 비교합니다.

```python
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import StratifiedKFold, train_test_split
from sklearn.preprocessing import TargetEncoder

res = []
for seed in range(10):
    rng = np.random.default_rng(seed)
    n = 8000
    signal = rng.normal(size=n)
    y = (rng.random(n) < 1 / (1 + np.exp(-signal))).astype(int)
    store = rng.integers(0, 2500, n)                 # 정답과 무관한 매장 번호, 매장당 3건 정도
    X = np.c_[signal, store]
    Xtr, Xte, ytr, yte = train_test_split(X, y, random_state=seed)
    row = []
    for how in ("fit().transform()", "fit_transform()", "매장 번호 제외"):
        enc = TargetEncoder(cv=StratifiedKFold(5, shuffle=True, random_state=seed))
        if how == "fit().transform()":
            tr = enc.fit(Xtr[:, [1]], ytr).transform(Xtr[:, [1]])
        else:
            tr = enc.fit_transform(Xtr[:, [1]], ytr)
        te = enc.transform(Xte[:, [1]])
        A, B = np.c_[Xtr[:, 0], tr], np.c_[Xte[:, 0], te]
        if how == "매장 번호 제외":
            A, B = A[:, :1], B[:, :1]
        m = HistGradientBoostingClassifier(random_state=0).fit(A, ytr)
        row += [roc_auc_score(ytr, m.predict_proba(A)[:, 1]), roc_auc_score(yte, m.predict_proba(B)[:, 1])]
    res.append(row)
m = np.mean(res, axis=0)
for i, how in enumerate(("fit().transform()", "fit_transform()", "매장 번호 제외")):
    print(f"학습 AUC {m[2*i]:.3f} | 시험 AUC {m[2*i+1]:.3f} | {how}")
```

```text
학습 AUC 0.926 | 시험 AUC 0.562 | fit().transform()
학습 AUC 0.797 | 시험 AUC 0.718 | fit_transform()
학습 AUC 0.765 | 시험 AUC 0.722 | 매장 번호 제외
```

`fit().transform()`은 학습 AUC가 0.926으로 높지만 시험 AUC는 0.562입니다. 매장 번호를 빼기만 해도 0.722이므로, 잘못 인코딩한 특성 하나가 멀쩡한 신호까지 망쳤습니다. 모델이 학습 데이터에서 잘 맞는 가짜 특성에 기댔기 때문입니다.

`TargetEncoder`의 `fit_transform`은 다릅니다. 학습 데이터를 기본 5조각으로 나누고, 각 조각을 나머지 조각에서 배운 평균으로 바꿉니다. 이를 **교차 적합(cross fitting)** 이라고 합니다. 그래서 scikit-learn에서는 드물게 `fit(X, y).transform(X)`와 `fit_transform(X, y)`의 결과가 다릅니다. 학습 데이터에는 `fit_transform`, 시험 데이터에는 `transform`을 써야 하며 `Pipeline`에 넣으면 알아서 이렇게 호출합니다. `groupby("store").y.mean()`으로 직접 만든 특성은 이 보호를 받지 못합니다.

이 사례는 증상도 다릅니다. 앞의 특성 선택 누수는 검증 점수를 올렸지만, 이 경우는 올바르게 나눈 시험 점수가 떨어집니다. 학습 점수와 시험 점수의 격차가 단서입니다. 참고로 `TargetEncoder`의 `shuffle`과 `random_state` 인자는 1.9에서 폐기 예정이 되었고 1.11에서 제거됩니다. 위 코드처럼 `cv`에 분할기를 넘기면 됩니다. 이 방식은 1.9부터 지원합니다.

### 오버샘플링: 복사본이 시험지에 들어간다

양성이 드물 때 양성 행을 복사해 수를 맞추는 **오버샘플링(oversampling)** 도 순서가 중요합니다. 복사한 뒤에 나누면 같은 행의 복사본이 학습과 시험에 나뉘어 들어갑니다. 뒤쪽 30,000건을 배포 후 데이터로 남겨 두고 순서만 바꿔 비교했습니다.

```python
import numpy as np
from sklearn.datasets import make_classification
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import average_precision_score, recall_score
from sklearn.model_selection import train_test_split

X, y = make_classification(40000, 20, n_informative=5, weights=[0.97], flip_y=0.02,
                           class_sep=0.8, random_state=1)
X, X_live, y, y_live = X[:10000], X[10000:], y[:10000], y[10000:]   # 뒤 30,000건은 '배포 후'

def oversample(X, y, rng):                   # 양성 행을 복사해 음성과 같은 수로 맞춘다
    pos = np.flatnonzero(y == 1); need = (y == 0).sum() - len(pos)
    idx = np.r_[np.arange(len(y)), rng.choice(pos, need)]
    return X[idx], y[idx]

def report(name, m, X, y):
    p = m.predict_proba(X)[:, 1]
    print(f"{name:<22} 재현율 {recall_score(y, p >= .5):.3f}  AP {average_precision_score(y, p):.3f}  양성 {y.mean():.1%}")

for order in ("복제 후 분할", "분할 후 복제"):
    rng = np.random.default_rng(0)
    if order == "복제 후 분할":
        Xo, yo = oversample(X, y, rng)
        Xtr, Xte, ytr, yte = train_test_split(Xo, yo, stratify=yo, random_state=0)
    else:
        Xtr, Xte, ytr, yte = train_test_split(X, y, stratify=y, random_state=0)
        Xtr, ytr = oversample(Xtr, ytr, rng)
    m = RandomForestClassifier(300, random_state=0, n_jobs=-1).fit(Xtr, ytr)
    report(f"[{order}] 시험", m, Xte, yte)
    report(f"[{order}] 배포 후", m, X_live, y_live)
```

```text
[복제 후 분할] 시험           재현율 1.000  AP 1.000  양성 50.0%
[복제 후 분할] 배포 후         재현율 0.211  AP 0.483  양성 4.0%
[분할 후 복제] 시험           재현율 0.109  AP 0.503  양성 3.7%
[분할 후 복제] 배포 후         재현율 0.126  AP 0.460  양성 4.0%
```

복제 후 분할한 시험에서는 재현율과 AP가 모두 1.000입니다. 배포 후에는 재현율 0.211, AP 0.483입니다. 분할 후 복제하면 시험 AP 0.503과 배포 후 AP 0.460이 비슷합니다.

여기서 흔한 오해 하나를 짚어야 합니다. **누수가 있는 모델이 반드시 더 나쁜 모델은 아닙니다.** 배포 후 AP는 오히려 0.483으로 조금 높습니다. 양성 원본이 거의 모두 학습에 들어간 영향으로 보이지만, 원인을 따로 분리해 확인하지는 않았습니다. 이 경우 망가진 것은 모델이 아니라 **측정**입니다. 만점짜리 보고서를 믿고 사람의 검토를 없애거나 목표를 정했다면 그 결정이 틀리게 됩니다.

합성 표본을 만드는 SMOTE(Synthetic Minority Over-sampling Technique) 같은 방법도 원리는 같습니다. scikit-learn의 `Pipeline`은 행 수를 바꾸는 단계를 지원하지 않으므로, 이런 작업은 imbalanced-learn 라이브러리의 `Pipeline`을 씁니다. 해당 문서는 전체를 재표집하면 누수뿐 아니라 시험 데이터의 양성 비율이 실제와 달라지는 문제도 생긴다고 설명합니다. 위 출력에서도 잘못된 시험 데이터의 양성은 50.0%였습니다.

## 분할 누수: 같은 고객과 미래가 섞인다

전처리를 모두 `Pipeline`에 넣어도 분할이 잘못되면 소용없습니다. 앞서 기반 기술에서 본 독립 동일 분포 가정이 깨지는 대표적인 두 경우를 봅니다.

<figure class="article-figure"><img src="{{ '/assets/images/ml-data-leakage-split-strategies.svg' | relative_url }}" alt="무작위 분할은 같은 고객의 행과 미래의 행이 학습과 시험에 섞이고, 그룹 분할은 고객 단위로, 시간 분할은 기준 시각의 앞뒤로 학습과 시험을 나누는 비교 그림"><figcaption>같은 데이터를 나누는 세 가지 방법. 무작위 분할에서는 고객과 시간이 모두 섞인다. 이미지 출처: 직접 제작</figcaption></figure>

### 같은 고객이 양쪽에 있으면 얼굴을 외운다

고객 400명이 각각 10개월 치 행을 가진 데이터를 만들었습니다. 특성 여섯 개는 고객마다 거의 고정된 값이고, 그중 정답과 관련된 것은 하나뿐입니다.

```python
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import GroupKFold, StratifiedKFold, cross_val_score

def make(n_customers, rows_each, rng):
    base = rng.normal(size=(n_customers, 6))                 # 고객마다 거의 고정된 값
    p = 1 / (1 + np.exp(-0.7 * base[:, 0]))                  # 진짜 신호는 첫 특성뿐
    label = rng.random(n_customers) < p
    g = np.repeat(np.arange(n_customers), rows_each)
    X = base[g] + rng.normal(scale=0.05, size=(len(g), 6))   # 달마다 조금씩 흔들림
    return X, label[g].astype(int), g

rng = np.random.default_rng(7)
X, y, g = make(400, 10, rng)
X_new, y_new, _ = make(5000, 1, rng)                         # 처음 보는 고객 5,000명
rf = RandomForestClassifier(300, min_samples_leaf=3, random_state=0, n_jobs=-1)

kf = StratifiedKFold(5, shuffle=True, random_state=0)
print(f"무작위 KFold   AUC {cross_val_score(rf, X, y, cv=kf, scoring='roc_auc').mean():.3f}")
print(f"GroupKFold     AUC {cross_val_score(rf, X, y, groups=g, cv=GroupKFold(5), scoring='roc_auc').mean():.3f}")
print(f"새 고객 5,000명 AUC {roc_auc_score(y_new, rf.fit(X, y).predict_proba(X_new)[:, 1]):.3f}")
tr, te = next(kf.split(X, y))
print(f"무작위 분할에서 시험 고객 중 학습에도 있는 비율 {np.isin(np.unique(g[te]), g[tr]).mean():.1%}")
```

```text
무작위 KFold   AUC 1.000
GroupKFold     AUC 0.562
새 고객 5,000명 AUC 0.608
무작위 분할에서 시험 고객 중 학습에도 있는 비율 100.0%
```

무작위로 나누면 시험에 나온 고객 전원이 학습에도 있습니다. 모델은 이탈의 규칙이 아니라 "이 여섯 숫자 조합은 그 고객"이라는 사실을 외워 1.000을 받습니다. `customer_id`를 특성에서 뺐는데도 그렇습니다. 식별자를 지우는 것만으로는 부족하고, 거의 변하지 않는 특성들의 조합이 식별자 역할을 합니다.

`GroupKFold`는 한 그룹이 학습과 시험에 동시에 들어가지 않게 합니다. 결과인 0.562는 새 고객에서 잰 0.608에 훨씬 가깝습니다. 둘이 정확히 같지 않은 것은 고객이 400명뿐이라 추정이 흔들리고, 교차 검증의 각 회차가 320명만으로 학습하기 때문입니다. 클래스 비율까지 맞춰야 한다면 `StratifiedGroupKFold`를 씁니다. `train_test_split`은 그룹을 고려하지 못하므로 한 번만 나눌 때는 `GroupShuffleSplit`을 씁니다.

### 미래로 과거를 맞히면 문제가 쉬워진다

다음은 하루 한 행인 매출 데이터입니다. 수요 수준이 매일 조금씩 움직입니다. 앞 800일로 교차 검증하고, 뒤 200일을 실제 미래로 남겨 두었습니다.

```python
import numpy as np, pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error
from sklearn.model_selection import KFold, TimeSeriesSplit, cross_val_score

rng = np.random.default_rng(3)
n = 1000
level = 200 + np.cumsum(rng.normal(scale=4, size=n))     # 매일 조금씩 움직이는 수요 수준
promo = rng.random(n) < 0.15
dow = np.arange(n) % 7
sales = level + 30 * promo + 15 * (dow >= 5) + rng.normal(scale=5, size=n)
df = pd.DataFrame({"day": np.arange(n), "dow": dow, "promo": promo.astype(int), "sales": sales})
past, future = df[:800], df[800:]                        # 뒤 200일은 '배포 후'로 남겨 둠
cols = ["day", "dow", "promo"]
rf = RandomForestRegressor(300, random_state=0, n_jobs=-1)

def cv_mae(cv):
    return -cross_val_score(rf, past[cols], past.sales, cv=cv, scoring="neg_mean_absolute_error").mean()

print(f"무작위 KFold     MAE {cv_mae(KFold(5, shuffle=True, random_state=0)):.1f}")
print(f"TimeSeriesSplit  MAE {cv_mae(TimeSeriesSplit(5)):.1f}")
rf.fit(past[cols], past.sales)
print(f"실제 미래 200일   MAE {mean_absolute_error(future.sales, rf.predict(future[cols])):.1f}")
print(f"학습 평균만 답하기 MAE {mean_absolute_error(future.sales, np.full(200, past.sales.mean())):.1f}")
```

```text
무작위 KFold     MAE 6.7
TimeSeriesSplit  MAE 25.8
실제 미래 200일   MAE 19.6
학습 평균만 답하기 MAE 40.4
```

무작위 분할의 MAE 6.7은 실제 미래에서 19.6이 됩니다. 무작위로 나누면 100일째를 맞힐 때 99일째와 101일째의 매출이 학습 데이터에 있습니다. 예측이 아니라 **빈칸 채우기**를 한 것입니다. 운영에서는 101일째를 알 수 없습니다.

`TimeSeriesSplit`은 항상 앞쪽으로 학습하고 뒤쪽으로 시험합니다. 여기서는 25.8로 실제보다 조금 비관적이었습니다. 첫 회차는 약 6분의 1만으로 학습하는 등 앞 회차의 학습량이 적고, 구간마다 수요가 움직인 정도도 다르기 때문입니다. 시간 분할의 값도 미래 성능을 보장하지는 않지만, 6.7처럼 엉뚱한 기대를 만들지는 않습니다.

구글의 머신러닝 규칙 문서도 1월 5일까지의 데이터로 모델을 만들었다면 1월 6일 이후의 데이터로 시험하라고 권합니다. 새 데이터에서 성능이 조금 낮은 것은 자연스럽지만 급격히 나빠서는 안 된다는 설명도 함께 있습니다.

### 정답이 확정되는 데 걸리는 시간만큼 비운다

정답이 "앞으로 7일 합계"라면 시간순으로 나눠도 경계에서 새는 부분이 있습니다. 시험 시작 전날의 학습 행은 정답을 계산하는 데 시험 기간의 매출을 씁니다. `TimeSeriesSplit`의 `gap`으로 그만큼을 비웁니다.

```python
import numpy as np
from sklearn.model_selection import TimeSeriesSplit
H = 7   # 정답이 '앞으로 7일 합계'
for gap in (0, H - 1, H):
    tr, te = list(TimeSeriesSplit(n_splits=3, gap=gap).split(np.zeros((120, 1))))[0]
    # t일의 정답은 t+1 ~ t+H일을 쓴다. 예측 시점은 te[0]일의 끝
    known = tr + H <= te[0]
    print(f"gap={gap}: 학습 {tr[0]}~{tr[-1]}, 시험 {te[0]}부터, 아직 확정되지 않은 정답 {np.sum(~known)}건")
```

```text
gap=0: 학습 0~29, 시험 30부터, 아직 확정되지 않은 정답 6건
gap=6: 학습 0~23, 시험 30부터, 아직 확정되지 않은 정답 0건
gap=7: 학습 0~22, 시험 30부터, 아직 확정되지 않은 정답 0건
```

`gap`의 기본값은 0입니다. 이 예는 30일째가 끝난 뒤 예측한다고 정했으므로 6이면 충분합니다. 30일째가 시작할 때 예측한다면 그날의 매출도 모르므로 7이 필요합니다. 하루 차이가 헷갈리면 넉넉하게 비우는 편이 안전합니다.

주의할 점은 `gap`이 **날짜가 아니라 행 수**라는 것입니다. 하루에 고객 1,000명의 행이 있으면 `gap=7`은 7일이 아니라 7행입니다. 이런 표에서는 날짜 열로 직접 나누어야 합니다. 또한 `TimeSeriesSplit`은 행의 순서만 보므로 먼저 시간순으로 정렬해야 합니다.

### 어떤 분할을 쓸지는 운영에서 만날 대상이 정한다

| 운영에서 예측할 대상 | 알맞은 분할 | 무작위 분할을 쓰면 |
|---|---|---|
| 서로 무관한 개별 건 | `StratifiedKFold` 등 무작위 분할 | 문제없음. 단, 중복 행은 먼저 제거 |
| 처음 보는 고객·환자·장비 | `GroupKFold`, `StratifiedGroupKFold` | 개체를 외운 점수가 나옴 |
| 이미 아는 고객의 다음 달 | 날짜 기준 시간 분할 | 미래의 행으로 과거를 맞힘 |
| 처음 보는 고객의 미래 | 시간 분할 후 시험 고객을 학습에서 제외 | 두 가지 누수가 함께 생김 |
| 새 지역·새 매장으로 확장 | 지역이나 매장을 그룹으로 분할 | 확장 후 성능을 과대평가 |

셋째 줄이 중요합니다. 기존 고객의 다음 달을 예측하는 서비스라면 같은 고객이 학습에 있는 것은 누수가 아니라 운영과 같은 조건입니다. 이때 그룹 분할을 강제하면 실제보다 성능을 낮게 봅니다. 엄격한 분할이 항상 옳은 것이 아니라 **운영과 닮은 분할**이 옳습니다.

## 특성 누수: SQL이 미래를 읽는다

분할과 전처리가 완벽해도 특성 값 자체에 미래가 들어 있으면 막을 수 없습니다. 이 누수는 모델 코드가 아니라 특성을 뽑는 SQL에서 생기는 경우가 많습니다.

<figure class="article-figure"><img src="{{ '/assets/images/ml-data-leakage-prediction-timeline.svg' | relative_url }}" alt="예측 시점을 기준으로 왼쪽은 특성을 만드는 관측 구간, 오른쪽은 정답이 정해지는 구간인 시간축. 예측 전에 생기고 적재된 문의만 쓸 수 있고, 늦게 적재된 문의와 해지 뒤의 환불 문의는 쓸 수 없다"><figcaption>예측 시점보다 먼저 생겼고 먼저 적재된 기록만 특성으로 쓸 수 있다. 이미지 출처: 직접 제작</figcaption></figure>

### 실습 데이터: 해지할 때 문의가 몰린다

고객 8,000명과 문의 표를 만들었습니다. 해지하는 고객은 해지 무렵에 환불이나 위약금 문의를 남깁니다. 문의는 발생한 뒤 최대 3일 늦게 분석 데이터베이스에 적재됩니다.

```sql
DROP TABLE IF EXISTS tickets, customers;
CREATE TABLE customers (
  customer_id int PRIMARY KEY,
  predict_at  timestamptz NOT NULL,   -- 이 고객의 이탈을 예측하는 시각
  login_days  int NOT NULL,           -- 예측 전 30일 중 로그인한 날 수
  churned_at  timestamptz             -- 30일 안에 해지했으면 그 시각, 아니면 NULL
);
CREATE TABLE tickets (
  ticket_id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  customer_id int NOT NULL REFERENCES customers,
  event_at    timestamptz NOT NULL,   -- 문의가 실제로 생긴 시각
  recorded_at timestamptz NOT NULL    -- 분석 DB에 적재된 시각
);
SELECT setseed(0.42);
-- 고객 8,000명. 앞 4,000명은 6월 1일, 뒤 4,000명은 8월 1일에 예측한다
CREATE TEMP TABLE seed AS
SELECT i AS customer_id,
       CASE WHEN i <= 4000 THEN timestamptz '2026-06-01 00:00+09'
            ELSE timestamptz '2026-08-01 00:00+09' END AS predict_at,
       random() AS trouble, random() AS u, random() AS d, random() AS l
FROM generate_series(1, 8000) i;
INSERT INTO customers
SELECT customer_id, predict_at, (30 * l)::int,
       CASE WHEN u < 0.02 + 0.35 * trouble + 0.20 * (1 - l) THEN predict_at + d * interval '30 days' END
FROM seed;
-- 예측 전 60일: 불만이 큰 고객일수록 문의가 조금 많다
INSERT INTO tickets (customer_id, event_at, recorded_at)
SELECT customer_id, e, e + random() * interval '3 days'
FROM (SELECT s.customer_id, s.predict_at - random() * interval '60 days' AS e
      FROM seed s, generate_series(1, 6) k WHERE random() < 0.05 + 0.7 * s.trouble) t;
-- 예측 후 30일: 해지한 고객은 해지 무렵 환불·위약금 문의를 남긴다
INSERT INTO tickets (customer_id, event_at, recorded_at)
SELECT customer_id, e, e + random() * interval '3 days'
FROM (SELECT c.customer_id, c.churned_at + (random() - 0.3) * interval '2 days' AS e
      FROM customers c, generate_series(1, 3) k
      WHERE c.churned_at IS NOT NULL AND random() < 0.8) t
UNION ALL
SELECT customer_id, e, e + random() * interval '3 days'
FROM (SELECT customer_id, predict_at + random() * interval '30 days' AS e
      FROM customers, generate_series(1, 2) k WHERE random() < 0.25) t;
CREATE INDEX ON tickets (customer_id, event_at);
ANALYZE;
```

이제 문의 건수를 세 가지 방식으로 셉니다. 첫 번째는 흔히 쓰는 조인이고, 두 번째는 앞서 기반 기술에서 본 사건 시각, 세 번째는 적재 시각을 기준으로 합니다.

```sql
SELECT c.customer_id, c.login_days,
       (c.churned_at IS NOT NULL)::int AS y,
       count(t.*)                                                   AS n_all,       -- 잘못: 시점 조건 없음
       count(t.*) FILTER (WHERE t.event_at    < c.predict_at)       AS n_event,     -- 사건 시각 기준
       count(t.*) FILTER (WHERE t.recorded_at < c.predict_at)       AS n_recorded   -- 적재 시각 기준
FROM customers c
LEFT JOIN tickets t USING (customer_id)
GROUP BY c.customer_id
ORDER BY c.customer_id;
```

`WHERE t.event_at < c.predict_at`이 아니라 `FILTER`를 쓴 이유가 있습니다. `LEFT JOIN` 뒤의 `WHERE`에 문의 표 조건을 넣으면 예측 전 문의가 하나도 없는 고객이 결과에서 통째로 사라집니다. 조건을 한 가지만 쓴다면 `ON` 절에 넣어도 됩니다.

조회 결과는 다음 명령으로 `features.csv`에 저장했습니다. `features.sql`에 위 쿼리가 들어 있습니다.

```bash
psql -X -q --csv -d leak < features.sql > features.csv
```

특성을 모델에 넣기 전에 해지 여부별 평균과 미래 행의 수부터 확인합니다.

```sql
SELECT (c.churned_at IS NOT NULL) AS churned, count(DISTINCT c.customer_id) AS customers,
       round(count(t.*)::numeric / count(DISTINCT c.customer_id), 2) AS all_tickets,
       round(count(t.*) FILTER (WHERE t.event_at < c.predict_at)::numeric
             / count(DISTINCT c.customer_id), 2) AS before_predict,
       round(count(t.*) FILTER (WHERE t.recorded_at < c.predict_at)::numeric
             / count(DISTINCT c.customer_id), 2) AS recorded_before
FROM customers c LEFT JOIN tickets t USING (customer_id)
GROUP BY 1 ORDER BY 1;
SELECT count(*) FILTER (WHERE event_at >= predict_at) AS future_rows,
       count(*) FILTER (WHERE event_at < predict_at AND recorded_at >= predict_at) AS late_rows,
       count(*) AS total_rows,
       max(event_at - predict_at) AS worst_gap
FROM customers JOIN tickets USING (customer_id);
```

```text
 churned | customers | all_tickets | before_predict | recorded_before
---------+-----------+-------------+----------------+-----------------
 f       |      5613 |        2.67 |           2.19 |            2.14
 t       |      2387 |        5.77 |           2.85 |            2.77
(2 rows)

 future_rows | late_rows | total_rows |        worst_gap
-------------+-----------+------------+-------------------------
        9708 |       463 |      28785 | 31 days 04:53:46.591787
```

시점 조건이 없으면 해지 고객의 평균 문의는 5.77건, 유지 고객은 2.67건으로 두 배가 넘습니다. 예측 전에 생긴 문의만 세면 2.85건과 2.19건입니다. 차이의 대부분이 **예측 시점 이후에 생긴 문의**에서 왔습니다. 전체 28,785행 중 9,708행이 예측 시점 이후의 기록이었고, 463행은 예측 전에 생겼지만 아직 적재되지 않은 기록이었습니다.

### 교차 검증 0.78, 운영 0.60

6월 고객으로 학습하고 교차 검증한 뒤, 8월 1일 0시에 실제로 조회되는 값으로 8월 고객을 예측했습니다. 운영 시점에는 미래 문의가 존재하지 않으므로 어느 모델이든 그때까지 적재된 건수만 받습니다.

```python
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import cross_val_score

df = pd.read_csv("features.csv")
june, august = df[df.customer_id <= 4000], df[df.customer_id > 4000]
for col in ("n_all", "n_event", "n_recorded"):
    m = LogisticRegression()
    cv = cross_val_score(m, june[["login_days", col]], june.y, cv=5, scoring="roc_auc").mean()
    m.fit(june[["login_days", col]], june.y)
    # 8월 1일 0시에 실제로 조회되는 값은 그때까지 적재된 문의뿐이다
    live = august[["login_days", "n_recorded"]].rename(columns={"n_recorded": col})
    print(f"{col:<11} 6월 교차 검증 AUC {cv:.3f} | 8월 운영 AUC {roc_auc_score(august.y, m.predict_proba(live)[:, 1]):.3f}"
          f" | 8월 평균 예측 {m.predict_proba(live)[:, 1].mean():.3f} (실제 {august.y.mean():.3f})")
```

```text
n_all       6월 교차 검증 AUC 0.784 | 8월 운영 AUC 0.595 | 8월 평균 예측 0.231 (실제 0.289)
n_event     6월 교차 검증 AUC 0.610 | 8월 운영 AUC 0.607 | 8월 평균 예측 0.305 (실제 0.289)
n_recorded  6월 교차 검증 AUC 0.609 | 8월 운영 AUC 0.607 | 8월 평균 예측 0.306 (실제 0.289)
```

시점 조건이 없는 특성은 검증에서 0.784였지만 운영에서는 0.595입니다. 올바른 특성은 검증 0.609, 운영 0.607입니다. **낮은 점수가 정직한 점수였습니다.** 누수를 고친 뒤 점수가 떨어졌다고 실패한 것이 아닙니다. 두 모델의 운영 AUC는 비슷하지만, 0.784를 기대한 팀과 0.609를 기대한 팀은 배포 여부와 활용 방법을 전혀 다르게 정했을 것입니다.

확률도 어긋납니다. 누수 모델은 8월의 이탈 확률을 평균 0.231로 예측했지만 실제는 0.289였습니다. 학습 때는 문의가 많은 고객이 흔했는데 운영에서는 건수가 전반적으로 적게 들어오니 위험을 낮게 본 것입니다.

사건 시각과 적재 시각의 차이는 이 데이터에서 거의 없었습니다. 지연이 최대 3일이고 해당 행도 적었기 때문입니다. 월말에 한꺼번에 정산되는 매출이나 며칠 뒤 확정되는 신용 정보라면 이야기가 달라집니다. 판단하기 어려우면 적재 시각을 기준으로 삼는 편이 안전합니다.

### 날짜로 자를 때는 시간대를 확인한다

위 SQL은 시각끼리 비교했습니다. 습관처럼 `::date`를 붙이면 새로운 문제가 생깁니다. `timestamptz`를 날짜로 바꾼 결과는 세션의 시간대 설정에 따라 달라집니다.

```sql
SHOW timezone;
SELECT predict_at::date AS session_date,
       (predict_at AT TIME ZONE 'Asia/Seoul')::date AS seoul_date
FROM customers WHERE customer_id = 1;
```

```text
 TimeZone
----------
 Etc/UTC
(1 row)

 session_date | seoul_date
--------------+------------
 2026-05-31   | 2026-06-01
```

세션 시간대가 UTC(Coordinated Universal Time, 협정 세계시)인 서버에서 한국 시각 6월 1일 0시는 5월 31일이 됩니다. 학습 배치와 운영 서버의 시간대가 다르면 최대 하루치의 미래가 들어가거나 과거가 빠집니다. 비교는 `timestamptz`끼리 하고, 날짜가 필요하면 시간대를 명시합니다.

### 덮어쓰는 표에는 과거가 없다

문의처럼 쌓이는 기록은 시각 조건으로 되돌릴 수 있습니다. 하지만 `customers.grade`처럼 최신 값으로 덮어쓰는 열은 6월 1일의 값을 알 방법이 없습니다. 해지 고객의 등급이 "해지"로 바뀌어 있다면 그대로 정답이 됩니다. 이런 열은 변경 이력 표가 있을 때만 쓰고, 없다면 지금부터 이력을 쌓기 시작합니다.

구글의 규칙 문서는 학습과 운영 사이에 표의 값이 바뀔 수 있다고 경고하며, **운영에서 실제로 쓴 특성 값을 로그로 남겨 학습에 사용하라**고 권합니다. 과거를 재구성하지 않으므로 가장 확실합니다. 대신 로그가 쌓일 때까지 기다려야 하고, 새로 만든 특성은 과거 값이 없습니다.

파이스트(Feast) 같은 특성 저장소(feature store)는 시점 정합 조인을 기능으로 제공합니다. 다만 도구를 써도 확인할 것이 있습니다. Feast 문서에 따르면 기본 조인은 사건 시각만 제한합니다. 나중에 정정되어 들어온 값까지 막으려면 적재 시각 필터인 `filter_by_created_timestamp=True`를 켜야 하고, 일부 오프라인 저장소는 아직 이 설정을 지원하지 않습니다.

### pandas에서 자주 새는 두 곳

이동 평균과 시각 기준 조인은 기본값 때문에 실수하기 쉽습니다. 다섯째 날에만 매출이 1,000으로 튀는 작은 데이터로 확인했습니다.

```python
import pandas as pd
s = pd.DataFrame({"sales": [10, 20, 30, 40, 1000]}, index=pd.date_range("2026-12-01", periods=5, name="day"))
s["wrong_mean3"] = s.sales.rolling(3).mean()                       # 오늘 매출이 들어간다
s["center_mean3"] = s.sales.rolling(3, center=True).mean()         # 내일 매출까지 들어간다
s["right_mean3"] = s.sales.shift(1).rolling(3).mean()              # 어제까지만 쓴다
print(s)
pred = pd.DataFrame({"t": pd.to_datetime(["2026-12-03 09:00"])})
grade = pd.DataFrame({"t": pd.to_datetime(["2026-12-01 00:00", "2026-12-03 09:00", "2026-12-03 18:00"]), "grade": ["silver", "gold", "vip"]})
for kw in ({}, {"allow_exact_matches": False}, {"direction": "nearest"}, {"direction": "forward", "allow_exact_matches": False}):
    print(kw, "->", pd.merge_asof(pred, grade, on="t", **kw).grade[0])
```

```text
            sales  wrong_mean3  center_mean3  right_mean3
day
2026-12-01     10          NaN           NaN          NaN
2026-12-02     20          NaN     20.000000          NaN
2026-12-03     30    20.000000     30.000000          NaN
2026-12-04     40    30.000000    356.666667         20.0
2026-12-05   1000   356.666667           NaN         30.0
{} -> gold
{'allow_exact_matches': False} -> silver
{'direction': 'nearest'} -> gold
{'direction': 'forward', 'allow_exact_matches': False} -> vip
```

`rolling(3)`은 기본으로 현재 행을 포함합니다. 오늘 매출을 맞히는 특성에 오늘 매출이 들어갑니다. `center=True`는 한술 더 떠, 넷째 날의 값 356.67에 다음 날의 1,000이 이미 반영되어 있습니다. `shift(1)`을 먼저 적용하면 어제까지만 씁니다. 고객이 여러 명인 표라면 `groupby`로 나눈 뒤 이동해야 옆 고객의 값이 넘어오지 않습니다.

`merge_asof`는 기본값인 `direction="backward"`가 과거 쪽을 찾으므로 대체로 안전합니다. 하지만 같은 시각도 포함하므로 9시 예측에 9시 정각의 등급 변경이 붙습니다. 그 변경이 예측 직전에 반영된다고 확신할 수 없으면 `allow_exact_matches=False`를 씁니다. `nearest`는 더 가까운 쪽이 미래라면 미래를 고를 수 있으므로 특성 추출에는 쓰지 않습니다.

## 시험 데이터를 여러 번 들여다보는 누수

특성과 분할이 모두 올바른데도 점수가 부풀려질 수 있습니다. 같은 시험 데이터로 후보 모델을 계속 비교하고 가장 좋은 것을 고를 때입니다. 앞서 기반 기술에서 본 "모의고사 200번 중 최고 점수"와 같습니다. 실력이 전혀 없는, 동전을 던져 답하는 모델들로 확인했습니다.

```python
import numpy as np
rng = np.random.default_rng(0)
for n_test in (200, 2000):
    y = rng.integers(0, 2, n_test)
    for tries in (1, 20, 200):
        best = [max((rng.integers(0, 2, n_test) == y).mean() for _ in range(tries)) for _ in range(200)]
        print(f"시험 {n_test:>4}건, 후보 {tries:>3}개 중 최고 정확도 평균 {np.mean(best):.3f}")
```

```text
시험  200건, 후보   1개 중 최고 정확도 평균 0.497
시험  200건, 후보  20개 중 최고 정확도 평균 0.569
시험  200건, 후보 200개 중 최고 정확도 평균 0.598
시험 2000건, 후보   1개 중 최고 정확도 평균 0.499
시험 2000건, 후보  20개 중 최고 정확도 평균 0.521
시험 2000건, 후보 200개 중 최고 정확도 평균 0.531
```

실제 정확도는 모두 0.5입니다. 시험 데이터가 200건일 때 200개 중 최고를 고르면 평균 0.598로 보입니다. 시험 데이터를 2,000건으로 늘리면 0.531로 줄어듭니다. **후보가 많을수록, 시험 데이터가 작을수록** 착시가 커집니다. 실제 후보들은 서로 비슷해 이보다 덜한 경우가 많지만 방향은 같습니다.

막는 방법은 역할을 나누는 것입니다. 학습 데이터로 배우고, **검증 데이터(validation set)** 로 고르고, 시험 데이터는 마지막에 한 번만 엽니다. 데이터가 적으면 안쪽 교차 검증으로 설정을 고르고 바깥쪽으로 평가하는 **중첩 교차 검증(nested cross-validation)** 을 씁니다. scikit-learn의 붓꽃 데이터 예제에서는 중첩하지 않은 점수가 평균 0.0076 높았습니다. 후보가 적고 문제가 쉬우면 차이가 작으므로, 매번 비싼 중첩 교차 검증을 할 필요는 없습니다. 수백 개를 비교했거나 후보 간 차이가 아주 작을 때 우선 고려합니다.

## LLM 평가와 미세 조정에서 생기는 누수

대규모 언어 모델(Large Language Model, LLM)을 쓸 때도 같은 문제가 있습니다. 상담 기록 10,000건으로 미세 조정하고 그중 일부로 평가한다면, 비슷한 문의가 양쪽에 들어가기 쉽습니다. 앞서 기반 기술에서 본 독립 가정이 깨진 상태입니다. 긴 문서를 조각내 무작위로 나누면 한 문서의 앞부분은 학습에, 뒷부분은 시험에 들어갑니다. 이때는 **조각이 아니라 원본 문서나 대화 단위로** 나눕니다.

완전히 같은 문장만 찾는 중복 검사로는 부족합니다. 문장을 2~4글자 조각으로 쪼개고, 흔한 조각의 비중을 낮추는 TF-IDF(Term Frequency-Inverse Document Frequency)로 유사도를 재 봤습니다. 1에 가까울수록 비슷한 문장입니다.

```python
from sklearn.feature_extraction.text import TfidfVectorizer
train = ["환불은 결제일부터 7일 안에 신청할 수 있습니다.",
         "비밀번호는 90일마다 변경해야 합니다.",
         "배송지는 출고 전까지만 바꿀 수 있습니다."]
test = ["환불은 결제일부터 7일 이내에 신청하실 수 있습니다.",
        "배송지는 출고 전까지만 바꿀 수 있습니다.",
        "법인 카드는 월 단위로 정산합니다."]
v = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4)).fit(train + test)
sim = (v.transform(test) @ v.transform(train).T).toarray()
for t, row in zip(test, sim):
    print(f"완전 일치 {'예' if t in train else '아니오':<4} 최대 유사도 {row.max():.2f}  {t}")
```

```text
완전 일치 아니오  최대 유사도 0.67  환불은 결제일부터 7일 이내에 신청하실 수 있습니다.
완전 일치 예    최대 유사도 1.00  배송지는 출고 전까지만 바꿀 수 있습니다.
완전 일치 아니오  최대 유사도 0.08  법인 카드는 월 단위로 정산합니다.
```

환불 문장은 뜻이 같지만 완전 일치 검사를 통과합니다. 글자 조각 유사도는 0.67로, 무관한 문장의 0.08과 뚜렷하게 구분됩니다. 기준값은 정해진 답이 없습니다. 유사도가 높은 순으로 시험 문장을 정렬해 눈으로 보면서 데이터에 맞는 선을 정합니다. 표현을 완전히 바꾼 문장은 글자 유사도로 찾기 어려우므로 임베딩 유사도를 함께 씁니다.

외부에서 만든 모델은 한 겹 더 어렵습니다. 공개 평가 문제가 사전 학습 데이터에 들어 있었는지 직접 확인하기 힘들기 때문입니다. 리(Lee) 등의 연구는 널리 쓰인 언어 데이터셋에서 학습과 검증의 중복이 검증 데이터의 4% 넘게 영향을 준다고 보고했습니다. 공개 벤치마크 점수는 후보를 추리는 데만 쓰고, 최종 선택은 외부에 공개하지 않은 자체 평가셋으로 하는 편이 안전합니다. 프롬프트에 넣는 예시를 평가셋에서 가져오는 실수도 함께 확인합니다.

## 누수를 찾는 순서

점수가 기대보다 훨씬 높거나 배포 후 급락했다면 세 가지를 차례로 봅니다. 중복 행, 특성 하나만으로 계산한 AUC, 그리고 특성을 뺐을 때의 변화입니다. 일부러 두 특성에 누수를 심고 확인했습니다. `refund_cnt`는 해지 뒤에 생기는 환불 건수이고, `row_id`는 해지 고객부터 추출해 번호 자체가 정답을 담은 경우입니다.

```python
import numpy as np, pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.inspection import permutation_importance
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import train_test_split

rng = np.random.default_rng(5)
n = 6000
usage, tenure = rng.normal(size=n), rng.exponential(24, n)
y = (rng.random(n) < 1 / (1 + np.exp(1.5 + 0.8 * usage + 0.02 * tenure))).astype(int)
df = pd.DataFrame({
    "usage": usage,
    "tenure": tenure,
    "refund_cnt": rng.poisson(np.where(y == 1, 1.6, 0.05)),   # 해지 뒤에 생기는 값
    "row_id": np.where(y == 1, rng.integers(0, 3000, n), rng.integers(2000, 9000, n)),  # 추출 순서가 정답을 담은 경우
    "y": y,
})
df = pd.concat([df, df.sample(300, random_state=0)], ignore_index=True)   # 재적재로 생긴 중복 행
cols = ["usage", "tenure", "refund_cnt", "row_id"]
tr, te = train_test_split(df, test_size=0.25, stratify=df.y, random_state=0)

# 1) 학습과 시험에 똑같은 행이 있는가
dup = te[cols].merge(tr[cols].drop_duplicates(), how="inner")
print(f"[중복] 시험 {len(te)}행 중 {len(dup)}행이 학습에도 존재")

# 2) 특성 하나만으로 정답이 갈리는가
for c in cols:
    a = roc_auc_score(tr.y, tr[c]); print(f"[단독 AUC] {c:<11}{max(a, 1 - a):.3f}")

# 3) 모델이 무엇에 기대는가, 빼면 얼마나 떨어지는가
m = HistGradientBoostingClassifier(random_state=0).fit(tr[cols], tr.y)
base = roc_auc_score(te.y, m.predict_proba(te[cols])[:, 1])
pi = permutation_importance(m, te[cols], te.y, scoring="roc_auc", n_repeats=10, random_state=0)
print(f"[전체 특성] 시험 AUC {base:.3f}")
for c, v in sorted(zip(cols, pi.importances_mean), key=lambda t: -t[1]):
    rest = [x for x in cols if x != c]
    a = roc_auc_score(te.y, HistGradientBoostingClassifier(random_state=0).fit(tr[rest], tr.y).predict_proba(te[rest])[:, 1])
    print(f"[중요도] {c:<11}섞었을 때 -{v:.3f} | 빼고 재학습 AUC {a:.3f}")
ok = ["usage", "tenure"]
a = roc_auc_score(te.y, HistGradientBoostingClassifier(random_state=0).fit(tr[ok], tr.y).predict_proba(te[ok])[:, 1])
print(f"[의심 특성 모두 제외] 시험 AUC {a:.3f}")
```

```text
[중복] 시험 1575행 중 101행이 학습에도 존재
[단독 AUC] usage      0.717
[단독 AUC] tenure     0.587
[단독 AUC] refund_cnt 0.882
[단독 AUC] row_id     0.977
[전체 특성] 시험 AUC 0.997
[중요도] row_id     섞었을 때 -0.255 | 빼고 재학습 AUC 0.935
[중요도] refund_cnt 섞었을 때 -0.021 | 빼고 재학습 AUC 0.981
[중요도] usage      섞었을 때 -0.002 | 빼고 재학습 AUC 0.996
[중요도] tenure     섞었을 때 -0.002 | 빼고 재학습 AUC 0.995
[의심 특성 모두 제외] 시험 AUC 0.683
```

결과에서 배울 점이 셋 있습니다.

첫째, **단독 AUC가 이 검사에서 가장 눈에 띄었습니다.** `row_id` 하나로 0.977, `refund_cnt` 하나로 0.882입니다. 앞서 기반 기술에서 본 대로 0.5가 우연 수준이니, 의미 없는 번호가 0.977이라면 설명이 필요합니다.

둘째, **순열 중요도만 보면 누수를 놓칩니다.** 순열 중요도(permutation importance)는 한 특성의 값을 뒤섞었을 때 점수가 얼마나 떨어지는지를 봅니다. `refund_cnt`의 하락 폭은 0.021에 불과합니다. 같은 정보를 담은 `row_id`가 대신 답했기 때문입니다. scikit-learn 문서도 서로 관련된 특성이 있으면 중요도가 낮게 나올 수 있다고 경고합니다.

셋째, **하나를 고치고 멈추면 안 됩니다.** `row_id`만 빼면 0.935, `refund_cnt`만 빼면 0.981입니다. 둘 다 빼야 0.683이 됩니다. 범인을 하나 찾았는데 점수가 여전히 높다면 다른 누수가 남았는지 계속 봅니다.

반대로 단독 AUC가 높다고 무조건 누수는 아닙니다. 최근 연체 여부로 다음 달 연체를 예측하면 정당하게 높을 수 있습니다. 숫자는 의심할 순서를 정해 줄 뿐이고, 판정은 그 값이 언제 만들어졌는지 담당자에게 확인해서 내립니다.

### 증상으로 좁히기

| 보이는 증상 | 먼저 의심할 원인 | 확인 방법 |
|---|---|---|
| 검증은 만점에 가까운데 운영은 크게 나쁨 | 미래 특성, 식별자, 같은 개체의 중복 | 단독 AUC, 그룹 겹침 수 |
| 무작위 검증만 좋고 시간 분할은 나쁨 | 시간 누수 또는 실제 분포 변화 | 기준 날짜를 옮겨 가며 비교 |
| 학습은 높고 올바른 시험은 낮음 | 타깃 인코딩, 일반적인 과적합 | 해당 특성을 빼고 재학습 |
| 검증과 과거 시험은 좋고 운영만 나쁨 | 미래 특성, 학습과 운영의 계산 차이 | 같은 고객·같은 시각의 특성 값 대조 |
| 누수가 없는데 서서히 나빠짐 | 누수보다 분포 변화 | 기간별 특성 분포와 성능 추적 |

넷째 줄의 대조가 특히 유용합니다. 운영에서 예측할 때 쓴 특성을 저장해 두고, 며칠 뒤 학습용 SQL로 같은 고객과 시각의 특성을 다시 뽑아 비교합니다. 시점 정합이 맞다면 두 값이 같아야 합니다. 다르면 미래가 섞였거나 두 코드의 계산 방법이 다른 것입니다.

### 다시 새지 않도록 검사를 코드로 남긴다

누수는 한 번 고쳐도 특성을 추가하거나 분할을 바꾸면 다시 생깁니다. 학습 스크립트의 첫머리에서 규칙을 검사하고, 어기면 멈추게 합니다.

```python
import numpy as np, pandas as pd

def check_split(train, test, group=None, time=None, label_end=None, keys=None):
    """분할이 규칙을 어기면 예외를 낸다. 학습 스크립트의 첫머리에서 호출한다."""
    errors = []
    if group:
        both = set(train[group]) & set(test[group])
        if both:
            errors.append(f"{group}: {len(both)}개가 학습과 시험에 모두 있음")
    if keys:
        n = test[keys].merge(train[keys].drop_duplicates(), how="inner").shape[0]
        if n:
            errors.append(f"중복 행: 시험 {len(test)}행 중 {n}행이 학습에도 있음")
    if time and label_end:
        n = (train[label_end] > test[time].min()).sum()
        if n:
            errors.append(f"{label_end}: 시험 시작 시점에 확정되지 않은 학습 정답 {n}건")
    if errors:
        raise ValueError("데이터 누수 의심\n- " + "\n- ".join(errors))

if __name__ == "__main__":
    rng = np.random.default_rng(0)
    df = pd.DataFrame({"customer_id": rng.integers(0, 500, 3000),
                       "predict_at": pd.Timestamp("2026-01-01") + pd.to_timedelta(rng.integers(0, 300, 3000), "D"),
                       "usage": rng.normal(size=3000)})
    df["label_end"] = df.predict_at + pd.Timedelta(days=30)
    opts = dict(group="customer_id", time="predict_at", label_end="label_end", keys=["customer_id", "predict_at", "usage"])

    test = df.sample(frac=0.2, random_state=0)
    try:
        check_split(df.drop(test.index), test, **opts)
    except ValueError as e:
        print("[무작위 분할]", e)

    cut = pd.Timestamp("2026-09-01")
    test = df[df.predict_at >= cut]
    train = df[(df.label_end <= cut) & ~df.customer_id.isin(test.customer_id)]
    check_split(train, test, **opts)
    print(f"[시간+고객 분할] 통과: 학습 {len(train)}행, 시험 {len(test)}행, 버린 행 {len(df) - len(train) - len(test)}행")
```

```text
[무작위 분할] 데이터 누수 의심
- customer_id: 352개가 학습과 시험에 모두 있음
- label_end: 시험 시작 시점에 확정되지 않은 학습 정답 2400건
[시간+고객 분할] 통과: 학습 699행, 시험 561행, 버린 행 1740행
```

무작위 분할은 두 규칙에 걸려 멈췄습니다. 고객과 시간을 모두 나눈 분할은 통과했지만 3,000행 중 1,740행을 버렸습니다. 이것이 엄격한 분할의 비용입니다. 기존 고객의 다음 달만 예측한다면 `group` 검사를 빼고 시간 규칙만 적용해 데이터를 아낄 수 있습니다. 최종 배포용 모델은 평가를 마친 뒤 정답이 확정된 전체 데이터로 다시 학습합니다.

이 검사는 행의 나눔만 봅니다. `refund_cnt`처럼 값에 숨은 미래는 잡지 못하므로, 특성마다 "언제 확정되는 값인가"를 적은 목록을 따로 관리해야 합니다.

## 한계와 적용 기준 Q&A

### Q. 어떤 특성이 누수인지 애매하면 어떻게 판정하나요?

앞서 기반 기술에서 본 예측 시점으로 돌아가 세 가지를 묻습니다. 그 값이 예측 시점 전에 확정되는가, 그때 우리 시스템에서 조회할 수 있는가, 정답이 달라지면 그 값도 뒤따라 달라지는가입니다. 카푸어와 나라야난은 고혈압을 예측하는 모델에 고혈압약 복용 여부를 넣은 연구를 예로 듭니다. 이미 약을 먹는 환자라면 예측할 필요가 없고, 새 환자라면 그 정보가 없습니다. 이 판정은 통계 도구가 대신할 수 없습니다.

### Q. 시험 데이터의 결측치를 전체 평균으로 채우는 것도 누수인가요?

그렇습니다. 앞서 인용한 내전 예측 연구 중 하나가 학습과 시험 데이터를 함께 써서 결측치를 채웠고, 시험 데이터의 약 95%가 결측이었기 때문에 영향이 컸습니다. 결측이 적으면 차이가 작을 수 있지만, `SimpleImputer`를 `Pipeline`에 넣으면 비용 없이 피할 수 있습니다.

### Q. 라벨 없는 시험 데이터의 특성만 쓰는 것은 괜찮나요?

예측할 대상 전체를 한꺼번에 미리 받고 그 묶음만 예측하는 업무라면 허용될 수 있습니다. 하지만 새 요청이 하나씩 들어오는 서비스라면 운영 때 할 수 없는 일이므로, 평가에서도 하지 않아야 합니다.

### Q. 시간 분할을 했는데도 운영 성능이 낮으면 누수인가요?

아닐 수도 있습니다. 시장이나 고객이 바뀌면 누수가 없어도 성능이 떨어집니다. 운영 시점의 특성 로그와 재추출한 특성을 비교해 값이 같다면 누수보다 분포 변화를 의심합니다. 값이 같은데 최근 기간일수록 점수가 낮아지는지도 확인합니다.

### Q. 데이터가 적어 그룹이나 시간으로 나누기 어려우면 어떻게 하나요?

무작위 분할로 되돌아가 높은 점수를 얻는 것은 해결책이 아닙니다. `GroupKFold`로 모든 그룹을 한 번씩 시험에 쓰고, 회차별 점수의 범위를 함께 보고합니다. 그룹이 몇 개뿐이라면 "성능을 아직 판단할 수 없다"가 정확한 결론일 수 있습니다. 이때는 자동 결정에 쓰지 말고, 예측만 기록하면서 실제 결과를 모읍니다.

### Q. 처음 점검한다면 최소한 무엇을 하면 되나요?

네 가지입니다. 학습 표에 `predict_at` 열이 있는지 보고, 특성 SQL의 모든 조인에 그 시각 조건이 있는지 확인합니다. 같은 개체가 학습과 시험에 겹치는 수를 셉니다. 특성별 단독 AUC를 뽑아 상위 다섯 개의 생성 시점을 담당자에게 묻습니다. 마지막으로 가장 최근 한 달을 떼어 한 번만 평가하고, 교차 검증 점수와 크게 다르면 배포를 멈춥니다.

<h3 class="references-heading">참고 자료</h3>

- [scikit-learn 사용자 가이드: Common pitfalls and recommended practices](https://scikit-learn.org/stable/common_pitfalls.html): 데이터 누수의 정의, 특성 선택 예제, `Pipeline` 권장
- [scikit-learn 사용자 가이드: Cross-validation](https://scikit-learn.org/stable/modules/cross_validation.html): 독립 동일 분포 가정, 그룹 분할과 시간 분할
- [scikit-learn API: TimeSeriesSplit](https://scikit-learn.org/stable/modules/generated/sklearn.model_selection.TimeSeriesSplit.html): `gap`의 단위와 기본값, 등간격 조건
- [scikit-learn 사용자 가이드: Target Encoder](https://scikit-learn.org/stable/modules/preprocessing.html#target-encoder): 교차 적합과 `fit_transform`의 차이
- [scikit-learn 사용자 가이드: Permutation feature importance](https://scikit-learn.org/stable/modules/permutation_importance.html): 순열 중요도의 정의와 상관된 특성의 한계
- [scikit-learn 예제: Nested versus non-nested cross-validation](https://scikit-learn.org/stable/auto_examples/model_selection/plot_nested_cross_validation_iris.html): 중첩하지 않은 점수의 낙관적 편향
- [imbalanced-learn: Common pitfalls and recommended practices](https://imbalanced-learn.org/stable/common_pitfalls.html): 분할 전 재표집이 일으키는 문제
- [Kapoor·Narayanan, Leakage and the Reproducibility Crisis in ML-based Science (2022)](https://arxiv.org/abs/2207.07048): 누수의 여덟 가지 분류와 내전 예측 연구 재분석
- [프린스턴대학교: Leakage and the Reproducibility Crisis 공개 표](https://reproducible.cs.princeton.edu/): 분야별 영향받은 논문 수
- [Kaufman 외, Leakage in Data Mining: Formulation, Detection, and Avoidance (2011)](https://www.cs.umb.edu/~ding/history/470_670_fall_2011/papers/cs670_Tran_PreferredPaper_LeakingInDataMining.pdf): 누수의 정식화, 관측값의 정당성 표시와 학습·예측 분리
- [Google, Rules of Machine Learning](https://developers.google.com/machine-learning/guides/rules-of-ml): 운영 특성 로그, 시간순 평가, 학습·운영 차이 측정
- [Feast: Point-in-time joins](https://docs.feast.dev/getting-started/concepts/point-in-time-joins): 시점 정합 조인과 적재 시각 필터
- [pandas API: merge_asof](https://pandas.pydata.org/docs/reference/api/pandas.merge_asof.html): `direction`과 `allow_exact_matches`의 기본값
- [pandas API: DataFrame.rolling](https://pandas.pydata.org/docs/reference/api/pandas.DataFrame.rolling.html): 창의 경계와 `center`
- [PostgreSQL 16 문서: Table Expressions](https://www.postgresql.org/docs/16/queries-table-expressions.html): 외부 조인에서 `ON`과 `WHERE`의 차이
- [Lee 외, Deduplicating Training Data Makes Language Models Better (2021)](https://arxiv.org/abs/2107.06499): 언어 데이터셋의 학습·검증 중복
