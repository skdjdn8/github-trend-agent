# GitHub 趋势 Agent — v5 M3(真实路径 / DeepSeek 验证)

> 🚀 **只是想用(不是开发)?→ [QUICKSTART.md](QUICKSTART.md)：3 分钟本地自托管，密钥只存在你自己电脑上。**

核心链路:`T0 粗筛 → Tier1 元数据 → Tier2 深挖 → trend_score → gate 三态 → LLM 两级评判(pass)
→ daily 四栏 + weekly 周报 → 反馈/画像/飞轮 → 离线校准 → 调度`。
纯标准库、零第三方依赖;不联网也能用 `--offline` / `--offline-m3` 跑通完整闭环(含 mock LLM、缓存、探索池、关注池、反馈、画像、飞轮、校准、调度)。

> **诚实边界**:所有离线 fixture / mock LLM 输出均明确标记(`offline_fixture` / `mock`),不代表真实用户反馈、
> 真实 LLM 判断或真实采用数据。2026-12-21 已用真实 `GH_TOKEN`(Token 路径 Tier1 GraphQL 4/4)与 DeepSeek
> (`deepseek-flash` cheap / `deepseek-v4-pro` strong)完成真实两级 LLM + 真实数据验证;多 provider 底座、
> 真实路径持久化、`--doctor`、`--review`、Windows 定时任务见 `REPORT.md` 迭代 #7/#8/#9。
> 仍缺权威 adoption 数据源、真实 JD 提及数据源、真实用户反馈/人工复核样本。libraries.io 已于 2025 年关停并移除。

## 运行

```bash
# 1) mock:无网络 5 样本自测(默认内存 DB,不触碰 data/trend_agent.db;保留旧行为)
python main.py --mock

# 2) 离线端到端(M2b 语义保留:fixture + mock LLM + daily/weekly + 落库/报告文件)
python main.py --offline --db :memory:
python main.py --offline --db logs/offline.db --report-dir logs/reports

# 3) M3 最终离线闭环(fixture→评分→mock LLM→daily/weekly→反馈→画像/飞轮→校准→下一轮;需文件 DB)
python main.py --offline-m3 --db logs/offline_m3.db --report-dir logs/reports_m3

# 4) 离线测试(纯 mock,不联网,只用临时 DB)
python -m unittest -v

# 5) 真实数据(未认证:Search 10/min,REST 60/hr)
#    扫描会持久化 scores/gate,并自动生成 v5 daily(有 LLM key 时调用真实模型;否则 llm_status=unavailable)
python main.py --top-n 20 --window-days 90

# 6) 真实数据(带 token:GraphQL 批量 Tier1)
#    Windows: set GH_TOKEN=ghp_xxx && python main.py
#    bash:    export GH_TOKEN=ghp_xxx && python main.py

# 7) 就绪检查(不打印密钥;检查 GH/LLM/adoption/DB/调度)
python main.py --doctor --config llm_providers.json

# 8) 人工复核(交互式:up/down/star/s/q;写 labels,source=manual_review)
python main.py --review --config llm_providers.json --db data/trend_agent.db --date 2026-12-21
```

## 常用参数

