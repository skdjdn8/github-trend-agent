# GitHub 趋势 Agent — v5 M2b

核心链路:`T0 粗筛 → Tier1 元数据 → Tier2 深挖 → trend_score → gate 三态 → LLM 两级评判(pass)
→ daily 四栏(新面孔/熟悉项/探索/关注池变化) + weekly 周报(top10/主题/动量)`。
纯标准库、零第三方依赖;不联网也能用 `--offline` 跑通完整链路(含 mock LLM、缓存、探索池、关注池、报告文件)。

## 运行

```bash
# 1) mock:无网络 5 样本自测(默认内存 DB,不触碰 data/trend_agent.db;保留旧行为)
python main.py --mock

# 2) 离线端到端(fixture,完整链路 + mock LLM + daily/weekly + 落库/报告文件)
python main.py --offline --db :memory:
python main.py --offline --db logs/offline.db --report-dir logs/reports

# 3) 离线测试(纯 mock,不联网)
python -m unittest -v

# 4) 真实数据(未认证:Search 10/min,REST 60/hr)
python main.py --top-n 20 --window-days 90

# 5) 真实数据(带 token:GraphQL 批量 Tier1)
#    Windows: set GH_TOKEN=ghp_xxx && python main.py
#    bash:    export GH_TOKEN=ghp_xxx && python main.py
```

## 常用参数

| 参数 | 说明 |
|---|---|
| `--mock` | 旧 5 样本自测;默认 `:memory:` 库,`--db` 可指定文件 |
| `--offline` | 无网络 fixture 全链路(T0→T1→T2→score→gate→daily(mock LLM)→weekly→落库/报告) |
| `--daily` | 仅生成某日 daily 报告(消费 DB 已有 scores/gate/LLM 结果;同日幂等) |
| `--weekly` | 生成周报(完整 top10 + 主题 + 动量;基于 DB 周维度汇总) |
| `--date YYYY-MM-DD` | 指定日期(默认今天 UTC;用于 daily/weekly/关注池/探索池命令) |
| `--report-dir DIR` | 报告输出目录(默认 `logs/reports`;也可用 `TREND_AGENT_REPORT_DIR`) |
| `--llm-mock` | 使用确定性 mock LLM(离线测试用;输出明确标记 mock,不冒充真实 LLM) |
| `--daily-new N` / `--daily-familiar N` / `--daily-explore N` | daily 配额覆盖(默认 5 / 3 / 2) |
| `--db PATH` | SQLite 路径;默认 `data/trend_agent.db`(可用 `TREND_AGENT_DB` 覆盖);`data/` 已忽略 |
| `--top-n N` | Tier1 元数据候选上限(默认 40) |
| `--tier2-n N` | Tier2 深挖数量上限(默认 30,实际取 `min(len(rows), N)`) |
| `--skip-tier2` | 跳过 Tier2 深挖 |
| `--window-days N` | T0 `created` 窗口天数(默认 90;不静默改变默认) |
| `--config PATH` | JSON 配置文件(阈值/配额/LLM base/model 等) |
| `--init-db` | 仅初始化/迁移 DB |
| `--import-seed [PATH]` | 把市场信号 seed JSON 导入 DB(保留 level/source/updated_at) |
| `--set-signal STACK --level rising\|neutral\|declining [--source S] [--updated-at YYYY-MM-DD]` | 手工写入/更新语言级市场信号 |
| `--show-market` | 打印 DB 中的市场信号 |
| `--watchlist-add NAME [--watchlist-note N] [--watchlist-source S]` | 加入最小关注池 |
| `--watchlist-remove NAME` / `--watchlist-list` | 移出 / 列出关注池 |
| `--explore-add NAME` / `--explore-remove NAME` | 显式加入 / 停用探索池项目 |
| `--explore-seed NAME... [--explore-reset]` | 按顺序显式 seed 探索池(重复注入幂等) |
| `--explore-reorder NAME...` | 按顺序重排探索池优先级 |
| `--explore-list` | 列出探索池 |

## LLM 两级评判(⑤)

- 模块:`llm.py`。只对 **gate=pass** 的项目执行;`unknown` 是新面孔主角、不做就业价值重判;`fail` 进探索池。
- 两级流程:**便宜模型 verdict → 强模型 rubric**。
  - 便宜模型只判断「是否值得进入强模型 rubric」,不评估就业价值、不输出分数。
  - `strong_yes` / `weak_yes` → 进入强模型;`no` → 跳过强模型(记录 `skipped_cheap_no`)。
  - 便宜模型调用/校验失败 → 保守直通强模型并记录 `cheap_status=validation|provider`(不静默丢失,也不编造)。
- 强模型 prompt 使用架构文档附录 A 完整 rubric,填入 `full_name`、gate 结果、市场信号、
  归一化元数据(分位数/子项 + pulse 标签,不含原始 stars/forks)、README 节选。
