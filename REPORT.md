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

---

# GitHub 趋势 Agent — 迭代报告 #6(M3:反馈/画像/飞轮 + 离线校准 + 调度 + 最终集成)

## 一、好的点

1. **反馈/标签采集可审计、来源诚实。** `feedback.py` 复用 `labels` 表,CLI 支持 `--feedback NAME --signal up|down|star [--dwell-ms] [--source] [--date]`、`--import-feedback`(JSON/CSV)、`--labels-list`;严格校验信号/日期/dwell/source;去重键 `(repo_id, date, signal, source)`,重复导入幂等并计数;source 原样记录(offline fixture 全部 `offline_fixture`),不伪装真实用户反馈。
2. **用户画像可解释且不越界。** `profile.py` 从 labels/watchlist 推导语言/语言桶权重、preferred、行为统计、探索预算、数据质量说明并持久化 `profiles.user_profile`;提供 `--profile-show/--profile-rebuild/--profile-set/--profile-import`。画像只影响 daily familiar/explore 排序(少量 boost)与探索配额上限,**gate 路由完全不读画像**;画像为空时与 M2b 行为一致;明确标注非真实大样本画像。
3. **飞轮闭环可配置、幂等、不静默删数据。** `flywheel.py` 默认:窗口 30d、正向 ≥2 晋升、负向 ≥2 淘汰、零互动 ≥14d 降级、探索预算 [1,3] 每次下调 1;重复运行不重复动作/事件;watchlist 行保留(active=0 + removed_at + note 标记),`watchlist_events` + 新表 `flywheel_events` 完整审计;`--flywheel-dry-run` 只输出摘要不写库;daily/weekly 调度任务后自动触发飞轮(同批幂等)。
4. **离线校准保留显式基线、默认不启用、防过拟合。** `calibration.py` 始终保存 v5 基线(trend 0.45/0.45/0.10;quality 0.30/0.30/0.20/0.10/0.10);样本不足/无标签 → `pending` + `calibrated=None` + 禁止启用;样本足够 → 小幅可解释偏移(α=0.05、单维下限 0.05、归一化)+ few-shot(仅已标注正向样本,记录 source,fixture/mock 参考显式标记);`--calibrate-enable/--calibrate-disable` 显式启停;报告同时列 baseline 与 calibrated 版本/权重。
5. **校准版本进入 prompt 与缓存 key。** 启用后强模型 prompt 注入独立示例区与校准权重公式,`prompt_version=v5-rubric-1+cal.<version>`,缓存 key 额外含 `calibration_version`;旧基线缓存不会冒充新 prompt 结果,回退基线可复用旧基线缓存;校验 `quality_score` 使用校准权重;`scoring.trend_score(weights=...)` 仅在启用时使用校准 trend 权重。mock provider 解析 prompt 权重公式以保持校准后校验一致。
6. **调度具备 due/幂等/日志/降级。** `scheduler.py` 支持每日 + 每周日任务、可配置时间/星期、假时钟 `--now`、`--status`/`--run-due`/`--run-now`/`--loop`;状态存 `profiles`(last_daily/last_weekly)防重,任务写 `runs` 与 `logs/scheduler.log`;无 `GH_TOKEN` 时明确 `degraded_no_token`/`degraded_no_token_no_data`(不联网不伪造,无数据不写 daily),无 `LLM_API_KEY` 时由 daily 记 `unavailable`;offline 调度模式明确标记 fixture+mock;提供 Windows 任务计划程序示例脚本与可复制 `schtasks` 命令,**不自动注册**。
7. **M3 最终离线闭环可复现。** `--offline-m3`(需文件 DB)完整跑通:fixture → 评分 → mock LLM → day0 daily/weekly → 反馈 fixture(13 条,source=offline_fixture) → 画像 → 飞轮(3 晋升 + 1 淘汰 + 探索预算 2→1) → 校准(ready + 显式启用) → day1 下一轮(校准权重、few-shot prompt、新缓存版本、画像 boost、探索配额 1);产出 `m3-offline-summary.json` 并明确标记 `data_source/feedback_source=offline_fixture`、`llm=mock`、`real_external_calls=0`。原 `--offline` M2b 语义保持不变。
8. **测试与文档。** 保留原 150 条测试;新增 37 条(反馈/画像 10、飞轮 7、校准 8、调度 9、M3 离线闭环 3),全部纯 mock/临时 DB/假时钟、不联网;README 与 REPORT 同步更新;按阶段 5 个 commit 落盘。