| 参数 | 说明 |
|---|---|
| `--mock` | 旧 5 样本自测;默认 `:memory:` 库,`--db` 可指定文件 |
| `--offline` | 无网络 fixture 全链路(T0→T1→T2→score→gate→daily(mock LLM)→weekly→落库/报告) |
| `--offline-m3` | M3 最终离线闭环(需文件 DB;包含反馈/画像/飞轮/校准/下一轮;报告写清 mock/fixture 标记) |
| `--daily` | 生成/复用某日 daily 报告(消费 DB 已有 scores/gate/LLM 结果;同日幂等) |
| `--weekly` | 生成周报(完整 top10 + 主题 + 动量;基于 DB 周维度汇总) |
| `--date YYYY-MM-DD` | 指定日期(默认今天 UTC;用于 daily/weekly/关注池/探索池/反馈/飞轮) |
| `--report-dir DIR` | 报告输出目录(默认 `logs/reports`;也可用 `TREND_AGENT_REPORT_DIR`) |
| `--llm-mock` | 使用确定性 mock LLM(离线测试用;输出明确标记 mock,不冒充真实 LLM) |
| `--doctor` | 就绪检查(凭据/数据源/DB/调度),不打印任何密钥 |
| `--review` / `--review-top N` | 交互式人工复核当日候选(写 labels,source=manual_review;默认前 10 个) |
| `--daily-new N` / `--daily-familiar N` / `--daily-explore N` | daily 配额覆盖(默认 5 / 3 / 2) |
| `--db PATH` | SQLite 路径;默认 `data/trend_agent.db`(可用 `TREND_AGENT_DB` 覆盖);`data/` 已忽略 |
| `--top-n N` | Tier1 元数据候选上限(默认 40) |
| `--tier2-n N` | Tier2 深挖数量上限(默认 30,实际取 `min(len(rows), N)`) |
| `--skip-tier2` | 跳过 Tier2 深挖 |
| `--window-days N` | T0 `created` 窗口天数(默认 90;不静默改变默认) |
| `--config PATH` | JSON 配置文件(阈值/配额/LLM/飞轮/校准/调度等) |
| `--init-db` | 仅初始化/迁移 DB(schema v3) |
| `--import-seed [PATH]` | 把市场信号 seed JSON 导入 DB(保留 level/source/updated_at) |
| `--set-signal STACK --level rising\|neutral\|declining [--source S] [--updated-at YYYY-MM-DD]` | 手工写入/更新语言级市场信号 |
| `--show-market` | 打印 DB 中的市场信号 |
| `--watchlist-add NAME [--watchlist-note N] [--watchlist-source S]` | 加入最小关注池 |
| `--watchlist-remove NAME` / `--watchlist-list` | 移出 / 列出关注池 |
| `--explore-add NAME` / `--explore-remove NAME` | 显式加入 / 停用探索池项目 |
| `--explore-seed NAME... [--explore-reset]` | 按顺序显式 seed 探索池(重复注入幂等) |
| `--explore-reorder NAME...` | 按顺序重排探索池优先级 |
| `--explore-list` | 列出探索池 |
| `--feedback NAME --signal up\|down\|star [--dwell-ms N] [--source S] [--date D]` | 记录一条用户反馈/标签 |
| `--import-feedback PATH [--source S]` | 批量导入反馈 JSON/CSV(重复键幂等跳过;默认 source 传给缺失行) |
| `--labels-list` | 列出 labels 并汇总(可配合 `--date` 过滤) |
| `--profile-rebuild` / `--profile-show` | 从 labels/watchlist 重建画像 / 显示可解释画像 |
| `--profile-set KEY=VALUE ...` / `--profile-import PATH` | 手工设置/导入画像字段(可选入口) |
| `--flywheel` / `--flywheel-dry-run` | 运行飞轮(晋升/降级/淘汰 + 探索预算)/ 仅输出 dry-run 摘要不写库 |
| `--calibrate` | 基于已标注 labels 离线校准(样本不足→`pending` 保持基线) |
| `--calibrate-enable` / `--calibrate-disable` | 显式启用当前 ready 校准版本 / 回退 v5 基线(保留校准记录) |
| `--calibration-show` | 显示校准状态、基线/校准权重、few-shot ids、生效版本 |
| `--scheduler-run-due` / `--scheduler-run-now` / `--scheduler-status` | 调度入口(等价于 `scheduler.py`;`--scheduler-task` 可限定任务) |
| `--scheduler-now ISO` | 调度假时钟(测试/补跑指定时间) |

## LLM 两级评判(⑤)

- 模块:`llm.py`。P0 起对 daily 的「值得关注」候选(按热度列前,与 gate 无关)执行;gate 退场为每项旁注标签。
- 两级流程:**便宜模型 verdict → 强模型 rubric**。
  - 便宜模型只判断「是否值得进入强模型 rubric」,不评估就业前景、不输出分数。
  - `strong_yes` / `weak_yes` → 进入强模型;`no` → 跳过强模型(记录 `skipped_cheap_no`)。
  - 便宜模型调用/校验失败 → 保守直通强模型并记录 `cheap_status=validation|provider`。
- 强模型 prompt 使用架构文档附录 A 完整 rubric,填 `full_name`、gate 结果、市场信号、
  归一化元数据(分位数/子项 + pulse 标签,不含原始 stars/forks)、README 节选。
- 强制 `temperature=0`、严格 JSON;校验 `scores`(5 维 0–5)、`verdict` 枚举、`quality_score` 加权公式
  `(0.30·trend + 0.30·substance + 0.20·growth + 0.10·problem + 0.10·lifecycle) × 20`(容差 0.05)、
  `evidence`(claim/quote/level SELF|DATA)、`reason`、`unverified_flags`。失败按 `llm_max_retries` 重试并记录,不伪造分数。
- 缓存 key 至少含 README SHA + 最新 commit SHA + release 数 + prompt 版本(另含 full_name/stage/model;
  校准启用时另含校准版本,见下文「离线校准」)。
- 无 `LLM_API_KEY` 时 `llm_status=unavailable`,不调用模型、不伪造 verdict/分数。

### 环境变量 / 配置