- 强制 `temperature=0`、严格 JSON;校验 `scores`(problem/trend/substance/growth/lifecycle 各 0–5)、
  `verdict` 枚举(`strong_yes|weak_yes|no`)、`quality_score` 加权公式
  `(0.30·trend + 0.30·substance + 0.20·growth + 0.10·problem + 0.10·lifecycle) × 20`
  (容差 0.05)、`evidence`(claim/quote/level SELF|DATA)、`reason`、`unverified_flags`。
  校验失败按 `llm_max_retries` 重试,最终失败记录错误到 `llm_judgments`/报告,不伪造分数。

### 环境变量 / 配置

| 环境变量 | 说明 |
|---|---|
| `LLM_API_KEY` | OpenAI-compatible API key;只从环境变量读取,不写入文件/日志/错误信息 |
| `LLM_API_BASE` | Chat Completions base(默认 `https://api.openai.com/v1`;实际请求 `{base}/chat/completions`) |
| `LLM_CHEAP_MODEL` | 便宜模型名(默认 `gpt-4o-mini`;可被 `--config` 的 `llm_cheap_model` 覆盖) |
| `LLM_STRONG_MODEL` | 强模型名(默认 `gpt-4o`;可被 `--config` 的 `llm_strong_model` 覆盖) |
| `LLM_MAX_RETRIES` / `LLM_TIMEOUT` | 校验/调用失败重试次数(默认 1)与超时秒数(默认 30) |
| `DAILY_NEW_FACES` / `DAILY_FAMILIAR` / `DAILY_EXPLORE` | daily 配额覆盖(默认 5 / 3 / 2) |

- **无 key 行为**:没有 `LLM_API_KEY` 时 `llm_status=unavailable`,不调用任何模型、不伪造 verdict/分数;
  熟悉项回退按 `trend_score` 排序,报告与输出明确标注 `LLM 未配置`。
- **mock 模式**:`--offline` 固定使用确定性 `MockLLMProvider`;`--daily --llm-mock` 也可显式启用。
  mock 输出在 `tech_stack`/`reason`/`unverified_flags`/报告 `llm_status=mock` 中明确标记,仅用于离线链路与测试,
  **不代表真实 LLM 判断**。provider 网络路径测试用 mock `urlopen`,不发起真实调用。
- **缓存**:`llm_cache` 表。key 含 `README SHA + 最新 commit SHA + release 数 + prompt 版本`
  (另含 `full_name/stage/model`);相同 key 复用上次强模型结果(状态 `cached`,不再调用 provider);
  任一要素变化即失效重判。`llm_judgments` 记录每 repo/日/阶段的 cheap/strong 状态、verdict、quality 与错误。

## daily(v5 四栏)与 weekly

- **daily**:`daily_report.py`。四栏:新面孔(`unknown`,主角,默认 5)、熟悉项(`pass`,配角,默认 3,
  按 LLM 强模型 `quality_score`/verdict 排序;LLM 不可用时回退 `trend_score`)、探索(`fail`/探索池,默认 2)、
  关注池变化(`added/removed/changed`)。候选不足时取现有并在报告/输出标注 `shortfall`。
  - 只消费 DB 中已有 `scores` / `repos.gate_result` / LLM 结果;**forks/stars 不作为 gate 输入**。
  - 落库:`picks`(channel=`unknown|pass|explore`,含 date/reason/verdict)、`daily_reports`。
  - 报告文件:`<report-dir>/daily-<date>.md` 与 `.json`。
  - 同日重复运行幂等:复用已有 `daily_reports`,不重复选择/写 picks/抽取探索池。
- **weekly**:`weekly.py`。基于 DB `snapshots/scores/picks` 周维度汇总;输出**完整 top10**(v5 要求)、
  确定性主题(语言桶/语言/topics 频次;LLM 主题摘要可选,缺失/异常时回退)、动量
  (本周最新快照 stars − 上周快照 stars,`source=snapshot`;缺上周快照时标注 `source=proxy`,
  `proxy_trend_score`,不伪装真实差值)。
  - 落库:`weekly_reports`;报告文件:`<report-dir>/weekly-<YYYY-Www>.md` 与 `.json`;同周重跑幂等复用。
- **探索池**:`explore.py` + `explore_pool`/`explore_state` 表。只收纳 `gate=fail` 或显式 seed 的候选;
  每日抽取 1–2 条,周期内轮转不重复,耗尽后自动进入下一周期;重复注入幂等;支持显式 seed/重排与确定性随机;
  抽取时排除当日 `gate=pass` 项目,不与熟悉项混用。
