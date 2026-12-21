# GitHub 趋势 Agent — 迭代报告 #1

- 日期:2026-12-21
- 本轮目标:验证 MVP 核心问题「unknown 能否冒头」,落地骨架 + 实测
- 协作约定:每轮迭代都出这样一份「好的点 + 问题」报告

---

## 一、好的点

### 架构
1. **⓪ 两阶段(发现 / 筛选正交)是本轮最关键的正确决策。** 把「热度(trend_score)」和「就业价值(employability gate)」拆成两条轨,根除了此前「用成熟度指标筛新项目」的自指矛盾——新项目靠热度冒头,就业价值只做下限过滤。
2. **三级预算把 Tier0(Search)当脆弱依赖单独对待,被实测验证。** 实测显示卡死的是 Search(10/min),不是 core(60/hr)。「最便宜的第一级恰好是最脆的一级」,这个警惕是对的。
3. **DB 读写边补全。** 去重、读昨日快照、写今日快照三条边画清,「增速依赖快照」这个前置关系不再被当成事后产物。

### 实现
4. **骨架诚实。** README 明确列出 fidelity 缺口(星/龄代替真增速、forks 代替 dependents、GraphQL 省略),不假装生产就绪。
5. **纯标准库零依赖、单文件可读**,mock 与真实两条路径分离清晰。

### 洞察
6. **「unknown 是技术栈级而非项目级」被 mock 印证。** zig-crypto 落 unknown 是因为 Zig 整栈无就业数据;rust/ts 新项目走 pass 是因为栈有数据。这个区分只有实测能出,画图给不了。

---

## 二、问题

### 已修
1. **gate 的 demand / adoption 混淆。** 原 `adopted = forks>=5` 会把「需求未知但热门」的全新语言抬进 `pass`——正在爆发的 Zig 项目 forks 必然 ≥5,于是被错标「有就业信号」,正好躲开 unknown 栏。已解耦:路由只看 demand,forks 降级为展示字段(`·adopted` 标记)。合成行(Zig + 42 forks)验证通过。

### 未决 / 环境阻塞
2. **无 token 死路(环境阻塞)。** 未认证 Search 10/min 按公网 IP 计(125.91.237.60),本机 Claude Code / Trae / Coze / Grok 等工具共享抢额度,Python 每次进来 `X-RateLimit-Remaining: 0`,4 次重试全 403。→ token 非可选。
3. **锚定源质量 = gate 的上限(未解决)。** `market_signal_seed.json` 是手写 7 栈;真实 JD / 采用数据源仍未接,libraries.io / HN hiring 对中国就业市场锚不住。gate 的好坏被这个上限卡死。
4. **增速是「星/龄」冷启动代理,非真 Δstars。** 当前 trend_score 最大的 fidelity 缺口,会系统性高估年轻小项目(尚无昨日快照可用)。
5. **年龄桶与搜索窗口的边界未验证。** 桶=(语言, 年龄),但 `created:>=90d` 窗口内 `>=180d` 的老项目会与 young 项目同台,真实分布对 young 项目是否友好未知。
6. **mock 样本仅 5 个,说明不了分布。** 真实 unknown 命中率(可能全是、可能一个没有)仍是开放问题,正是下一轮要回答的。

---

## 三、结论与下一步

- 真实 unknown 分布**必须 token**;token 走环境变量(不进聊天),只读 scope、用完吊销。
- 拿到真实数据后:校准阈值(TOP_N / GATE_MIN_FORKS / 搜索窗口)、校准桶定义、按分布决定锚定表是否扩。
- 下一轮报告按同一格式(好的点 + 问题)续写。

---

# GitHub 趋势 Agent — 迭代报告 #2

- 日期:2026-12-21
- 本轮目标:对照 v5 做只读审计,修复 A 类实现 bug 并补离线测试,执行一次真实运行,续写文档
- 基线:`git` 仓库初始化,迭代 #1 源文件作为 baseline commit(内容未改);`.gitignore` 忽略 `__pycache__/`、`*.pyc`、`.env`、`run.log`、`logs/`

---

## 一、好的点

1. **审计确认核心正交性成立。** `gate` 只用 demand(forks/stars 不参与路由);三态路由与 v5 字面一致:rising/neutral→pass、declining→fail、栈缺失或信号过期(>30d)→unknown。
2. **seed 语言级键未被错误合并。** gate 用 GitHub `language` 原样匹配 seed 键;语言桶(JS/TS、JVM 等)只用于 `trend_score`。测试锁定:PHP→fail、Zig→unknown、JavaScript→unknown(JS/TS 同桶但无语言级键)、C→unknown、TypeScript/C++→pass。
3. **A 类问题全部落盘修复并有离线回归测试(14 条,纯 mock、不联网)。** 包括 gate 的 `now` 可注入、过期展示口径统一、403/429 限流快速失败并带 `remaining/reset` 信息、5xx 重试、404 明确报错、tier1 遇 core 限流中止循环、运行前 `/rate_limit` 预检、`--top-n` 控额度。
4. **真实链路连通性得到验证(非限流)。** `/rate_limit` 预检与真实运行均为 HTTP 200,未再出现 REPORT #1 的 403 崩溃;失败路径可观测、可退出。
5. **保持纯标准库、零第三方依赖;每个阶段独立 commit。**