| 环境变量 | 说明 |
|---|---|
| `LLM_API_KEY` | OpenAI-compatible API key;只从环境变量读取,不写入文件/日志/错误信息 |
| `LLM_API_BASE` | Chat Completions base(默认 `https://api.openai.com/v1`) |
| `LLM_CHEAP_MODEL` / `LLM_STRONG_MODEL` | 便宜/强模型名(默认 `gpt-4o-mini` / `gpt-4o`) |
| `LLM_MAX_RETRIES` / `LLM_TIMEOUT` | 校验/调用失败重试次数(默认 1)与超时秒数(默认 30) |
| `DAILY_NEW_FACES` / `DAILY_FAMILIAR` / `DAILY_EXPLORE` | daily 配额覆盖(默认 5 / 3 / 2) |
| `ADOPTION_MIN_DEPENDENTS` / `ADOPTION_MIN_DOWNLOADS` | 生产采用门槛(默认 1 / 1000;dependents 已按 github_html 口径重校,见 config.py) |
| `FLYWHEEL_WINDOW_DAYS` / `FLYWHEEL_PROMOTE_MIN_POSITIVE` / `FLYWHEEL_NEGATIVE_ELIMINATE` / `FLYWHEEL_IDLE_DAYS` | 飞轮规则覆盖 |
| `CALIBRATION_MIN_SAMPLES` | 离线校准最少样本数(默认 8) |
| `SCHEDULER_DAILY_TIME` / `SCHEDULER_WEEKLY_DAY` / `SCHEDULER_WEEKLY_TIME` / `SCHEDULER_LOG_PATH` | 调度配置(默认 `09:00` / `sun` / `10:00` / `logs/scheduler.log`) |

- **mock 模式**:`--offline` / `--offline-m3` 使用确定性 `MockLLMProvider`;`--daily --llm-mock` 也可显式启用。
  mock 输出在 `tech_stack`/`reason`/`unverified_flags`/报告 `llm_status=mock` 中明确标记,**不代表真实 LLM 判断**。
- **缓存**:`llm_cache` 表。相同 key 复用强模型结果(状态 `cached`);任一要素变化即失效重判。
- **DeepSeek 示例(本次真实验证模型)**:可直接用旧方式设置 `LLM_API_KEY` + `LLM_API_BASE` + `LLM_CHEAP_MODEL` +
  `LLM_STRONG_MODEL`,或改用下方「LLM 底座」把 provider 与 key 变量一起声明;key 不要写入文件或日志。