- **最小关注池**:`watchlist.py` + `watchlist`/`watchlist_events`/`watchlist_snapshots` 表。
  提供 add/remove/list 与 CLI;daily 展示当日 `added/removed/changed`(与上一日快照比较 stars/gate/trend_score)。
  **本轮不做完整画像/飞轮/自动晋升淘汰/正式调度(留给 M3)**;不把 fixture/mock 当真实用户反馈
  (offline fixture 来源如实标 `offline_fixture` 且注明非真实用户反馈)。

## 模块

- `storage.py`:SQLite schema v2(`repos/snapshots/scores/picks/labels/market_signal_table/profiles/runs` +
  `llm_cache/llm_judgments/explore_pool/explore_state/watchlist/watchlist_events/watchlist_snapshots/daily_reports/weekly_reports`),
  幂等迁移,参数化 SQL。
- `buckets.py`:7 语言桶 × 4 年龄桶 = 28 桶。
- `tiers.py`:T0 查询集合/预算/桶配额选择;Tier1 GraphQL 批量 + REST 回退。
- `tier2.py` + `adapters.py`:contributors/commits/issues/releases/README;dependents 适配器(libraries.io 仅在 `LIBRARIES_IO_API_KEY` 存在时启用)。
- `metrics.py` + `scoring.py`:v30/a/pulse 与 v5 完整 `trend_score`。
- `gate.py`:纯 demand 路由 + 生产采用(adoption)分支。
- `anchors.py`:市场信号 DB 引导与锚定源适配器接口(默认不启用任何外部源)。
- `llm.py`:两级 LLM 评判、prompt、严格校验、provider(OpenAI-compatible / mock / unavailable)、DB 缓存。
- `explore.py` / `watchlist.py`:探索池轮转与最小关注池。
- `daily_report.py` / `weekly.py`:daily 四栏与 weekly 周报(报告文件 + DB 持久化)。
- `offline.py` + `offline_fixtures.py`:离线端到端 fixture(含 mock LLM、daily、weekly)。
- `main.py`:CLI 编排与旧 API 兼容包装。

## gate 与 adoption 口径

- `gate` 只用 demand + 生产采用,**forks/stars 是热度,绝不参与路由**(输出 `·forks>=5` 仅展示)。
- demand:`market_signal_table` 语言级 `level`(按 GitHub `language` 原样匹配,不与语言桶合并)。`rising/neutral`→`pass`;`declining` 无采用→`fail`;栈缺失或 `updated_at` 过期(>30d)→`unknown`。
- adoption:`dependents ≥ adoption_min_dependents` 或 `downloads ≥ adoption_min_downloads` → `pass`(含 `declining + adoption`)。阈值可来自环境变量 `ADOPTION_MIN_DEPENDENTS` / `ADOPTION_MIN_DOWNLOADS` 或 `--config` JSON;**默认值 10 / 1000 为保守占位,尚未用真实数据校准(待校准)**。
- 缺失数据为 `None`(不伪造 0),`None` 不满足 adoption 门槛。

## trend_score 缺失/边界口径(已写入 REPORT #4)

- `growth`:有 30d 快照时 `0.6·pct(v30)+0.4·pct(a)`;`a` 缺失时仅用 `pct(v30)`。无 30d 快照时用「星/龄」冷启动代理,`is_proxy=True` 并在输出标记 `·proxy(星/龄)`,不伪装成真增速。
- `adoption_growth`:桶内分位数(`dependents_growth_rate`);缺失回落 `download_growth_rate`;再缺回落固定 **0.3**。
- `community`:`0.4·pct(unique_contributors)+0.4·pct(issue_close_rate)+0.2·(1−min(hours/168,1))`;子项缺失按 0.0 保守贡献;响应时长当前用 issue 关闭时长中位数近似。
- `pulse`:缺失不惩罚;`pulse>0.5→×0.7`,`pulse>0.7→×0.5`(严格大于,边界 0.5/0.7 不额外惩罚)。
- 分位数只在桶内计算;桶内样本 `n=1` 时取保守中性 `0.5`;真实历史组与代理组分开计算分位数。

## 桶与窗口

- 7 语言桶:JS/TS · Rust · Go · Python/ML · JVM · C/C++/系统 · 其他;4 年龄桶:0–30d · 30–90d · 90–180d · ≥180d。
- 默认 `created:>=90d` 窗口下真实样本只可能落入 `0-30d`/`30-90d`;`90-180d` 需 `--window-days >90`,`>=180d` 需 `>180`,否则只是空桶(不伪造样本)。
- top 候选选择保证每个语言桶 ≥2(样本不足时取现有样本并打印缺口);查询集合 9 条覆盖 7 桶,受未认证 Search 10/min 预算约束(预检剩余额度不足时跳过超额查询)。

## 本轮明确不做(留给 M3)

完整用户画像、飞轮晋升/淘汰、LLM 离线校准权重、正式定时调度(scheduler);schema 已为 `profiles/labels/watchlist` 预留接口。
真实 LLM 外部调用本轮未验证(无 key),只实现了 provider 与 mock/降级路径。