---

## 二、问题

### 2.1 审计分类结果(main.py vs v5)

#### A 类:明确的实现 bug(与 v5 字面冲突,已修复)

| 编号 | 问题 | v5 依据 | 处理 |
|---|---|---|---|
| A1 | `gate` 用 `datetime.now()` 而非传入的 `now`,过期判定不可注入;`daily` 展示的 `demand` 未做过期降级(过期后路由 unknown 但显示旧 level),两处口径不一致 | §3 gate「updated_at 过期(>30d) → unknown」 | 抽出 `effective_demand(lang, market, now)`,`gate(row, market, now=None)` 向后兼容,`daily` 复用同一函数 |
| A2 | GitHub 请求层无 403/429 限流识别、无 5xx 重试、无清晰错误提示;`tier0_search` 遇 403 直接抛裸 `HTTPError` 崩溃;`tier1_meta` 的 403 被当普通 skip 继续空转,404 与限流不区分;运行前无额度预检 | §2 三级预算 / §7 限流阻塞 | 新增 `GhError` + `gh_get` 限流头解析、5xx 重试、404 明确报错;tier1 遇限流立即中止循环;真实运行前调用 `/rate_limit` 预检;新增 `--top-n` 控额度 |
| A3 | T0 查询只排除 fork,未排除 v5 明确要求排除的 awesome/interview | §2「排除 awesome/interview/fork」 | 改为客户端过滤 `fork`、`awesome`、`interview`(避免搜索限定符语法差异导致空结果);并打印每条查询的 `total_count` 便于诊断 |
| A4 | 语言桶标签 `C/C++` 与 v5 的 `C/C++/系统` 不一致(仅命名) | §3 分桶 | 标签改为 `C/C++/系统` |
| A5 | README 把 forks 描述为生产采用代理(`MPV 用 forks 代理`),与 v5「forks 是热度、绝不进 gate」及代码实际行为不符 | §3 核心正交性 | README 已改为「forks 仅展示、不是 adoption、不进 gate」;代码常量改名 `FORKS_DISPLAY_MIN`,输出标记改为 `·forks>=5` |

已核对**不是** A 类的点:
- gate 只用 demand,forks 不参与路由;三态语义正确(有测试覆盖)。
- seed 键按语言级原样匹配,未与语言桶合并;PHP→fail、Zig→unknown 成立(有测试覆盖)。

#### B 类:REPORT #1 已记录的 MVP fidelity 缺口

| 编号 | 缺口 | 现状 |
|---|---|---|
| B1 | trend_score 仅实现「桶内分位数」 | 实际只有 `pct = 桶内 stars/age 分位数`(增速冷启动代理);v5 的 `0.45·growth + 0.45·adoption_growth + 0.10·community` 加权、`growth=0.6·pct(v30)+0.4·pct(a)`、`adoption_growth`(缺失回退 0.3)、`community`(contributors/issue_close/响应时长)、`pulse_penalty` 均未实现 |
| B2 | 生产采用(dependents/downloads)未接入 | 无数据源;`FORKS_DISPLAY_MIN` 只用于展示,不进 gate;gate 缺少「adoption ≥ 门槛」分支 |
| B3 | Tier1 是逐 repo REST,不是 GraphQL 批量;无 DB 去重/昨日快照 | 本轮不接 |
| B4 | LLM rubric、飞轮、周报、探索池未实现 | 不在「验证 unknown 冒头」最小路径上 |
| B5 | mock 仅 5 个样本 | 分布问题留给真实运行 |
| B6 | 年龄桶 90–180d / ≥180d 与 T0 窗口不自洽(同时见 C2) | 本轮只记录,不改窗口 |
| B7 | 锚定源仅 7 条手写种子 | seed 无 JavaScript/C/Kotlin/Scala 等键,这些语言一律按「栈缺失」→ unknown(保守,不与同桶其他语言合并) |
| B8 | T0 仅 3 条查询(base + Rust + TypeScript),每条 per_page=30;v5 要求 top30 每语言桶 ≥2 未实现 | 覆盖不全,受 search 10/min 额度约束 |

#### C 类:v5 未定义清楚的口径(按最保守、字面一致处理)