## 二、问题与取舍

| 项 | 决定 | 理由 |
|---|---|---|
| 反馈去重键 | `(repo_id, date, signal, source)`;保留首次 dwell_ms | 重复导入/重复点击幂等,同时允许同日不同信号/不同来源并存审计 |
| 画像 boost 幅度 | 语言 ±1.2、语言桶 ±0.6(quality 0-100 标度) | 少量 boost 只用于排序,不压过 LLM 质量主序;绝不进 gate |
| 探索配额与画像 | `min(cfg.daily_explore, profile.explore_budget)` | 飞轮淘汰可下调预算;不会因画像把配额抬高超过 CLI 配置;空画像与 M2b 一致 |
| 飞轮淘汰/降级 | watchlist `active=0` + 保留行/备注/事件,不物理删除 | 满足「不静默删数据」;daily 仍按 removed 事件展示 |
| 飞轮预算调整 | 每次淘汰/降级 -1,夹在 [min,max] | 明确默认值 [1,3];避免无界收缩 |
| 校准启用策略 | 计算 ready 但默认 disabled;版本变化自动回未启用 | 避免少量反馈过拟合直接成为默认;必须显式启用 |
| 校准权重偏移 | α=0.05、单维下限 0.05、归一化、4 位小数精确展示 | 保守小幅偏移;prompt 公式与校验使用同一精度,避免舍入导致校验失败 |
| 校准 few-shot 参考 | 取强判结果但检测并标记 mock/fixture | 只用已标注样本;若参考来自 mock 必须显式标注,不冒充真实 LLM |
| 缓存失效 | prompt_version 带 `+cal.<version>` + key 含 calibration_version | 旧 prompt 结果不会冒充新 prompt;回退基线仍命中旧基线缓存 |
| 调度无 token | 不联网、不伪造;有 DB 数据则生成 daily,无数据则不写空报告 | 避免空报告阻塞当日后续真实运行;状态如实记录 degraded |
| 调度 offline 模式 | 需文件 DB;`:memory:` 记 `degraded_offline_memory_db` | offline.run_offline 内部独立连接,内存库无法跨阶段复用 |
| 调度状态存储 | `profiles` 表 `scheduler:last_daily/last_weekly` | 复用现有 schema,无需额外迁移;与 daily/weekly 幂等一致 |
| M3 离线闭环与旧 offline | 新增 `--offline-m3`,不改 `--offline` 输出/计数 | 保留现有 150 条测试与 M2b 语义 |

### 仍未验证 / 阻塞 / 风险(如实标明)

