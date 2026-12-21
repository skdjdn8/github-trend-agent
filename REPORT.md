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