1. **adoption 门槛数值与口径未定义**:v5 只说「绝对 dependents / downloads ≥ 门槛」,没给阈值、单位、数据源。本轮不猜阈值、不把 forks 当 adoption,gate 不实现 adoption 分支。
2. **年龄窗口自相矛盾**:v5 §2 写 `created≤90d`,§7 写「`created:>=90d` 窗口内 `>=180d` 老项目与 young 同台」。GitHub 语法 `created:>=YYYY-MM-DD(90 天前)` 表示创建于最近 90 天内,年龄 ≤90d;因此真实 T0 只会落入 `0-30d`/`30-90d`,**`90-180d`/`>=180d` 两桶在真实链路中不可达**(REPORT #1 第 5 条的担心方向写反了)。本轮保留 v5 字面窗口 `created:>={d90}`,只修正文档。
3. **trend_score 缺项回退不完整**:v5 给了 `adoption_growth` 缺失→0.3,但没定义 `community` 缺 contributors/响应时长时怎么回退、响应时长如何归一化、pulse 在无昨日快照时如何处理。本轮不发明公式。
4. **同桶语言是否共享市场信号未定义**:JS/TS 同桶、JVM 同桶,但 seed 是语言级键。按任务要求不合并;JavaScript 无键→unknown,TypeScript→pass;C 无键→unknown,C++→pass。
5. **语言键大小写/别名归一化未定义**:按 GitHub `language` 字段原样精确匹配 seed 键。
6. **年龄桶边界开闭未定义**:实现取 `age≤30→0-30d, ≤90→30-90d, ≤180→90-180d, 否则≥180d`。
7. **`updated_at` 仅日期无时区**:按 00:00 UTC 解析,`(now - updated).days > 30` 判过期。
8. **declining + adoption 组合**:v5 逻辑上 declining 且无采用→fail,有采用→pass;因门槛未定义,本轮无采用数据,declining 一律 fail。

### 2.2 真实运行记录

- **日期**:2026-12-21(UTC 约 11:26)
- **限流预检**(匿名,`GET https://api.github.com/rate_limit`,HTTP 200):
  - `core`: 58/60 remaining,reset `1797853602`
  - `search`: 10/10 remaining,reset `1797852377`
  - `graphql`: 0/0(无 token 不可用)
  - 结论:额度充足,满足运行条件
- **运行命令**:
  ```bash
  mkdir -p logs && python main.py --top-n 20 > logs/real_run_2026-12-21.log 2>&1
  ```
- **日志位置**:`logs/real_run_2026-12-21.log`(已在 `.gitignore`,未提交)
- **运行输出摘要**:
  ```text
  限流预检: search remaining=10/10 reset=1797852383 | core remaining=58/60 reset=1797853602 | auth=anonymous
  T0 候选: 0 个,取前 20 个拉取元数据
  统计: unknown=0 pass=0 fail=0
  结论: unknown 为空 ✗ → gate/阈值/锚定源需校准
  ```
  - 退出码 0;未出现 403;没有伪造任何数据。
- **失败/异常原因说明**:链路本身连通、预检与请求未触发限流,但 **T0 的 3 条 Search 查询合计返回 0 条候选**,因此未进入 Tier1/gate 分布统计,unknown/pass/fail 均为 0,不能据此判断真实 unknown 分布。当时未打印逐条 `total_count`;可能原因:(a) 查询限定符 `is:fork:false` / `-awesome -interview` 被 GitHub Search 当作字面词匹配导致 0 命中;(b) `created:>=90d` + `pushed:>=7d` + `stars:>=200` 组合在无 token 结果集下过窄。因任务约束「真实网络运行最多一次」,本轮未重跑;已把 fork/awesome/interview 改为客户端过滤并补 `total_count` 日志,供下一轮验证。

### 2.3 与 v5 的剩余差距

- **adoption(生产采用)**:`dependents/downloads` 未接入,门槛未定义;gate 缺「adoption ≥ 门槛 → pass(含 declining)」分支;forks 仅展示,不再充当 adoption 代理。
- **growth fidelity**:`trend_score` 仅实现星/龄的桶内分位数;缺真 `v30/a`(昨日快照)、`pulse_penalty`、`adoption_growth`(含 0.3 回退)、`community`、`0.45/0.45/0.10` 加权。
- **桶边界**:`created:>={90d}` 只覆盖年龄 ≤90d,`90-180d`/`>=180d` 两桶真实链路不可达;桶内样本量可能为 1,`pct` 退化为 1.0;每桶 ≥2 配额未实现;搜索只覆盖 base/Rust/TypeScript。
- **锚定源**:仅 7 条手写种子(无 JavaScript/C/Kotlin/Scala 等键),无真实 JD 频率与采用数据源;gate 上限受此限制。
- **其他**:Tier1 非 GraphQL 批量、无 DB 去重/昨日快照、无 LLM rubric、无飞轮/周报/探索池;真实 unknown 分布仍未测出。

---

## 三、下一步建议

1. **重跑真实 T0 诊断**:用当前版本(客户端过滤 + 逐查询 `total_count`)在额度充足时运行一次;若仍为 0,逐步放宽 `stars`/`pushed`/`created` 或去掉单条查询定位是哪一项过窄。
2. **补 adoption**:接入 dependents/downloads 数据源并明确门槛,把 adoption 纳入 gate(declining + adoption≥门槛 → pass);在此之前不要用 forks 代替。
3. **补真增速与 trend_score 子项**:落快照表算 `v30/a/pulse`,补齐 `adoption_growth`、`community` 与加权公式,并定义缺失回退。
4. **修桶边界**:与 v5 对齐年龄窗口(明确是 ≤90d 还是覆盖 90-180/≥180),避免 90-180d/≥180d 桶空置或 `pct` 退化。
5. **扩锚定源与语言键**:补齐 JS/C 等语言级信号,接真实 JD/采用源;实现每语言桶 ≥2 的 top30 配额。
6. **提升额度**:提供只读 token 走环境变量(不进文件/聊天),同时缓解 search 10/min 与 core 60/hr 限制。

---

# GitHub 趋势 Agent — 迭代报告 #3

- 日期:2026-12-21
- 本轮目标:用当前代码(客户端过滤 + 逐查询 `total_count`)执行真实 GitHub 诊断,拿到真实 unknown/pass/fail 分布
- 环境:匿名访问(`GH_TOKEN` 未设置,无 token 写入聊天或文件)

---

## 一、好的点

1. **修复后的 T0 查询真实有效。** 三条查询均返回非零 `total_count`,上一轮「0 候选」问题确认由旧搜索限定符导致,已消除。
2. **真实链路跑通 T0 → Tier1 → trend_score → gate → 每日输出。** 20 次 Tier1 元数据请求全部成功,未触发限流、无 skip、无异常,退出码 0。
3. **首次拿到真实分布:unknown 冒头。** `unknown=5 pass=15 fail=0`,主角栏出现 5 个无就业信号栈的新项目,验证了 MVP 的核心问题。

---

## 二、真实运行记录

- **限流预检**(匿名,HTTP 200):
  - `search`: 10/10 remaining,reset `1797852602`
  - `core`: 58/60 remaining,reset `1797853602`
  - `auth=anonymous`
- **运行命令**:
  ```bash
  python main.py --top-n 20
  ```
- **日志位置**:`logs/real_run_iter2_diag_2026-12-21.log`(已在 `.gitignore`,未提交)
- **T0 逐查询结果**:

| 查询 | total_count | 返回条数(got) |
|---|---|---|
| `created:>=2026-09-22 pushed:>=2026-12-14 stars:>=200` | 3470 | 30 |
| `created:>=2026-09-22 pushed:>=2026-12-14 stars:>=200 language:Rust` | 815 | 30 |
| `created:>=2026-09-22 pushed:>=2026-12-14 stars:>=200 language:TypeScript` | 372 | 30 |

- **T0 候选**:3 条查询共 90 条原始结果,经去重与客户端 fork/awesome/interview 过滤后 **75 个候选**;按 `--top-n 20` 取前 20 个进入 Tier1。
- **gate 分布**:`unknown=5 pass=15 fail=0`
  - unknown(主角,5):JavaScript×2、Dart、Kotlin、C#——均为 seed 中无语言级键的栈(符合 B7 预期:栈缺失→unknown)。
  - pass(配角,15):含 Rust、Python、C++ 等 seed 中有 `rising/neutral` 信号的栈。
  - fail(探索池,0):样本中未出现 `declining` 栈项目。
- **输出中展示的 Top 项**(按桶内 `pct`):
  - unknown:`Ebony-Vinyl/dsh-our-free-model`(JS, v=1155/d)、`ccch1mneyyy/dsh-Go`(Dart, v=1195/d)、`Droid-Deck/DroidDeck`(Kotlin, v=292/d)、`heydamir/unslop`(JS, v=624/d)、`KnifeLemon/Filee`(C#, v=465/d)
  - pass:`Niko1221/Strata`(C++/neutral)、`Gathin23/cleanyourtv`(Python/rising)、`storytold/craft-anything`(Rust/rising)
- **结论**:`unknown 冒头 ✓`;未发现新的限流/请求层阻塞,无需放宽任何查询限定符。

---

## 三、仍存在的阻塞 / 缺口

1. **锚定源仍是 7 条手写种子**:unknown 的 5 个项目全部来自 seed 缺键的语言(JS/Dart/Kotlin/C#),说明当前 unknown 很大程度由「seed 未覆盖」驱动;补齐锚定源后分布会变化,这是 gate 的最大上限。
2. **匿名额度仍是硬约束**:core 60/hr,本轮 20 次 Tier1 后剩余约 38;要扩大 `--top-n` 或做多次迭代仍需只读 token(走环境变量)。
3. **fail=0 样本不足**:当前 20 个候选未覆盖 `declining` 栈,无法验证 fail 路由的真实占比;扩大样本(更高 `--top-n` 或按语言查询)后才能校准。
4. **Tier1 覆盖偏差**:75 个候选中只取了按 stars 排序的前 20,且 T0 仅 3 条查询(base/Rust/TS),真实全量分布仍受查询覆盖与 `per_page=30` 限制。
5. **既有 fidelity 缺口未变**:星/龄代理非真增速、adoption(dependents/downloads)未接入、90-180d/≥180d 桶在 `created:>=90d` 窗口下不可达、Tier1 非 GraphQL 批量。

---

# GitHub 趋势 Agent — 迭代报告 #4(M2a:数据层 + 采集 + 完整 trend_score + adoption gate)

- 日期:2026-12-21
- 本轮目标:把 MVP 单文件推进到 v5 核心数据链路(存储/采集/评分/gate/锚定源/离线端到端)
- 环境:无 `GH_TOKEN`、无外部数据源密钥;未联网做真实运行,全部以 fixture/mock 验证
- 提交:按阶段独立 commit(存储 → 模块化/CLI → Tier0 → Tier1 → Tier2 → 评分 → gate → 锚定源 → 离线端到端/文档)

---

## 一、好的点

1. **数据链路完整落地且可离线复现。** SQLite(v5 全部核心表 + scores/runs)、Tier0 查询计划与桶配额、Tier1 GraphQL/REST、Tier2 深挖、v5 完整 `trend_score`、adoption gate、市场信号 DB 全部打通;`--offline` 用 fixture 一条命令跑通 T0→Tier1→Tier2→score→gate→输出/落库。
2. **缺失数据不伪造。** Tier2 缺失字段存 NULL/`None` 并列入 `missing`;未配置 libraries.io 时 dependents 明确标记 `unavailable`;锚定源默认不启用任何外部源;输出与 DB 都能看出哪些是代理/缺失。
3. **正交性保持。** forks/stars 只进 `trend_score`,gate 只认 demand + 生产采用(dependents/downloads);测试覆盖 rising/neutral、declining±adoption、未知栈、过期信号、阈值边界、forks 任意值不影响路由。
4. **口径显式化。** v5 未定义的边界(community 缺失回退、响应时长归一化、n=1 分位数、adoption 缺失 0.3、pulse 缺失不惩罚、年龄窗口可达性)全部给出保守定义并写入测试与 README。
5. **兼容性。** 原有 14 条测试原样保留并继续通过;`main.py` 旧函数名/补丁点(`gh_get`/`tier0_search`/`tier1_meta`/`gh_rate_limit`/`time.sleep`)保持可用;mock 默认内存 DB,不触碰生产库。

---

## 二、问题与取舍

### 2.1 已实现但需明确的决定

| 项 | 决定 | 理由 |
|---|---|---|
| 默认库 | `data/trend_agent.db`;`--db`/`TREND_AGENT_DB` 覆盖;`--mock` 未显式指定时用 `:memory:` | 避免测试/演示污染生产库;`data/` 已 gitignore |
| 默认窗口 | 保持 `created:>=90d`(不静默改);`--window-days` 可调 | 90–180d/≥180d 桶只有显式扩大窗口才可能有样本;默认下为空桶,不伪造 |
| Tier0 查询 | 9 条覆盖 7 语言桶;未认证预算 10/min、有 token 30;预检 `search.remaining` 不足时截断 | 满足每语言桶 ≥2 配额的数据来源;不突破匿名额度 |
| 桶配额 | 先每语言桶取 2(样本不足取现有并打印缺口),剩余按 stars 全局补齐 | 保证新语言桶不被高星桶淹没 |
| Tier1 | 有 token 走 GraphQL 批量(默认 20/批),无 token 走 REST 并保留 core 限流中止 | 无 token 时仍可匿名运行 |
| Tier2 预算 | 每 repo 5 次 REST 调用;无 token 时以 `core.remaining-1` 为预算,超出跳过并记录 | 匿名 core 60/hr 硬约束下不越界 |
| adoption 门槛 | 默认 `adoption_min_dependents=10`、`adoption_min_downloads=1000`;可经环境变量/`--config` JSON 覆盖 | **保守占位,待真实数据校准**;不用 forks 代替 |
| 未知栈 + adoption | 仍为 `unknown`(栈缺失/过期优先) | 按 v5 规则顺序字面实现 |
| 响应时长 | issue `closed_at - created_at` 中位数(小时),归一化 `min(hours/168,1)` | 不增加额外评论请求;口径写入 README,后续可换首响时长 |
| 分位数 | 只在 7×4 桶内;真实历史组与代理组分开;`n=1→0.5`;`n=0` 无分位数 | 避免单样本被抬成 1.0;不同量纲不混算 |
| community 缺失 | 子项缺失贡献 0.0(保守);全缺 → 0.0 | 明确、可测、不虚高 |
| adoption 缺失 | dependents 增速 → downloads 增速 → 固定 0.3(不参与分位数) | 按 v5 回退顺序 |
| 历史快照读取 | 取 `<= date-days` 的最近一条;adoption 增速优先 t-30,再退最近 prior | 容忍快照日期小缺口 |

### 2.2 仍未验证 / 阻塞 / 风险

1. **真实网络路径本轮未跑**(任务约束 + 无 token):新 9 查询计划、GraphQL 批量路径、Tier2 真实 REST 解析均只有 fixture/mock 证据;`gh_post` 的 403/429/5xx 行为复用 `gh_request_json`,但未对真实 GraphQL 端点验证。
2. **adoption 门槛未校准**:10 dependents / 1000 downloads 是占位值;真实 dependents 需 libraries.io(未配置 key,仅单测了注入 fixture 的解析与降级);downloads 仅汇总 `releases?per_page=100` 第一页 assets,可能低估。
3. **锚定源上限未解**:市场信号仍只有 7 条手写 seed;真实 JD/采用数据源未接入,`anchors.py` 仅留接口且默认不启用外部源;unknown 分布仍由 seed 缺键驱动。
4. **Tier2 分页与精度**:contributors/commits/issues/releases 均只取第一页(最多 100),大 repo 会低估;响应时长用关闭时长近似,不等于首次响应。
5. **Tier1/Tier2 样本覆盖**:默认 90d 窗口下 90-180d/≥180d 桶仍不可达;单桶样本量常 <2,分位数信息量有限。
6. **本轮未实现**(按要求留后续):LLM 评判、weekly、画像/飞轮、正式调度;`profiles/picks/labels` 表已预留,离线链路会写 picks/scores/runs。

---

## 三、验收证据

### 3.1 测试

```text
python -m unittest -v
Ran 92 tests ... OK
```

- 原有 `test_main.py` 14 条未改动、全部通过。
- 新增:存储(11)、CLI/配置(6)、Tier0/28 桶/配额(8)、Tier1 GraphQL/快照指标(11)、Tier2/适配器(12)、完整评分(11)、adoption gate(8)、锚定源(4)、离线端到端(3)等,全部纯 mock、不联网、只用临时 DB。

### 3.2 离线端到端输出摘要(`python main.py --offline --db <tmp>`)

```text
市场信号: 已从 seed 导入 7 条
T0 fixture: 原始 18 条(含 fork/awesome 与重复样本)
T0 fixture 过滤后候选: 15 个; 语言桶计数={'JS/TS': 2, 'Rust': 2, 'Go': 2, 'Python/ML': 2, 'JVM': 2, 'C/C++/系统': 2, '其他': 3}
T0 桶配额选择: 15 个; 每语言桶≥2 满足
Tier1 fixture: 成功 15 个(缺失 0 个)
Tier2 fixture: 15 个 repo; dependents 来源=['fixture', 'unavailable']; 缺失字段计数={...}
快照: 今日 15 条 + 历史快照; 有30d历史=8 冷启动代理=7
trend_score: 15 条(v5 完整公式; 代理标记=7 条)
...
统计: unknown=2 pass=12 fail=1
结论: unknown 冒头 ✓
注: 7 条使用冷启动代理(星/龄,无 30d 快照),非真实 Δstars 增速
落库(...): repos=15 snapshots=39 scores=15 picks=6 market_signals=7 runs=1
```

- gate 分支实证:`legacy/php-cms`(PHP declining + dependents=25)→ `pass` 且输出 `·adopted`;`legacy/php-blog`(PHP declining 无采用)→ `fail`;`new/zig-crypto`/`jvm/kotlin-svc`(seed 缺键)→ `unknown`。
- 评分实证:`new/rust-tool` pulse=0.8 → `pulse_penalty=0.5` 且 `is_proxy=0`;`rust/fast-parser` pulse=0.5 边界不惩罚;`web/ts-ui` Tier2 全缺 → `community=0.0`、`adoption_growth=0.3`、`is_proxy=1`。
- 幂等实证:同库重跑 repos/snapshots/scores/picks 数量不变,runs 追加。

### 3.3 仍待下一轮

1. 配置只读 `GH_TOKEN` 后跑一次真实诊断,验证 9 查询预算、GraphQL 批量与 Tier2 真实响应/限流行为。
2. 用真实分布校准 adoption 门槛、响应时长归一化与分位数小样本口径。
3. 接入可用的 dependents 数据源(环境变量配置)与更真实的 JD/采用锚定源,再观察 unknown 分布变化。
4. 在数据链路稳定后实现 LLM 评判、weekly、飞轮与调度。

---

# GitHub 趋势 Agent — 迭代报告 #5(M2b:两级 LLM 评判 + daily/weekly/探索池/最小关注池)

## 一、好的点

1. **两级 LLM 评判按 v5 落地且边界清晰。** `llm.py` 只对 `gate=pass` 执行 cheap verdict → strong rubric;`unknown` 是新面孔主角不做就业价值重判;`fail` 进探索池。cheap 决策规则明确:显式 `no` 跳过 strong(`skipped_cheap_no`),`strong_yes/weak_yes` 进入 strong,cheap 调用/校验失败保守直通 strong 并记录错误,不静默丢失也不编造。
2. **强模型 rubric 与校验严格。** 使用附录 A 完整 prompt,填 `full_name`/gate/市场信号/归一化元数据(分位数+pulse 标签,无原始 stars/forks)/README 节选;强制 `temperature=0`;严格 JSON 校验 5 维 0–5、verdict 枚举、quality_score 加权公式(容差 0.05)、evidence(claim/quote/SELF|DATA)、reason、unverified_flags;失败重试并把错误写入 `llm_judgments`/报告,不伪造分数。
3. **Provider 可插拔且诚实降级。** OpenAI-compatible Chat Completions 只从环境变量/配置读取 key/base/model,错误信息不泄露 key;无 key 时 `llm_status=unavailable`,不调用模型、不伪造 verdict/分数,熟悉项回退 `trend_score` 排序。mock provider 确定性输出并在 `tech_stack/reason/unverified_flags/llm_status` 明确标注 mock。
4. **缓存 key 完整、可失效。** `llm_cache` 表 key 含 README SHA + 最新 commit SHA + release 数 + prompt 版本(另含 full_name/stage/model);相同 key 复用强模型结果(`cached` 不再调用 provider),任一要素变化即失效重判;损坏缓存忽略重判。Tier2 增补 `readme_sha`/`latest_commit_sha`(缺失保持 None)。
5. **daily v5 四栏与幂等。** 新面孔(unknown 主角)/熟悉项(pass 配角,按 LLM quality/verdict 排序)/探索(fail 探索池)/关注池变化;配额可配置(默认 5/3/2,CLI/JSON/env 覆盖),候选不足取现有并标注 shortfall;picks 落 DB(channel=unknown|pass|explore/date/reason/verdict)并写 Markdown/JSON;同日重跑复用 `daily_reports`,不重复选择/写 picks/抽探索池;forks/stars 不参与 gate。
6. **探索池与最小关注池持久化。** 探索池只收纳 fail 或显式 seed 候选,每日轮转不重复直到耗尽后进入下一周期,重复注入幂等,支持 seed/重排与确定性随机,抽取排除当日 pass 项目;关注池提供 add/remove/list 与 CLI,daily 区分 added/removed/changed(与上一日快照比较)。
7. **weekly 周报落实「完整 top10 移入周报」。** 基于 DB snapshots/scores/picks 做周汇总;top10 完整输出;主题用确定性规则(语言桶/语言/topics 频次),LLM 主题摘要可选且缺失/异常回退;动量有上周快照时用真实 stars 差值(`snapshot`),缺失时标注 `proxy` 并给出代理 `trend_score`,不伪装真实差值。
8. **离线端到端闭环。** `--offline` 用 fixture + mock LLM 跑通到 daily/weekly,DB(`llm_cache/llm_judgments/explore_pool/watchlist/daily_reports/weekly_reports`)、报告文件、幂等重跑均验证;原 92 条测试保留并全部通过。

## 二、问题与取舍

| 项 | 决定 | 理由 |
|---|---|---|
| cheap 失败是否阻断 strong | 不阻断,保守直通并记录 `cheap_status` | 避免便宜模型故障导致 pass 候选全部丢失;同时可审计 |
| quality_score 容差 | 0.05 | 严格校验加权公式,允许浮点/极小舍入误差;偏差大即校验失败重试 |
| 缓存复用粒度 | 命中强模型 key 直接返回,不再跑 cheap | 满足「相同 key 复用上次强模型结果」;key 含 README/commit/release/prompt/model |
| daily 幂等 | 同日已存在报告直接复用 | 防止同日重复选择/写入/抽取探索池;离线重跑 picks 数不变 |
| 探索抽取顺序 | 默认按 seed_rank/full_name;传 seed 时确定性随机 | 支持显式重排,同时满足确定性随机测试 |
| weekly 幂等 | 同周复用 `weekly_reports` | 与 daily 一致,离线重跑不重复计算/落盘 |
| offline 关注池 fixture | 写入 `legacy/php-cms`,source=`offline_fixture`,note 注明非真实用户反馈 | 证明关注池链路落盘,同时不冒充真实用户反馈 |
| LLM 配置 | key 仅环境变量;base/model 可 env/config;不写文件/日志 | 安全约束;无 key 明确 unavailable |

### 仍未验证 / 阻塞 / 风险(如实标明)

1. **真实外部 LLM 调用未验证**:本轮无 `LLM_API_KEY`,未调用任何真实 LLM;OpenAI-compatible provider 仅通过 mock `urlopen` 验证请求构造(temperature=0/model/URL/鉴权头)与超时/HTTP 错误/非 JSON/越界分数降级;真实模型输出稳定性、成本与限流行为仍未知。
2. **mock LLM 不代表真实判断**:离线 daily/weekly 的 familiar 排序、verdict、quality_score 均来自确定性 mock,报告/JSON 已标 `llm_status=mock`、`provider=mock`、reason 含 mock 标记,不可用于真实决策。
3. **用户反馈/飞轮边界**:最小关注池仅提供持久化与 add/remove/list/daily 变化展示;未实现用户 👍👎 标签采集、完整画像、自动晋升/淘汰、离线校准权重与正式 scheduler(均留给 M3);offline fixture 的关注池来源如实标记 `offline_fixture`,不是真实用户反馈。
4. **周报主题/动量**:主题为确定性频次规则,未接真实语义聚类;动量真实差值依赖上周快照,offline fixture 仅有 30/7/3 天前快照,缺少上周快照的项目标注 proxy;weekly 未写 picks(保持 daily picks 口径)。
5. **既有数据层风险仍在**:无 token 真实网络路径未跑、adoption 门槛未校准、锚定源仅 7 条手写 seed、Tier2 分页/响应时长近似等(见 REPORT #4)。
6. **daily 仅消费 DB 已有 scores/gate**:`--daily` 前需先有当日 scores/gate 落库(如 `--offline` 或真实运行);无数据时生成空报告并正常落盘。

## 三、验收证据

### 3.1 测试

```text
python -m unittest
Ran 150 tests ... OK
```

- 原有 92 条测试保留并全部通过。
- 新增:M2b LLM(25:prompt/校验/两级流/缓存/降级/mock/无 key)、探索池与关注池(15:确定性随机/耗尽/重复注入/重排/add-remove-list/事件/CLI)、daily(11:四栏/幂等/LLM 不可用/配额/探索轮转/关注池变化/空数据/CLI)、weekly(8:top10/主题/动量两种路径/空数据/LLM 回退/CLI)、M2b 离线端到端(2)。全部纯 mock、不联网、只用临时 DB。

### 3.2 离线端到端输出摘要(`python main.py --offline --db logs/m2b_demo.db --report-dir logs/reports_m2b`)

```text
统计: unknown=2 pass=12 fail=1
结论: unknown 冒头 ✓
关注池 fixture: added legacy/php-cms(source=offline_fixture)

== Daily 2026-12-21 · v5 四栏 == (LLM 状态: mock)
-- 新面孔(unknown · 主角) -- jvm/kotlin-svc, new/zig-crypto
-- 熟悉项(pass · 配角) -- sys/cpp-db(q=84 strong_yes), new/ts-bundler(q=80 strong_yes), go/cli-tool(q=74 strong_yes)
-- 探索(fail/探索池) -- legacy/php-blog(cycle=0 draw_count=1)
-- 关注池变化 -- added: legacy/php-cms (offline fixture watchlist(非真实用户反馈))
[候选不足] 新面孔: 配额 5 / 实际 2 / 候选 2;[候选不足] 探索: 配额 2 / 实际 1 / 候选 1

== Weekly 2026-W52 (2026-12-21 ~ 2026-12-27) ==
Top10 完整 10 条(如 #1 legacy/php-cms momentum=+50 [snapshot];#9/#10 标注 [proxy])
主题(source=deterministic): 语言桶 其他(3), C/C++/系统(2), Go(2);Topics cli(2)...
动量(source=snapshot): 平均 stars 差值=136.25 上升=8 下降=0 持平=0
落库(logs/m2b_demo.db): repos=15 snapshots=39 scores=15 picks=6 market_signals=7 runs=1
M2b 落库: llm_cache=24 llm_judgments=24 explore_pool=1 watchlist=1 daily_reports=1 weekly_reports=1 llm_status=mock(非真实 LLM)
```

- 报告文件:`logs/reports_m2b/daily-2026-12-21.{md,json}`、`logs/reports_m2b/weekly-2026-W52.{md,json}`。
- 幂等实证:同日重跑输出「幂等: 同日报告已存在 / 同周周报已存在」,picks 仍 6、daily_reports/weekly_reports 仍 1、explore_pool draw_count 仍 1、runs 追加为 2。
- 缓存实证:`llm_cache=24`(12 pass × cheap+strong)、`llm_judgments=24`;mock 结果 reason 明确含 mock 标记。
- 无 key 实证:`--daily` 不带 `--llm-mock` 且无 `LLM_API_KEY` 时输出 `LLM 状态: unavailable` 与「未伪造」,`llm_cache=0`、无 strong judgment。

### 3.3 仍待下一轮(M3)

1. 配置真实 `LLM_API_KEY` 后跑一次真实 LLM 两级评判,记录真实 verdict/quality 分布、成本与失败率,再校准 prompt/缓存策略。
2. 实现用户画像/👍👎 标签采集、飞轮晋升/淘汰、离线校准与正式调度;将最小关注池接入真实反馈来源。
3. 在真实数据可用后补齐 weekly 动量/主题的真实样本验证,以及 daily 配额与探索预算校准。
