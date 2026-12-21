# GitHub 趋势 Agent — v5 M2a

核心链路:`T0 粗筛 → Tier1 元数据 → Tier2 深挖 → trend_score → gate 三态 → 每日输出/落库(SQLite)`。
纯标准库、零第三方依赖;不联网也能用 `--offline` 跑通完整链路。

## 运行

```bash
# 1) mock:无网络 5 样本自测(默认内存 DB,不触碰 data/trend_agent.db)
python main.py --mock

# 2) 离线端到端(fixture,完整链路 + 落库)
python main.py --offline --db :memory:
python main.py --offline --db logs/offline.db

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
| `--offline` | 无网络 fixture 全链路(T0→T1→T2→score→gate→输出/落库) |
| `--db PATH` | SQLite 路径;默认 `data/trend_agent.db`(可用 `TREND_AGENT_DB` 覆盖);`data/` 已忽略 |
| `--top-n N` | Tier1 元数据候选上限(默认 40) |
| `--tier2-n N` | Tier2 深挖数量上限(默认 30,实际取 `min(len(rows), N)`) |
| `--skip-tier2` | 跳过 Tier2 深挖 |
| `--window-days N` | T0 `created` 窗口天数(默认 90;不静默改变默认) |
| `--config PATH` | JSON 配置文件(阈值等) |
| `--init-db` | 仅初始化/迁移 DB |
| `--import-seed [PATH]` | 把市场信号 seed JSON 导入 DB(保留 level/source/updated_at) |
| `--set-signal STACK --level rising\|neutral\|declining [--source S] [--updated-at YYYY-MM-DD]` | 手工写入/更新语言级市场信号 |
| `--show-market` | 打印 DB 中的市场信号 |

## 模块

- `storage.py`:SQLite schema(`repos/snapshots/scores/picks/labels/market_signal_table/profiles/runs`),幂等迁移,参数化 SQL。
- `buckets.py`:7 语言桶 × 4 年龄桶 = 28 桶。
- `tiers.py`:T0 查询集合/预算/桶配额选择;Tier1 GraphQL 批量 + REST 回退。
- `tier2.py` + `adapters.py`:contributors/commits/issues/releases/README;dependents 适配器(libraries.io 仅在 `LIBRARIES_IO_API_KEY` 存在时启用)。
- `metrics.py` + `scoring.py`:v30/a/pulse 与 v5 完整 `trend_score`。
- `gate.py`:纯 demand 路由 + 生产采用(adoption)分支。
- `anchors.py`:市场信号 DB 引导与锚定源适配器接口(默认不启用任何外部源)。
- `offline.py` + `offline_fixtures.py`:离线端到端 fixture。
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

## 本轮明确不做(留给后续)

LLM 评判(rubric)、weekly 周报、画像/飞轮、正式调度;schema 已预留 `profiles/picks/labels`。
