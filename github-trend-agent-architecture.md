# GitHub 趋势 Agent — 整个项目工程图(设计规格 [spec] · v5)

> ⚠️ 文档定位:**设计规格 [spec]**,不是实现现状。以下 ⓪–⑧ 全链路、六表、飞轮闭环等
> 是 v5 的规划定稿快照;第 7 节「落地状态」写于 MVP 初期,已过时。未落地的部分按 `[spec]` 看待,
> 请勿把规格当作已建成。
> 当前已实现的模块/命令/测试见 [README.md](README.md),实测与验证记录见 [REPORT.md](REPORT.md)。
> 核心边界:agent 只输出「强信号候选」,就业价值最终判断由人完成(👤 虚线)。

---

## 0. 项目全景:设计 ↔ 实现 ↔ 验证

```mermaid
flowchart TB
    subgraph A["① 设计(规格)github-trend-agent-architecture.md"]
        A1["系统架构 ⓪–⑧"]
        A2["公式 · 阈值 · 分桶 · rubric"]
    end
    subgraph B["② 实现(MVP)main.py + 数据文件"]
        B1["T0 粗筛 → trend_score → gate → daily"]
        B2["market_signal_seed.json · README.md"]
    end
    subgraph C["③ 验证(实测)REPORT.md"]
        C1["mock 验证 unknown 冒头 ✓"]
        C2["真实数据阻塞:无 token 限流 ✗"]
    end
    A --> B --> C
    C -.->|"反馈修正设计"| A
    C -.->|"反馈修正代码"| B
```

---

## 1. 系统总体架构(⓪–⑧)

```mermaid
flowchart TB
    MS["⓪ 北极星:两阶段<br/>发现=trend_score · 筛选=就业价值gate"]

    subgraph L1["① 调度层"]
        CRON["每日 + 每周日"]
    end
    subgraph L2["② 数据采集层(三级预算)"]
        T0["Tier0 Search 粗筛<br/>读DB去重"]
        T1["Tier1 GraphQL 批量元数据"]
        T2["Tier2 深度 API(仅 top30)"]
        ANCHOR["锚定源<br/>libraries.io · HN hiring · 市场快照"]
    end
    subgraph L3["③ 发现轨 trend_score"]
        SCORE["growth·adoption_growth·community<br/>×pulse · 桶内分位数"]
    end
    subgraph L4["④ 筛选轨 gate(纯 demand,不含热度)"]
        GATE["demand(stack) →<br/>pass / unknown / fail"]
    end
    subgraph L5["⑤ LLM 评判(两级)"]
        L0["便宜模型 verdict"]
        L1["强模型 rubric"]
    end
    subgraph L6["⑥ 个性化 + 飞轮"]
        PROFILE["用户画像"]
        FLYWHEEL["👍👎 + 晋升/淘汰"]
    end
    subgraph L7["⑦ 存储层"]
        DB[("快照 + 标签 + market_signal_table")]
    end
    subgraph L8["⑧ 输出层"]
        DAILY["每日:新面孔(unknown)主角<br/>+ 熟悉项(pass)配角 + 探索1"]
        WEEKLY["周报:top10+主题+动量"]
        EXPLORE["探索池<br/>fail非就业向 + 探索注入"]
    end

    CRON --> T0 --> T1 --> T2 --> SCORE --> GATE
    ANCHOR --> GATE
    MS -.-> SCORE
    MS -.-> GATE
    GATE -->|"pass"| L0 --> L1 --> DAILY
    GATE -->|"unknown:主输出"| DAILY
    GATE -->|"fail:非就业向"| EXPLORE
    EXPLORE --> FLYWHEEL
    PROFILE --> L1
    L1 --> DB
    DB --> WEEKLY
    DB -.->|"读:去重/已知库"| T0
    DB -.->|"读:昨日快照算增速"| SCORE
    SCORE -.->|"写:今日快照"| DB
    FLYWHEEL -.->|"离线校准(周/月)"| SCORE
    FLYWHEEL --> PROFILE
    DAILY --> FLYWHEEL
    HUMAN["👤 周报批量复核 + 被动👍👎"] --> WEEKLY
    WEEKLY --> HUMAN
    HUMAN --> FLYWHEEL
```

---

## 2. 数据流水线(三级预算)

```mermaid
flowchart LR
    A["Tier0 粗筛<br/>created≤90d·pushed≤7d·stars≥200<br/>排除 awesome/interview/fork<br/>读DB去重 → 200~500"] --> B["Tier1 伪全量打分<br/>GraphQL 批量 + 读昨日快照算增速<br/>trend_score → top30(每语言桶≥2)"]
    B --> C["Tier2 深挖<br/>contributors/commit/issue/dependents/README"]
    C --> G{"gate 决策<br/>纯 demand,不含热度"}
    G -->|"pass"| D["LLM 深判 → 熟悉项 2-3"]
    G -->|"unknown"| E["新面孔(主角)4-5"]
    G -->|"fail"| X["探索池(非就业向)"]
    D --> PUSH["每日输出<br/>新面孔 + 熟悉项 + 探索1 + 关注池变化"]
    E --> PUSH
    X --> POOL["探索池"]
    POOL --> PUSH
    B -.->|"写今日快照"| DB[("DB")]
    DB -.->|"读昨日快照"| B
```

