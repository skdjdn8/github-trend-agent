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

## 一、只读审计(main.py vs v5)

### A 类:明确的实现 bug(与 v5 字面冲突)

| 编号 | 问题 | v5 依据 | 处理 |
|---|---|---|---|
| A1 | `gate` 用 `datetime.now()` 而非传入的 `now`,过期判定不可注入;`daily` 展示的 `demand` 未做过期降级(过期后路由 unknown 但显示旧 level),两处口径不一致 | §3 gate「updated_at 过期(>30d) → unknown」 | 抽出 `effective_demand(lang, market, now)`,`gate(row, market, now=None)` 向后兼容,`daily` 复用同一函数 |
| A2 | GitHub 请求层无 403/429 限流识别、无 5xx 重试、无清晰错误提示;`tier0_search` 遇 403 直接抛裸 `HTTPError` 崩溃;`tier1_meta` 的 403 被当普通 skip 继续空转,404 与限流不区分;运行前无额度预检 | §2 三级预算 / §7 限流阻塞 | 新增 `GhError` + `gh_get` 限流头解析、5xx 重试、404 明确报错;tier1 遇限流立即中止循环;真实运行前调用 `/rate_limit` 预检;新增 `--top-n` 控额度 |
| A3 | T0 查询只排除 fork,未排除 v5 明确要求排除的 awesome/interview | §2「排除 awesome/interview/fork」 | 查询追加 `-awesome -interview` |
| A4 | 语言桶标签 `C/C++` 与 v5 的 `C/C++/系统` 不一致(仅命名) | §3 分桶 | 标签改为 `C/C++/系统` |

已核对**不是** A 类的点:
- gate 只用 demand,forks 不参与路由;三态 rising/neutral→pass、declining→fail、栈缺失/过期→unknown 语义正确。
- seed 键按语言级原样匹配(`Rust`/`TypeScript`/`PHP`/`C++`…),未与语言桶(JS/TS、JVM)合并;PHP→fail、Zig→unknown 成立。

### B 类:REPORT #1 已记录的 MVP fidelity 缺口

| 编号 | 缺口 | 现状 |
|---|---|---|
| B1 | trend_score 仅实现「桶内分位数」 | 实际只有 `pct = 桶内 stars/age 分位数`(增速冷启动代理);v5 的 `0.45·growth + 0.45·adoption_growth + 0.10·community` 加权、`growth=0.6·pct(v30)+0.4·pct(a)`、`adoption_growth`(缺失回退 0.3)、`community`(contributors/issue_close/响应时长)、`pulse_penalty` 均未实现 |
| B2 | 生产采用(dependents/downloads)未接入 | 无数据源;`GATE_MIN_FORKS` 只用于展示 `·adopted`,不进 gate;gate 缺少「adoption ≥ 门槛」分支 |
| B3 | Tier1 是逐 repo REST,不是 GraphQL 批量;无 DB 去重/昨日快照 | 本轮不接 |
| B4 | LLM rubric、飞轮、周报、探索池未实现 | 不在「验证 unknown 冒头」最小路径上 |
| B5 | mock 仅 5 个样本 | 分布问题留给真实运行 |
| B6 | 年龄桶 90–180d / ≥180d 与 T0 窗口不自洽(同时见 C2) | 本轮只记录,不改窗口 |
| B7 | 锚定源仅 7 条手写种子 | seed 无 JavaScript/C/Kotlin/Scala 等键,这些语言一律按「栈缺失」→ unknown(保守,不与同桶其他语言合并) |
| B8 | T0 仅 3 条查询(base + Rust + TypeScript),每条 per_page=30 | 覆盖不全,受 search 10/min 额度约束 |

### C 类:v5 未定义清楚的口径(按最保守、字面一致处理)

1. **adoption 门槛数值与口径未定义**:v5 只说「绝对 dependents / downloads ≥ 门槛」,没给阈值、单位、数据源。本轮不猜阈值、不把 forks 当 adoption,gate 不实现 adoption 分支。
2. **年龄窗口自相矛盾**:v5 §2 写 `created≤90d`,§7 写「`created:>=90d` 窗口内 `>=180d` 老项目与 young 同台」。GitHub 语法 `created:>=YYYY-MM-DD(90 天前)` 表示创建于最近 90 天内,年龄 ≤90d;因此真实 T0 只会落入 `0-30d`/`30-90d`,**`90-180d`/`>=180d` 两桶在真实链路中不可达**(REPORT #1 第 5 条的担心方向写反了)。本轮保留 v5 字面窗口 `created:>={d90}`,只修正文档。
3. **trend_score 缺项回退不完整**:v5 给了 `adoption_growth` 缺失→0.3,但没定义 `community` 缺 contributors/响应时长时怎么回退、响应时长如何归一化、pulse 在无昨日快照时如何处理。本轮不发明公式。
4. **同桶语言是否共享市场信号未定义**:JS/TS 同桶、JVM 同桶,但 seed 是语言级键。按任务要求不合并;JavaScript 无键→unknown,TypeScript→pass;C 无键→unknown,C++→pass。
5. **语言键大小写/别名归一化未定义**:按 GitHub `language` 字段原样精确匹配 seed 键。
6. **年龄桶边界开闭未定义**:实现取 `age≤30→0-30d, ≤90→30-90d, ≤180→90-180d, 否则≥180d`。
7. **`updated_at` 仅日期无时区**:按 00:00 UTC 解析,`(now - updated).days > 30` 判过期。
8. **declining + adoption 组合**:v5 逻辑上 declining 且无采用→fail,有采用→pass;因门槛未定义,本轮无采用数据,declining 一律 fail。