1. **真实 GH token / GraphQL 未验证**:无 `GH_TOKEN`,真实 T0/Tier1 GraphQL/Tier2 网络路径未跑;调度器有 token 分支仅通过 mock `main._run_real` 验证调用接线,真实限流/响应/分页行为未知。
2. **真实 LLM key 未验证**:无 `LLM_API_KEY`,未调用任何真实 LLM;校准后的 prompt(权重公式 + few-shot 示例区)与真实模型输出稳定性/成本/校验失败率未验证;离线闭环与测试中的 verdict/quality 全部来自确定性 mock(报告/示例均标 mock)。
3. **真实 JD / adoption 数据源缺失**:market_signal 仍为 7 条手写 seed;dependents/downloads 仍为 fixture 或未配置适配器;adoption 门槛(10/1000)未用真实分布校准;gate 上限未改变。
4. **真实用户反馈与人工复核缺失**:labels 全部来自 manual CLI 测试或 `offline_fixture`(明确标记);没有真实用户 👍👎/star/dwell 样本,画像与校准权重不代表真实大样本,可能过拟合;周报批量人工复核流程仍未接入。
5. **调度未在系统级验证**:Windows 任务计划脚本仅提供文本与 DryRun 设计,未实际注册/触发系统任务;`--loop` 未做长时间真实等待测试(测试仅用假时钟/单次迭代)。
6. **既有风险仍在**:weekly 主题为确定性频次规则、动量依赖快照、Tier2 响应时长近似、分位数小样本口径等(见 REPORT #4/#5)。

## 三、验收证据

### 3.1 测试

```text
python -m unittest
Ran 187 tests in 43.611s
OK
```

- 原 150 条测试保留并全部通过;新增 37 条:
  - `test_feedback_profile.py`(10):反馈校验/去重/JSON+CSV 导入/source 诚实/CLI、画像推导/预算规则/空画像 M2b 行为/boost 重排但不改 gate/探索配额与偏好排序/CLI。
  - `test_flywheel.py`(7):晋升门槛+事件+幂等、负反馈淘汰保留历史+预算下调、零互动降级、窗口/自定义阈值、dry-run 不写库、预算上下限、CLI+daily 变化口径。
  - `test_calibration.py`(8):无标签 pending、样本不足 pending、足够 ready 权重/基线/few-shot、启用/回退/重校准、few-shot prompt 注入+缓存失效+基线缓存复用、校准权重校验、scoring 校准权重、CLI 流程。
  - `test_scheduler.py`(9):due 判断(每日/周日/自定义)、无 token 降级+防重、无数据不伪造、周日 weekly+flywheel+calibrate、token 路径 mock、offline runner 接线与内存库降级、run-now 子集+loop 单次、CLI/main flags、配置校验。
  - `test_m3_offline.py`(3):完整闭环与标记/DB 状态、重跑幂等、`:memory:` 拒绝。
- 全部纯 mock、不联网、只用临时 DB 与假时钟。

### 3.2 M3 离线闭环输出摘要(`python main.py --offline-m3 --db <tmp>/m3.db --report-dir <tmp>/reports`)

```text
[闭环 2/6] 反馈导入(offline_fixture, 非真实用户反馈): total=13 inserted=13 duplicates=0 invalid=0
  labels 汇总: total=13 signals={'up':5,'down':4,'star':4} sources={'offline_fixture':13} positive=9 negative=4
[闭环 3/6] 画像: preferred_langs=['C++','Go','Python'] explore_budget=2 (base=2 adj=0) contains_fixture=True
[闭环 4/6] 飞轮 dry-run: counts={'promote':3,'demote':0,'eliminate':1,...} budget={'before':2,'delta':-1,'after':1}
  飞轮 applied: promote go/agent-kit, ml/py-agent, sys/cpp-db; eliminate legacy/php-cms(negative=2>=2)
  关注池 active=['go/agent-kit','ml/py-agent','sys/cpp-db'] (legacy/php-cms 保留历史行 active=0)
[闭环 5/6] 校准: status=ready samples=13 positive=9 negative=4 version=cal-f520d043 enabled_before=False
  baseline:   trend_weights={"growth":0.45,"adoption_growth":0.45,"community":0.1}
              quality_weights={"trend":0.3,"substance":0.3,"growth":0.2,"problem":0.1,"lifecycle":0.1}
  calibrated: trend_weights={"growth":0.4501,"adoption_growth":0.4497,"community":0.1002}
              quality_weights={"trend":0.2998,"substance":0.2798,"growth":0.192,"problem":0.1076,"lifecycle":0.1208}
              few_shot_ids=[8,7,6]
  显式启用校准: enabled=True version=cal-f520d043 prompt_version=v5-rubric-1+cal.cal-f520d043
[闭环 6/6] 下一轮 2026-12-22: trend_score weights_version=cal-f520d043 enabled=True
  Daily LLM 状态: mock;校准 enabled=True active_version=cal-f520d043 baseline_version=v5-baseline
  配额 explore=1(画像预算下调);统计 unknown=2 pass=12 fail=1(gate 不受画像/校准影响)
  Weekly 2026-W52 幂等复用
M3 离线闭环摘要: labels=13 flywheel={'promote':3,'demote':0,'eliminate':1,...}
   watchlist_active=['go/agent-kit','ml/py-agent','sys/cpp-db'] budget=2→1
校准: status=ready version=cal-f520d043 enabled=True prompt_version=v5-rubric-1+cal.cal-f520d043
llm_cache: day0=24 → day1=48 (delta=24,校准版 prompt 缓存独立)
标记: {"data_source":"offline_fixture","feedback_source":"offline_fixture","llm":"mock","real_external_calls":0,"note":"...非真实数据/非真实反馈/非真实 LLM..."}
M3 闭环摘要文件: <report-dir>/m3-offline-summary.json
```

- 摘要文件字段:`markers`(mock/fixture/real_external_calls=0)、`feedback`、`profile`、`flywheel`、`calibration`(基线/校准/启用/版本/prompt_version/few-shot)、`next_round`(daily 校准启用/画像生效/探索配额 1)、`counts`、`report_files`。
- 幂等实证:重跑 `--offline-m3` 输出「幂等: 同日报告已存在」「inserted=0 duplicates=13」,labels=13、watchlist=4、flywheel_events=4、daily_reports=2、weekly_reports=1 均不重复增长。
- gate 正交实证:day0/day1 daily `stats` 均为 unknown=2/pass=12/fail=1;画像/校准仅改排序、配额与权重版本。

### 3.3 阶段 commits

1. `feat(m3-p1)`: feedback/labels 采集 + 可解释画像 + daily 排序 boost(不触碰 gate)。
2. `feat(m3-p2)`: 飞轮晋升/降级/淘汰 + 探索预算边界 + 审计事件 + dry-run。
3. `feat(m3-p3)`: 离线校准(基线/校准权重、few-shot 注入、校准版本缓存失效)。
4. `feat(m3-p4)`: scheduler(每日/每周日 due/幂等/日志/降级)+ Windows 任务计划脚本。
5. `feat(m3-p5)`: `--offline-m3` 最终离线闭环 + README/REPORT 迭代 #6 + 最终测试。

### 3.4 仍需用户提供凭据/数据后验证

1. 真实 `GH_TOKEN`:跑真实 T0/Tier1 GraphQL/Tier2 与调度 token 路径,记录限流/分页/失败率。
2. 真实 `LLM_API_KEY`:跑真实两级评判与启用校准后的 few-shot prompt,记录 verdict/quality 分布、成本、校验失败率。
3. 真实 JD 提及/生产采用(dependents/downloads)数据源:替换手写 seed 与 fixture,再校准 gate adoption 门槛。
4. 真实用户反馈(👍👎/star/dwell)与人工周报复核:替换 `offline_fixture` labels,再评估画像与校准是否有效、是否过拟合。
5. Windows 任务计划程序注册与长期 `--loop` 运行:由用户按 README/脚本手动执行并观察日志。

# GitHub 趋势 Agent — 迭代报告 #7(真实路径补齐 + DeepSeek 真实两级 LLM 验证)

> 后续更正:迭代 #6 中「真实 LLM 未验证」「真实扫描后需手工补 scores」在本轮已更新。本节记录真实 GitHub 匿名扫描与 DeepSeek 真实 LLM 的实测结果;真实路径已经没有「扫描后 daily 空报告」问题。

## 一、好的点

1. **真实数据路径真正接上 daily。** `main._run_real` 在真实抓取后与 offline 共用 `pipeline.persist_scores`,把 `trend_score`/`gate_result` 写入 `scores`/`repos`,并在有数据时自动生成 v5 daily;`repos` 的 gate/trend 不再只存在于内存输出。同日幂等仍由 daily_reports 保证。
2. **调度 token 分支不再只抓取。** `scheduler.run_daily_task` 的 `GH_TOKEN` 分支在 `_run_real` 完成后读取当日 scores 并调用 `daily_report.generate_daily`;detail/runs 记录 daily stats/llm_status;无数据时不写空报告。scheduler 与直接 CLI 行为一致。
3. **校准权重与真实路径对齐。** 真实路径现在读取 `calibration.active_settings`;仅在显式启用校准版本时使用校准 trend 权重,未启用保持 v5 基线。
4. **真实 DeepSeek 两级 LLM 验证成功。** 真实抓取 DB 上用 `deepseek-flash`(cheap) → `deepseek-v4-pro`(strong)生成 daily:2 个 pass 的 cheap 均 `weak_yes`,strong 2/2 通过严格校验(`quality=44/38`,`verdict=no`,`errors=[]`);`llm_cache` 4 条并按 model 区分;真实 `--weekly` 也能消费该真实 DB(4 条,动量因缺上周快照标注 `proxy`)。
5. **严格校验真的会拒绝不满足公式的输出。** 早先用 `deepseek-chat` 做 strong 时,多次尝试返回 `quality_score=36` 或 30,均与 scores 按公式得到的 44 不一致,被 `quality_score` 校验拒绝;没有为通过而放宽校验或伪造分数。换用 `deepseek-v4-pro` 后通过。
6. **回归测试补齐。** 新增真实路径持久化/自动 daily 回归与 scheduler token 分支生成 daily 测试;测试数 187→190,全部纯 mock/临时 DB,不联网、不使用真实 key。

## 二、问题与取舍

| 项 | 决定 | 理由 |
|---|---|---|
| 真实扫描后自动生成 daily | 是;有数据时 `_run_real` 直接生成 | 修复「扫描有数据但 `--daily` 空」的断链;不再要求手工补运行 |
| 真实扫描没有 LLM key | 仍生成 daily,provider 记 `unavailable` | 不伪造 LLM 判断;趋势分/三栏仍可用 |
| Token 调度与 CLI 的 daily | 都由 `daily_report.generate_daily` 产出,报告幂等复用 | 避免双份不同结果;LLM 不会被重复调用 |
| 真实路径校准权重 | 启用时生效,否则基线 | 防止校准只在 offline 生效 |
| DeepSeek 强模型 | 成功组合用 `deepseek-v4-pro`;失败样例 `deepseek-chat` | 强模型需能稳定遵循 formula;严格校验不能为通过而放宽 |
| 用户 key 变量名 | 用户变量 `DeepSeek` 未被代码读取;本次仅进程内映射为 `LLM_API_KEY` | 不复制/不写 key;项目仍按约定读取 `LLM_API_KEY` |
| 环境变量兼容 | 本轮未让代码自动读取 `DeepSeek`/`DEEPSEEK_API_KEY` | 保持 v5 的 `LLM_API_KEY` 约定;可作为后续小改动 |
| 本周真实动量 | 无上周快照,标 `proxy` | 不把趋势代理伪装成真实 star 差值 |

### 仍未验证 / 阻塞 / 风险(如实标明)

1. **真实 `GH_TOKEN` / GraphQL 分支未验证**:本轮 GitHub 抓取均为匿名;Tier1 走 REST,token GraphQL 批量与分页/限流未实测;调度 token 分支只用 mock `_run_real` 验证接线。匿名 Search 配额在多轮实测后曾耗尽。
2. **真实 LLM 样本仍小**:真实 pass 仅 2 个(4 候选),strong verdict 均为 `no`(与 README/社区证据缺失有关);真实校准启用+few-shot prompt 未在真实 LLM 上跑,模型成本/长期稳定性/失败率未知。另有直接真实扫描 `--top-n 2` 得 `pass=0`,自动 daily 正常但没有触发 LLM。
3. **真实 JD/adoption 源缺失**:dependents 适配器 unavailable;adoption 门槛仍待真实数据校准;market_signal 仍 7 条手写 seed。
4. **真实用户反馈与人工复核缺失**:labels 仍为 fixture/未真正采集。
5. **Windows 调度未注册**:脚本/命令已提供,需用户决定;`--loop` 未长期运行。
6. **模型选择**:成功组合为 `deepseek-flash`+`deepseek-v4-pro`;`deepseek-chat` 作为 strong 的真实失败说明必须保留严格公式校验。更换模型前建议先跑小样本验证 JSON/算术/证据格式。

## 三、验收证据

### 3.1 测试

```text
python -W ignore -m unittest -q
Ran 190 tests ... OK
```

新增测试:`test_real_path.py`(2:真实扫描 mock 后 scores/gate 落库+自动 daily;`--daily` 消费已落库 scores 非空)、`test_scheduler.py`(1:token 分支扫描后自动生成 daily 并记录 stats/llm_status)。原有 187 条全部保留通过。

### 3.2 真实 GitHub 与 DeepSeek

- **真实路径修复前**:匿名扫描 `--top-n 4 --tier2-n 2` → unknown=2/pass=2/fail=0;直接 `--daily` 得到 unknown=0/pass=0/fail=0(空报告),定位为 scores/gate 未落库。
- **修复后**:同一类型真实扫描输出 `v5 落库: scores=4`;自动生成 `daily-2026-12-21.md/.json`;`repos` 有 gate/trend,`scores=4`。
- **真实 LLM 成功 (plain)**:`cheap=deepseek-flash`、`strong=deepseek-v4-pro`;strong 2/2 通过;
  `llm={status: configured, provider: openai_compatible, judged_pass: 2, status_counts: {ok: 2}, errors: []}`;
  两个 familiar 的 quality=44/38、verdict=no;`llm_cache` 4 条,model 字段分别为 `deepseek-flash` / `deepseek-v4-pro`。
- **严格校验失败样例**:`deepseek-chat` 作为 strong 时,两个 pass 的多次尝试出现 `quality_score=36` 或 30,均与公式 44 不一致的 validation 错误;`daily` 的 familiar 显示 `quality=None/verdict=-`。
- **真实 weekly**:在真实 DB 上生成 `weekly-2026-W52.md/.json`,4 条 top10,动量标 `proxy`(无上周快照)。
- **另一直接真实扫描**:`--top-n 2 --tier2-n 2` 得 unknown=2/pass=0,自动落 `scores=2` 并生成 daily;无 pass 所以不触发 LLM,确认了无 pass 的降级/不伪造路径。
- 证据目录:
  - `C:\Users\32787\Downloads\deepseek-real-check-fixed-20261221-210419`(修复后真实扫描 + deepseek-chat strong 校验失败)
  - `C:\Users\32787\Downloads\deepseek-real-llm-models-20261221-210642`(同一真实 DB 用 flash/v4-pro 重生成 daily + weekly)
  - `C:\Users\32787\Downloads\deepseek-real-final-20261221-211354`(pass=0 的直接真实扫描 + 自动 daily)

### 3.3 commits

- `8a33779` fix(real): persist v5 scores/gate and generate daily after real scans and token scheduler runs.
- 本报告 + README 的文档提交在随后 commit 中。

### 3.4 仍需用户提供/决定

1. 真实 `GH_TOKEN`(或提升匿名额度)后才能验证 GraphQL/Tier1 批量、scheduler token 真实路径与分页/限流。
2. 真实 JD 提及 / 生产采用(dependents/downloads)数据源与 adoption 门槛口径。
3. 真实用户反馈(👍👎/star/dwell)与人工周报复核。
4. Windows 任务计划程序注册与长期 `--loop` 运行。
5. 是否让程序兼容 `DeepSeek`/`DEEPSEEK_API_KEY` 等已有变量名;当前只读取 `LLM_API_KEY`。

# GitHub 趋势 Agent — 迭代报告 #8(LLM 底座:多 provider / 多 key 自由切换)

## 一、LLM 底座

1. `config.AgentConfig` 新增 `llm_providers`(provider 列表)与 `llm_stage`(cheap/strong 路由);`--config` 支持可读的嵌套 `llm` 段。
2. `llm.py` 新增 `MultiProviderHub`:cheap/strong 可路由到不同 provider;`chat()` 按 model 引用路由。`api_key_env` 声明 key 从哪个环境变量读取(缺省回退 `LLM_API_KEY`)。
3. 未配置 `llm_providers` 时完全回退旧行为;mock/offline 不变。
4. 新增 `test_llm_providers.py`(5 条:跨 provider 路由 / 裸模型 / 多 provider 前缀校验 / 缺 key / 旧行为)。总测试 190→195。
5. 提供 `llm_providers.example.json`。

## 二、剩余工程缺口的解决路线

| 缺口 | 工程方案 | 需要输入 |
|---|---|---|
| 真实 `GH_TOKEN` / GraphQL | 已有 `tier1_graphql` 与 scheduler token 分支;补 `--doctor` 就绪检查 + rate-limit 预检;用 token 跑 `--top-n` 实测分页/限流 | `GH_TOKEN` |
| 真实 JD / adoption 源 | dependents 走 GitHub dependents REST(token 分页)+ 可选 libraries.io;JD 用可插拔 `JobMarketSource`(真实数据需招聘 API key 或抓取口径);再校准 adoption 门槛 | `GH_TOKEN` 或 `LIBRARIES_IO_API_KEY` |
| 真实反馈 / 人工复核 | 已有 `--feedback` / `--import-feedback`;加 `--review` 交互式复核或最小 web 端;真实 labels 再跑校准 | 用户操作 |
| 长期调度 | `scheduler --loop` + `windows_scheduler_register.ps1` 手动注册;补健康检查 | 用户注册 |
| 多模型自由切换 | 本迭代 LLM 底座已解决 | 各 provider key |

## 三、证据

- `python -W ignore -m unittest -q` → `Ran 195 tests ... OK`。
- 代码与文档提交:`feat(llm): multi-provider base layer + example + docs`(见 git log)。

# GitHub 趋势 Agent — 迭代报告 #9(真实 token 联调 + doctor/review + Windows 定时任务)

## 一、好的点

1. **`--doctor` 就绪检查已落地。** `doctor.py` + `main.py --doctor`:检查 GH token/rate limit、LLM 底座各 endpoint 可用性、adoption adapter、DB、调度配置;不打印任何密钥(测试断言 key 不出现在报告/输出)。
2. **GitHub dependents 适配器已落地。** `GitHubDependentsAdapter`;优先级 libraries.io(`LIBRARIES_IO_API_KEY`)> github_html(`GH_TOKEN`)> unavailable;抓 network/dependents 页解析 "N Repositories" 计数(另留 Used by 兜底),解析失败返回 None,不伪造 0;真实实现是近似值,GitHub 没有公开 REST 给出 dependents 数。
3. **`--review` 人工复核已落地。** `review.py` + `main.py --review`:按 trend_score 列当日候选,输入 up/down/star/s/q,写 labels(source=manual_review);支持 EOF/退出;有测试。
4. **Windows 定时任务已注册。** `windows_scheduler_register.ps1` 改用 `Register-ScheduledTask`,默认 `--config llm_providers.json`;本机已注册 `TrendAgent-Daily`(每天 09:00)与 `TrendAgent-Weekly`(周日 10:00),状态 `Ready`,RunAs 当前用户 Interactive。
5. **真实 token 联调通过。** 用户环境变量 `GH_TOKEN`(User scope)实测:`auth=token`(Search 30/30,Core 5000/5000),T0 9 查询、Tier1 GraphQL 4/4 成功 0 错误、Tier2 dependents 适配器 `github_html(已配置)`;真实 DeepSeek 通过 `llm_providers.json`(`api_key_env=DeepSeek`)调用,strong 2/2 `weak_yes`,quality=52/52,cheap 2/2 ok。
6. **真实 LLM 超时修复。** 首次 token 扫描 strong 报 "The read operation timed out"(默认 `llm_timeout=30s`,v4-pro 强判更慢);在 `llm_providers.json` 设 `llm_timeout=120` 后通过。这是真实联调发现的有效修正。
7. **测试 195→204。** 新增 `test_adapters.py`(5)、`test_doctor.py`(2)、`test_review.py`(2);全量 204 条 OK,全部 mock/临时 DB。

## 二、问题与取舍

| 项 | 决定 | 理由 |
|---|---|---|
| GitHub dependents 数据 | HTML 抓取为近似;libraries.io 优先 | GitHub 无公开 REST;解析失败=missing,不伪造 |
| dependents 真实结果 | 4 repo 中 2 个解析为 0,2 个仍 missing | 页面/仓库差异;如实标记,不用 0 补 missing |
| doctor 是否调用 schtasks | 不调用,只报告脚本/配置 | 就绪检查不应有系统副作用 |
| review 形态 | CLI 交互,不做 web | 纯标准库、可脚本化/可测试 |
| Scheduled Task 身份 | 当前用户 Interactive | 无需保存密码;限制:需登录才运行 |
| LLM timeout | `llm_providers.json` 设 120 | 强模型真实响应 >30s |

### 仍未验证 / 阻塞 / 风险(如实标明)

1. **权威 adoption 数据源仍缺**:libraries.io key 未配置;`github_html` 为近似页面解析,页结构变更/部分仓库解析失败是已知风险,不能替代权威 dependents 计数。
2. **真实 JD 提及数据源仍缺**:需招聘 API key/抓取口径;本轮未实现真实 JD 适配器。
3. **真实用户反馈样本仍缺**:`--review` 已可录入真实标签,但本轮未用真实用户操作跑完整反馈/校准闭环;现有 labels 仍多为 fixture。
4. **无人值守调度未验证**:本机任务以当前用户 Interactive 身份运行,登录才触发;长期运行/失败报警未验证。任务动作未加 `--db`,使用默认 DB。
5. **真实 LLM 样本小**:真实 pass 仅 2 个(4 候选),未覆盖真实校准启用+few-shot 的真实 prompt;成本/稳定性未知。
6. **真实 GraphQL 分页/大规模限流未压测**:4 repo 已验证;`--top-n` 放大后的分页/错误率未测。

## 三、验收证据

- 测试:```python -W ignore -m unittest -q``` → `Ran 204 tests ... OK`。
- `--doctor`(真实 env,不打印密钥):`token: configured`、`core: remaining=5000/5000`、`search: remaining=30/30`、`[LLM] status=configured provider=registry`(deepseek:deepseek-flash / deepseek:deepseek-v4-pro available)、`[Adoption] adapter=github_html configured=True`、`[DB] status=ok`。
- 真实 token 扫描:`auth=token`,Tier1 GraphQL 成功 4/4,错误 0;Tier2 dependents=github_html;真实 DeepSeek strong 2/2 weak_yes quality=52/52;`llm_cache` model 为 `deepseek:deepseek-flash` / `deepseek:deepseek-v4-pro`。
- 生效配置:`llm_providers.json`(`api_key_env=DeepSeek`, `llm_timeout=120`)。
- 定时任务:`TrendAgent-Daily` / `TrendAgent-Weekly` 状态 Ready,RunAs `32787`,LogonType `Interactive`,RunLevel `Limited`。
- 证据目录:`C:\Users\32787\Downloads\real-token-check2-20261221-220541`(真实 token + 依赖方 + 真实 LLM 成功);`C:\Users\32787\Downloads\real-token-check-20261221-215636`(首次超时对照)。