---

## 3. 打分与筛选(③ 发现轨 + ④ 筛选轨)

### 核心正交性(本轮实测确立)

```
热度(stars/forks) 与 就业信号(demand) 正交,热度绝不进 gate。
  - stars/forks  = 热度  → 只进 trend_score(发现轨)
  - dependents/downloads = 生产采用(就业信号) → 可进 gate
  - JD提及频率 = 就业信号 → 进 gate
```

### ③ trend_score(纯热度/趋势)

```
trend_score = ( 0.45·growth + 0.45·adoption_growth + 0.10·community ) × pulse_penalty
growth          = 桶内分位数( 0.6·pct(v30) + 0.4·pct(a) )
adoption_growth = 桶内分位数( dependents_growth_rate )  缺→download_growth_rate,再缺→0.3
community       = 桶内分位数( 0.4·pct(unique_contributors) + 0.4·pct(issue_close_rate) + 0.2·(1−响应时长) )
v30 = (stars_t − stars_{t−30d}) / 30 ; a = v7/v30 ; pulse = stars_last3d/stars_last30d
pulse>0.5 → ×0.7 ; pulse>0.7 → ×0.5
```

### ④ gate(纯 demand 路由,热度不参与)

```
demand 由两部分决定(均为就业信号,不含 GitHub forks):
  - JD提及信号:market_signal_table 的 level
  - 生产采用证据:绝对 dependents / downloads
gate 规则:
  栈缺失 或 updated_at 过期(>30d) → unknown
  demand ∈ {rising, neutral} 或 生产采用 ≥ 门槛 → pass
  demand = declining 且 无生产采用 → fail
  其余 → unknown
```

### 分桶

```
桶 = 语言桶(7) × 年龄桶(4) = 28 桶
语言:JS/TS · Rust · Go · Python/ML · JVM · C/C++/系统 · 其他
年龄:0–30d · 30–90d · 90–180d · ≥180d
```

---

## 4. 代码结构(MVP 已落地)

```mermaid
flowchart TB
    MAIN["main.py(单文件 · 纯标准库)"]
    MAIN --> T0["tier0_search<br/>Search API 粗筛(读 DB 去重)"]
    MAIN --> T1["tier1_meta<br/>REST 拉单 repo 元数据"]
    MAIN --> TS["trend_score<br/>28 桶分位数 · 星/龄冷启动代理"]
    MAIN --> GT["gate<br/>纯 demand 路由(不含 forks)"]
    MAIN --> DL["daily<br/>unknown 主角 · 三栏输出"]
    MAIN --> MK["mock_rows<br/>5 样本自测"]

    SEED["market_signal_seed.json<br/>7 栈手写种子表"] --> GT
    SEED --> DL

    subgraph DOCS["文档"]
        RD["README.md<br/>运行方法 + fidelity 缺口"]
        RP["REPORT.md<br/>迭代报告(好的点+问题)"]
        AR["architecture.md<br/>本权威方案"]
    end
    DOCS -.-> MAIN
```

---

## 5. 数据模型

```mermaid
erDiagram
    REPO {
        string id PK
        string full_name
        string lang
        string age_bucket
        int stars
        float trend_score
        int stock_tier
        string gate_result
        string content_hash
    }
    SNAPSHOT {
        string id PK
        string repo_id FK
        date date
        int stars
        float velocity
        float pulse
        string embedding
    }
    PICK {
        string id PK
        string repo_id FK
        date date
        string reason
        string verdict
        string channel
    }
    LABEL {
        string id PK
        string repo_id FK
        date date
        string feedback
        int dwell_ms
        string source
    }
    MARKET_SIGNAL {
        string stack PK
        string level
        string source
        date updated_at
    }
    PROFILE {
        string key PK
        string value
    }
    REPO ||--o{ SNAPSHOT : 每日记录
    REPO ||--o{ PICK : 被选中
    REPO ||--o{ LABEL : 被打标
    MARKET_SIGNAL ||--o{ REPO : 匹配技术栈
```

---

## 6. 飞轮闭环

```mermaid
flowchart LR
    U["👤 用户"] -->|"👍👎/star/停留"| L[("标签样本库")]
    U -->|"探索项暴露"| E["探索池<br/>fail非就业向 + 随机注入"]
    E --> U
    L --> PROM{"晋升/淘汰决策"}
    PROM -->|"被👍/star"| W["晋升进关注池"]
    PROM -->|"长期零互动"| K["淘汰 + 降探索预算"]
    L -.->|"离线校准(周/月)"| CAL["校准权重 + few-shot"]
    CAL -.-> SCORE["③ 发现轨"]
    CAL -.-> LLM["⑤ 评判"]
    W --> POOL["关注池"]
    SCORE --> PUSH["推送"]
    LLM --> PUSH
    POOL --> PUSH
    PUSH --> U
```