- **真实验证(迭代 #7)**:匿名真实扫描 4 个候选(gate:unknown=2/pass=2)成功落 `scores=4` 并自动生成 v5 daily;
  随后在同一真实 DB 上用 DeepSeek `deepseek-flash` → `deepseek-v4-pro` 重生成 daily,strong 评判 2/2 通过严格校验
  (quality=44/38,verdict=no,errors=[]);早期用 `deepseek-chat` 做 strong 时因 quality 公式不一致被校验拒绝,
  保留严格校验、未绕过。

### LLM 底座(多 provider,自由切换 key/model)

key 只是调用凭证:用一个 JSON 声明多个 OpenAI-compatible provider,`cheap`/`strong` 可以来自不同厂商、不同 key。
参考 [llm_providers.example.json](llm_providers.example.json),结构如下:

```json
{
  "llm": {
    "providers": [
      {"name": "deepseek", "base_url": "https://api.deepseek.com/v1", "api_key_env": "DeepSeek",
       "models": {"cheap": "deepseek-flash", "strong": "deepseek-v4-pro"}},
      {"name": "openai", "base_url": "https://api.openai.com/v1", "api_key_env": "OPENAI_API_KEY",
       "models": {"cheap": "gpt-4o-mini", "strong": "gpt-4o"}},
      {"name": "local", "base_url": "http://127.0.0.1:8000/v1", "api_key_env": "LOCAL_LLM_API_KEY",
       "models": {"cheap": "local-model", "strong": "local-model"}}
    ],
    "stage": {"cheap": "deepseek:deepseek-flash", "strong": "deepseek:deepseek-v4-pro"}
  }
}
```

- `api_key_env`:该 provider 的 key 从哪个环境变量读取(缺省回退 `LLM_API_KEY`)。你的 DeepSeek key 若存在用户变量
  `DeepSeek`,把 `api_key_env` 写成 `"DeepSeek"` 即可,无需改名或复制。
- `stage`:`cheap`/`strong` 用哪个 `provider:model`;两者可以跨 provider(例如便宜走本地/DeepSeek,强判走另一个)。
- 单 provider 时 `stage` 可以省略 provider 前缀,直接写模型名。
- 用法:`python main.py --config llm_providers.example.json ...`;所有入口(daily/weekly/scheduler/real scan)
  都走同一个 `llm.get_provider`。
- 兼容性:不写 `llm_providers` 时,行为与旧版完全一致(单一 `LLM_API_KEY`/`LLM_API_BASE`)。
- 当前生效配置:[llm_providers.json](llm_providers.json)(`api_key_env=DeepSeek`,`llm_timeout=120`);
  强模型(如 deepseek-v4-pro)响应可能 >30s,建议 `llm_timeout` 设 120,否则会报读超时。

## 反馈/标签采集(M3 ①)

- 模块:`feedback.py`;复用现有 `labels` 表(`feedback` 列存信号)。信号严格限定 `up|down|star`;
  日期 `YYYY-MM-DD`;`dwell_ms` 非负整数;`source` 非空且如实记录(如 `manual`、`offline_fixture`)。
- CLI:
  ```bash
  python main.py --feedback go/agent-kit --signal up --dwell-ms 1500 --source manual --date 2026-12-21
  python main.py --import-feedback logs/feedback.json --source offline_fixture --date 2026-12-21
  python main.py --labels-list [--date 2026-12-21]
  ```
- 批量导入格式:
  - JSON:数组 `[{"full_name","signal","date","dwell_ms","source"}]`,或 `{"items":[...]}` / `{"labels":[...]}`。
  - CSV:表头 `full_name,signal,date,dwell_ms,source`(字段可选 `date/dwell_ms/source`,缺失用 `--date`/`--source`)。
  - 逐条校验;非法行记入 errors 并返回 rc=2,合法行写入。
- **去重策略(幂等)**:同 `(repo_id, date, signal, source)` 视为同一条反馈,重复写入/导入跳过并计入 `duplicates`
  (保留首次 `dwell_ms`);不同信号/不同来源分别记录。不同日期不冲突。
- **不伪造来源**:`source` 原样落库;offline fixture 全部写 `offline_fixture`,不会改写成 `manual`。
- 保留现有 watchlist 最小管理;daily 的 picks/watchlist_events 口径不变。

## 用户画像(profiles,M3 ②)

- 模块:`profile.py`;持久化在 `profiles` 表 key=`user_profile`,完全可解释、可重建。
- 推导规则(确定性,写入画像 `rules` 字段):
  - 信号权重:`up=+1`,`star=+1`,`down=-1`;active watchlist 中项目语言各 `+0.5`。
  - `language_weights` / `lang_bucket_weights`:按 repo 的 `lang` / 语言桶累加;`preferred_langs` /
    `preferred_lang_buckets` 为权重 >0 的 Top3。
  - `behavior`:up/down/star 计数、positive/negative、平均 dwell_ms、来源分布。
  - `explore_budget`:基线默认 2(可配置);负向占比 >0.5 且样本 ≥4 → -1;正向 ≥5 且负向占比 ≤0.2 → +1;
    叠加飞轮调整量 `explore_budget_adjustment`,并夹在 `[flywheel_explore_budget_min, flywheel_explore_budget_max]`(默认 [1,3])。
  - `data_quality`:样本数、来源分布、是否含 fixture/mock 来源与说明;明确标注「不是真实大样本用户画像」。
- 个性化边界:
  - **只影响排序/推送**:daily `familiar` 按 `quality + profile_boost` 排序、`explore` 抽取按偏好优先(仅排序)、
    探索配额取 `min(cfg.daily_explore, profile.explore_budget)`。
  - **绝不参与 gate**:gate 仍只认 demand + 生产采用;画像不进入 `gate_detail`/路由,`daily` 报告
    `personalization.gate_unchanged=true` 并记录每项 `profile_boost`。
  - **画像为空时与 M2b 一致**:无 `user_profile` 时 boost=0、探索配额=cfg 配额、无排序变化。
- CLI:`--profile-rebuild`(重建)、`--profile-show`(显示)、`--profile-set k=v ...`、`--profile-import PATH`。

## 飞轮:晋升 / 降级 / 淘汰(M3 ③)

- 模块:`flywheel.py`;规则默认值见 `config.py`,可 `--config` / 环境变量覆盖。
- 默认规则(窗口 `flywheel_window_days=30`):
  - **晋升**:窗口内 `up/star` 数 ≥ `flywheel_promote_min_positive`(默认 2)且 `down` < `flywheel_negative_eliminate`
    (默认 2) → `watchlist.add(source=flywheel, note=flywheel:promote ...)`,写 `watchlist_events(added)`。
  - **淘汰**:关注池 active 项目窗口内 `down` ≥ `flywheel_negative_eliminate`(默认 2) → 移出激活(保留行/历史/备注),
    写 `watchlist_events(removed, detail=flywheel:eliminate ...)` 与 `flywheel_events(eliminate)`。
  - **降级**:关注池 active 项目窗口内零互动且距最近互动(标签日期或加入日期)≥ `flywheel_idle_days`(默认 14 天)
    → 移出激活并标注 `[flywheel demote ...]`,写 `flywheel_events(demote)`。
  - **探索预算**:每次淘汰/降级下调 1,受 `[min,max]` 约束;记录在画像 `budget_history`。
- 幂等与审计:重复运行不重复晋升/淘汰/写事件;watchlist 行不删除(active=0 + `removed_at` + note 标记);
  事件表 `watchlist_events` / `flywheel_events` 保留完整历史;dry-run 不写任何表。
- 触发:显式 `--flywheel` / `--flywheel-dry-run`;调度 daily 任务后触发飞轮,weekly 任务后触发飞轮(同批幂等防重)。
- CLI 示例:
  ```bash
  python main.py --flywheel-dry-run --date 2026-12-21 --db data/trend_agent.db
  python main.py --flywheel --date 2026-12-21 --db data/trend_agent.db
  ```

## 离线校准:权重 + few-shot(M3 ④)

- 模块:`calibration.py`;写入 `profiles` 表 key=`calibration`(状态、版本、样本数、基线/校准权重、few-shot ids、时间、启用状态)。
- **显式基线(始终保留)**:trend `growth 0.45 / adoption_growth 0.45 / community 0.10`;
  quality `trend 0.30 / substance 0.30 / growth 0.20 / problem 0.10 / lifecycle 0.10`。
- 样本足够条件:`labels` 总数 ≥ `calibration_min_samples`(默认 8)且正向 ≥2、负向 ≥1。
  - 不足/无标签 → `status=pending`,`calibrated=None`,`few_shot=[]`,保持 v5 基线,`--calibrate-enable` 返回 rc=2。
  - 足够 → `status=ready`,产出可解释校准权重:
    `raw = baseline + 0.05 * (维度区分度 - 均值)`(区分度=正负样本均值差/5),单维下限 0.05 后归一化;
    trend 权重基于 `scores` 组件,quality 权重基于 `llm_judgments` 强模型 rubric 分数;某类样本缺失则该组保留基线。
  - few-shot 仅取已标注正向样本(最近优先、同 repo 去重,最多 `calibration_fewshot_max=3`),记录 `label_id`/`source`;
    若参考强判来自 mock/fixture 会在示例中标记 `mock参考,非真实LLM`。
- **默认不启用**:`--calibrate` 产出 ready 但 `enabled=False`;必须 `--calibrate-enable` 才生效;`--calibrate-disable` 回退基线。
  重新校准若版本变化会自动回到未启用(需再次显式启用)。
- 启用后:
  - 强模型 prompt 使用校准 quality 权重公式,并在独立示例区
    `【示例(来自已标注反馈; 独立示例区,仅作标定参考,不是当前评估对象)】` 注入 few-shot;
  - `prompt_version = v5-rubric-1+cal.<version>`,缓存 key 额外包含 `calibration_version`,
    旧 prompt 缓存不会冒充新结果;回退基线可复用旧基线缓存;
  - 校验 `quality_score` 使用校准权重;
  - `scoring.trend_score(..., weights=...)` 在明确启用时使用校准 trend 权重;
  - daily/离线报告同时给出 `baseline_version` 与 `active_version`(基线/校准权重都列出),避免小样本过拟合当默认。

## 调度(①,M3 ⑤)

- 模块:`scheduler.py`(独立 CLI,也可用 `main.py --scheduler-*` 等价入口)。
- 默认:每日任务 `scheduler_daily_time=09:00`;每周日任务 `scheduler_weekly_day=sun` + `scheduler_weekly_time=10:00`
  (本地时间,可用 `--config` / 环境变量覆盖)。
- 本机已注册 Windows 任务 `TrendAgent-Daily`(每天 09:00)与 `TrendAgent-Weekly`(每周日 10:00),
  动作:`python scheduler.py --run-due --config llm_providers.json`;当前以用户 Interactive 身份运行(需登录)。
- 任务内容:
  - `daily`(每日):按模式执行每日抓取/评分与 daily 报告;随后触发 `flywheel`。
    - `cfg.offline`(或 `scheduler.py --offline`):明确标记的 offline fixture + mock LLM 全链路(需文件 DB);
    - 有 `GH_TOKEN`:真实抓取路径;抓取落库后自动生成 v5 daily(无 LLM key 时记 `llm_status=unavailable`),
      scheduler detail 记录 daily 统计/llm_status;
    - 无 `GH_TOKEN`:优雅降级为 `degraded_no_token`(不联网/不伪造;仅基于 DB 已有 scores 生成 daily)或
      `degraded_no_token_no_data`(当日无数据则不写 daily);无 `LLM_API_KEY` 时由 daily 记 `llm_status=unavailable`。
  - `weekly`(每周日):生成 weekly 周报;随后触发 `flywheel` + `calibrate`(校准不自动启用)。
- 幂等/防重:状态存 `profiles` 表 `scheduler:last_daily`(date)/`scheduler:last_weekly`(week);
  同日/同周重复调用直接 `skipped(already_ran:...)`;同批 daily+weekly 同时到期时飞轮只执行一次。
- 日志与审计:每次任务写 `runs` 表(`mode=scheduler:<task>`,status, summary)与 `logs/scheduler.log`。
- 用法:
  ```bash
  # 查看状态/是否 due
  python scheduler.py --status --db data/trend_agent.db
  # 一次性:仅执行到期任务(供任务计划程序调用)
  python scheduler.py --run-due --db data/trend_agent.db
  # 一次性:立即执行(忽略 due;--task 可限定 daily/weekly/flywheel/calibrate)
  python scheduler.py --run-now --task flywheel --task calibrate --db data/trend_agent.db
  # 假时钟(测试/补跑)
  python scheduler.py --run-due --now 2026-12-21T09:05:00 --db logs/test.db
  # 轮询模式(真实运行;离线测试不等待)
  python scheduler.py --loop --interval 60 --db data/trend_agent.db
  ```

### Windows 任务计划程序

仓库提供 `windows_scheduler_register.ps1`(使用 `Register-ScheduledTask`;默认带 `--config llm_providers.json`):

```powershell
# 先 DryRun 查看将执行的命令(不创建任务)
powershell -ExecutionPolicy Bypass -File .\windows_scheduler_register.ps1 -DryRun
# 注册/更新 TrendAgent-Daily / TrendAgent-Weekly 两个任务
powershell -ExecutionPolicy Bypass -File .\windows_scheduler_register.ps1
```

等价的复制命令(按需修改路径/时间):

```bat
schtasks /Create /F /SC DAILY /ST 09:00 /TN "TrendAgent-Daily" ^
  /TR "cmd /c cd /d C:\Users\32787\github-trend-agent && python scheduler.py --run-due --config llm_providers.json >> logs\scheduler_task.log 2>&1"
schtasks /Create /F /SC WEEKLY /D SUN /ST 10:00 /TN "TrendAgent-Weekly" ^
  /TR "cmd /c cd /d C:\Users\32787\github-trend-agent && python scheduler.py --run-due --config llm_providers.json >> logs\scheduler_task.log 2>&1"
```

- 删除任务:`schtasks /Delete /TN "TrendAgent-Daily" /F`、`schtasks /Delete /TN "TrendAgent-Weekly" /F`。
- 当前用户 Interactive 任务只在登录时运行;无人值守需另行配置凭据(S4U/密码)。
- 未配置 `GH_TOKEN` / LLM key 时调度路径会优雅降级并如实记录到 `runs` 与日志,不会伪造数据。

## daily(v5 四栏)与 weekly

- **daily**(P0 路由):`daily_report.py`。**四栏由 `trend_score` 名次驱动,gate 退场为每项旁注标签**:
  新热点 = 热度前 5;值得关注 = 接下来 3 个(LLM 深判 `quality_score`/verdict,画像存在时叠加少量 `profile_boost`;
  LLM 不可用时回退 `trend_score`);观察中 = 长尾注入探索池后轮转抽取(默认 2,配额受画像探索预算上限约束);
  关注池变化(`added/removed/changed`)。候选不足时标注 `shortfall`;报告文件 `daily-<date>.md/.json`;同日幂等复用。
  - 只消费 DB 中已有 `scores` / `repos.gate_result`(仅标签) / LLM 结果;forks/stars 不作为 gate 输入。
  - 落库:`picks`(channel=`unknown|pass|explore`,**channel 名为历史遗留,不再对应 gate 路由**)、`daily_reports`。
- **weekly**:`weekly.py`。完整 top10 + 确定性主题 + 动量(真实快照差值 `snapshot`,缺上周快照标 `proxy`);
  落库 `weekly_reports`,文件 `weekly-<YYYY-Www>.md/.json`,同周幂等复用。
- **探索池**:`explore.py`。P0 起由长尾(热度排名之外)注入 + 显式 seed;轮转不重复,耗尽进入下一周期;重复注入幂等;
  画像存在时 `draw(..., pref_fn=...)` 仅按偏好排序优先抽取,不改变轮转/耗尽语义。
- **关注池**:`watchlist.py` + `watchlist_events`/`watchlist_snapshots`;daily 展示当日变化。

## M3 配置默认值(`config.py`,可 `--config` JSON / 环境变量覆盖)

| 配置项 | 默认 | 说明 |
|---|---|---|
| `explore_budget_default` | 2 | 画像探索预算基线 |
| `flywheel_window_days` | 30 | 飞轮反馈统计窗口(天) |
| `flywheel_promote_min_positive` | 2 | 晋升所需窗口内 up/star 数 |
| `flywheel_negative_eliminate` | 2 | 淘汰所需窗口内 down 数 |
| `flywheel_idle_days` | 14 | 零互动降级天数阈值 |
| `flywheel_explore_budget_min` / `max` | 1 / 3 | 探索预算下限/上限 |
| `calibration_min_samples` | 8 | 离线校准最少样本数 |
| `calibration_fewshot_max` | 3 | few-shot 示例上限 |
| `scheduler_daily_time` | `09:00` | 每日任务时间(HH:MM) |
| `scheduler_weekly_day` / `scheduler_weekly_time` | `sun` / `10:00` | 每周任务星期/时间 |
| `scheduler_log_path` | `logs/scheduler.log` | 调度日志 |
| `scheduler_poll_seconds` | 60 | `--loop` 轮询间隔 |

## 模块

- `storage.py`:SQLite schema v3(`repos/snapshots/scores/picks/labels/market_signal_table/profiles/runs` +
  `llm_cache/llm_judgments/explore_pool/explore_state/watchlist/watchlist_events/watchlist_snapshots/daily_reports/weekly_reports` +
  `flywheel_events`),幂等迁移,参数化 SQL。
- `buckets.py` / `tiers.py` / `tier2.py` / `adapters.py` / `metrics.py` / `scoring.py` / `gate.py` / `anchors.py`。
- `llm.py`:两级 LLM 评判、prompt(基线/校准权重 + few-shot 示例区)、严格校验、provider、DB 缓存。
- `explore.py` / `watchlist.py`:探索池轮转与最小关注池。
- `daily_report.py` / `weekly.py`:daily 四栏与 weekly 周报。
- `feedback.py`:反馈/标签采集与批量导入(JSON/CSV)、校验、去重。
- `profile.py`:可解释用户画像推导/持久化与排序 boost。
- `flywheel.py`:晋升/降级/淘汰 + 探索预算调整 + 审计事件 + dry-run。
- `calibration.py`:离线校准权重/few-shot、启用/回退、缓存版本。
- `scheduler.py`:每日/每周调度、due/幂等/日志/降级、`--run-now`/`--run-due`/`--loop`。
- `windows_scheduler_register.ps1`:Windows 任务计划注册脚本(Register-ScheduledTask,默认带 llm 配置)。
- `doctor.py`:就绪检查(凭据/数据源/DB/调度;不打印密钥)。
- `review.py`:交互式人工复核(写 labels,source=manual_review)。
- `llm_providers.json` / `llm_providers.example.json`:LLM 底座当前/示例配置。
- `offline.py` + `offline_fixtures.py`:离线端到端(`--offline`)与 M3 最终离线闭环(`--offline-m3`)。
- `main.py`:CLI 编排与旧 API 兼容包装。

## gate 与 adoption 口径

- `gate` 只用 demand + 生产采用,**forks/stars 是热度,绝不参与路由**(输出 `·forks>=5` 仅展示);
  **画像/校准/飞轮也绝不参与 gate**。
- demand:`market_signal_table` 语言级 `level`(按 GitHub `language` 原样匹配)。`rising/neutral`→`pass`;
  `declining` 无采用→`fail`;栈缺失或 `updated_at` 过期(>30d)→`unknown`。
- adoption:`dependents ≥ adoption_min_dependents` 或 `downloads ≥ adoption_min_downloads` → `pass`。
  默认 1 / 1000。两条腿对新仓库(<90d)行为不同(2026-12-22 实测 30 个真实 trending 仓库):
  - dependents(GitHub "Used by" 口径)新仓库≈0,分布 0/1-9/≥10 = 27/3/0,原阈值 10 不可达,已下调为 1
    ("至少一个真实依赖方");该腿对新仓库基本失效。
  - downloads(release asset 下载求和)独立且活跃,呈双峰分布(实测 40 个:0 有 16 / 1-999 有 2 /
    1000-9999 有 1 / ≥10000 有 21),阈值 1000 落在两峰空档、与 10000 几乎等价,保持 1000;
    仅对发布二进制 release 的仓库有意义,且与 stars 一样可能被刷量污染。
  因此 gate 对新增仓库的 adoption 主要靠 downloads 腿,declining 的救生亦然。
- adoption 数据源:`adapters.py` 用 GitHub dependents 页 HTML(`GH_TOKEN`,`source=github_html`,approximate);
  GitHub 没有公开 REST 给出 dependents 数量,故为近似值。原 libraries.io 适配器已于 2025 年移除(服务被
  Sonar/Tidelift 收购后关停);权威替代(deps.dev / ecosyste.ms)按包名索引,需 repo→包名 映射,留待接入。
  解析失败返回 None,不伪造 0。
- 缺失数据为 `None`(不伪造 0),`None` 不满足 adoption 门槛。

## trend_score 缺失/边界口径

- `growth`:有 30d 快照时 `0.6·pct(v30)+0.4·pct(a)`;无 30d 快照用「星/龄」冷启动代理,`is_proxy=True`。
- `adoption_growth`:缺失回落 `download_growth_rate`;再缺固定 0.3。
- `community`:子项缺失按 0.0 保守贡献;响应时长归一化 `min(hours/168,1)`。
- `pulse`:缺失不惩罚;`pulse>0.5→×0.7`,`pulse>0.7→×0.5`(严格大于)。
- 分位数只在 7×4 桶内计算;桶内 `n=1` 取 0.5;真实历史组与代理组分开计算。
- 基线权重 `0.45/0.45/0.10`;校准权重仅在 `--calibrate-enable` 后使用,且报告同时列出基线/校准。

## 离线闭环 `--offline-m3`

`python main.py --offline-m3 --db logs/offline_m3.db --report-dir logs/reports_m3` 验证:
fixture → 评分 → mock LLM → day0 daily/weekly → 反馈 fixture(`source=offline_fixture`,13 条)
→ 画像 → 飞轮(3 晋升 + 1 淘汰 + 探索预算 2→1) → 校准(ready,显式启用) → day1 下一轮
(校准权重 + few-shot prompt + 新缓存版本 + 画像 boost/探索配额 1)。
产出 `logs/reports_m3/m3-offline-summary.json`,含 `markers` 明确标记 `data_source/feedback_source=offline_fixture`、
`llm=mock`、`real_external_calls=0`。

## 数据真实性：从 fixture 到真实数据

离线闭环(`--offline-m3`)用 fixture + mock LLM 跑通全链路,但要让 gate / 画像 / 飞轮 / 校准「真实」,还需补三类真实数据(①②③ 分别对应三条腿):

### ① 锚定信号(demand)—— 当前是手写 seed

gate 的 demand 来自 `market_signal_table`(语言级 rising/neutral/declining),当前用 `market_signal_seed.json` 手写 7 栈。

- **短期(手维护)**:每周人工更新一次。依据:招聘网站(Boss/拉勾/猎聘)按语言搜「岗位数」的相对变化、技术社区讨论热度。
  ```bash
  python main.py --set-signal Rust --level rising  --source 手维护 --updated-at 2026-12-29
  python main.py --set-signal PHP  --level declining --source 手维护 --updated-at 2026-12-29
  python main.py --show-market   # 查看当前信号表
  ```
  > `updated_at` 必须落在近 30 天内,否则 gate 会判该栈 `unknown`(信号过期)。

  > ⚠️ **seed 覆盖率 ≠ 项目质量**:语言不在 seed 里的项目(Zig、Elixir… 默认不在 7 栈中)同样会落
  > `unknown`。也就是说「unknown 冒头」里有一部分是**覆盖率缺口**,不等于「真新」。
  > daily 输出与报告 JSON 会用 `unknown_breakdown` 区分两种来源:
  > `coverage_gap`(语言不在 seed)+ `languages`(未知语言分布)与 `stale_signal`(信号过期);
  > 看 unknown 时先看这个拆解,再决定是否用 `--set-signal` 扩 seed,别把未覆盖当「新」。

- **长期(自动化)**:接真实招聘数据源。`anchors.py` 已预留 `AnchorSource` 接口(`enabled`/`fetch`),拿到招聘 API key 后写一个 adapter 即可。目前**无免费/稳定/合规的公开 JD 提及 API**(尤其对中国就业市场),这是 gate 的上限所在,不在此伪造。

### ② 用户反馈 —— 代码已就绪,缺的是「你真的用起来」

画像/飞轮/校准只吃 `labels` 表。攒真实反馈的三条途径(`source` 均如实落库):

1. **Web 按钮**:前端仪表盘每个熟悉项有 👍⭐👎,点击即写 `source=web`。
2. **交互复核**:跑完真实扫描后逐条打标,
   ```bash
   python main.py --review --config llm_providers.json --db data/trend_agent.db --date 2026-12-22
   # 输入 up / down / star / s(跳过) / q(退出),写 source=manual_review
   ```
3. **批量导入**:`python main.py --import-feedback logs/feedback.json --source manual`(JSON/CSV)。

攒够样本(默认 ≥8 条且正负都有)后:
```bash
python main.py --calibrate          # 产出校准权重(status=ready)
python main.py --calibrate-enable   # 显式启用(默认不自动启用,避免小样本过拟合)
```
飞轮则在 30 天窗口内自动根据 up/star 晋升、down 淘汰关注池项目。

### ③ 生产采用(adoption)—— 已完成一轮实测校准

dependents 与 downloads 两条腿的口径与阈值已在「gate 与 adoption 口径」一节重校(2026-12-22 实测)。仍缺的只是「权威 dependents 计数」(需 repo→包名 映射,见上文)。

## 边界与未验证项

- 已做真实 LLM 验证(2026-12-21,DeepSeek)与真实 GitHub token 抓取:token 路径(Tier1 GraphQL 4/4)已验证;
  真实路径 scores/gate 持久化、scheduler token 分支 daily、LLM 底座、`--doctor`、`--review`、Windows 定时任务已补齐。
- 仍缺:真实 JD 提及数据源;权威 adoption 数据源(现仅有 `github_html` 近似,权威计数待接 deps.dev / ecosyste.ms);
  真实用户反馈/人工复核样本(labels 目前仍是 fixture);长期无人值守调度(Scheduled Task 以当前用户 Interactive 运行,需登录)。
- 画像/校准基于本地少量 labels(离线闭环为 fixture),**不是真实大样本画像**,校准权重可能过拟合,默认不启用。
- Windows 定时任务由 `windows_scheduler_register.ps1` 注册(本机 2026-12-21 已注册 Daily/Weekly)。