---

## 7. 落地状态(写于 MVP 初期,已过时 — 当前进度看 README)[spec]

| 状态 | 项 | 说明 |
|---|---|---|
| ✅ 已建 | 设计规格 | 架构 ⓪–⑧ + 公式 + rubric(本文件) |
| ✅ 已建 | MVP 骨架 | main.py + seed + README,纯标准库零依赖 |
| ✅ 已验证 | unknown 冒头 | mock 印证「unknown 是技术栈级,非项目级」 |
| ✅ 已修 | gate 正交性 | forks(热度)与 demand(就业)解耦,路由只认 demand |
| ❌ 阻塞 | 无 token | 共享公网 IP 被限流 `X-RateLimit-Remaining: 0`,真实数据不可得,**token 非可选** |
| ⚠️ 缺口 | 增速 fidelity | 「星/龄」是冷启动代理,非真 Δstars,会高估年轻小项目 |
| ⚠️ 缺口 | 锚定源质量 | seed 仅手写 7 栈;真实 JD/采用源未接,= gate 上限 |
| ⚠️ 缺口 | 桶边界未验 | `created:>=90d` 窗口内 `>=180d` 老项目与 young 同台,分布未知 |
| ⚠️ 缺口 | 样本量 | mock 仅 5 个,真实 unknown 命中率仍是开放问题 |

---

## 8. 关键边界(无解部分,👤 虚线体现)

- **就业价值预测**:agent 到「强信号候选 + 确定性打标」为止,结论由人下。
- **地域/市场对齐**:国内 JD 信号无干净自动来源,实际 = A 自动 + D 人工快照。锚定源是 gate 上限。
- **「每天 10 个全新」**:每日「新面孔 4-5 + 熟悉项 2-3 + 探索 1-2 + 关注池变化」,完整 top10 移入周报。
- **人工吞吐**:每日几乎不介入,主要人工点 = 周报批量复核 + 随手👍👎。
- **环境依赖**:真实数据验证必须 token(只读 scope、用完吊销);未认证限流按公网 IP 计,本机多工具抢额度。

---

## 附录 A:完整 rubric prompt(v5)

```text
你是技术尽职调查员。对一个 GitHub 项目,评估其「实质与趋势质量」,输出
结构化、可复现、有证据约束的结果。你的输出用于关注池排序与推送文案。

【注意:就业价值打标已由上游 gate 完成,你不得重复计算就业价值】

【评估对象】
- 项目: {full_name}
- gate 结果: {pass|unknown|fail}
- 市场信号(该技术栈): {market_signal_table 相关行}
- 归一化元数据(分位数,非原始数): {trend_score 各子项 + pulse 标签}
- README 节选

【证据纪律(违反即该维度判 0)】
1. 判断「实质」必须引用 README 原文(≤40字),并标证据等级:
   [SELF] 作者自述,未经独立验证
   [DATA] 可由公开数据验证(依赖方/commit/issue 等)
2. 形容词("blazingly fast"、"production-ready")不算证据。
3. 禁止预测"会不会火"。只评估"当前证据强度"。

【Rubric(0–5,锚点固定保证跨天一致)】
1. problem 问题真实性
   5=痛点可独立验证且有明确受害者(DATA)  3=仅作者描述(SELF)  1=伪需求
2. trend 技术栈趋势(以注入的市场信号为准,禁止用训练语料旧印象覆盖)
   5=市场信号 rising  3=neutral/unknown  1=declining
3. substance 实质/可迁移技能
   5=学到可迁移方法/架构(不绑特定公司)  3=有值但绑特定工具  1=列表/样板/营销壳
4. growth 增长真实性
   5=星标增长伴随 commit/依赖方协同证据(DATA)  3=只有 star  1=疑似脉冲/刷星
5. lifecycle 生命周期(服务「推新」)
   5=早期但已过最低证据门槛  3=已成熟(可学但非新)  1=太早无证据或已废弃

【输出:严格 JSON,不要多余文字】
{
  "tech_stack": ["..."],
  "scores": {"problem":0,"trend":0,"substance":0,"growth":0,"lifecycle":0},
  "quality_score": 0,
  "evidence": [{"claim":"...","quote":"...","level":"SELF|DATA"}],
  "reason": "一句话:它是什么 / 为什么可能值得你投入 / 一个风险",
  "verdict": "strong_yes | weak_yes | no",
  "unverified_flags": ["仅依赖作者自述的点"]
}

加权:quality_score =
  (0.30·trend + 0.30·substance + 0.20·growth + 0.10·problem + 0.10·lifecycle) × 20

【工程约束】
- temperature = 0
- 同一 repo 若 (README SHA + 最新 commit SHA + release 数) 无变化,不重判,复用上次分数
```
