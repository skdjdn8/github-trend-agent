# GitHub 趋势 Agent — MVP 骨架

最小链路:`T0 粗筛 → trend_score → gate 三态 → 每日输出(unknown 主角)`。

## 为什么是这个 MVP

唯一值得先验证的问题是:**真正新的项目(unknown)能不能冒头,还是被成熟栈淹没**。
这个问题只能实测,不能靠画图。本骨架就是为回答它。

## 运行

```bash
# 1) mock:无网络,验证路由逻辑
python main.py --mock

# 2) 离线测试(纯 mock,不联网)
python -m unittest -v

# 3) 真实数据(未认证,有速率限制:Search 10/min, REST 60/hr)
python main.py --top-n 20

# 4) 真实数据(带 token,推荐)
#    Windows: set GH_TOKEN=ghp_xxx && python main.py
#    bash:    export GH_TOKEN=ghp_xxx && python main.py
```

真实运行前会先调用 `GET /rate_limit` 打印 search/core 剩余额度;遇 403/429 限流会带 `remaining/reset` 信息报错,5xx 自动重试,404 明确报错。

## 看什么

- `新面孔(unknown)` 这一栏**有没有东西**,是哪个语言/桶出来的。
- 统计行:`unknown=? pass=? fail=?`。
- 如果 `unknown` 长期为空 → gate 的锚定源/阈值需要校准(这正是 MVP 要暴露的)。

## gate 与 forks 的口径

- `gate` **只用 demand**(`market_signal_seed.json` 的语言级 `level`,按 GitHub `language` 原样匹配,不与语言桶合并);`rising`/`neutral`→`pass`,`declining`→`fail`,栈缺失或信号过期(>30d)→`unknown`。
- **forks 是热度,不是生产采用**:不进入 gate、不能抬升路由,输出里的 `·forks>=5` 只是展示标记。
- 生产采用(dependents/downloads)尚未接入数据源,因此 gate 目前没有 adoption 分支;v5 的「生产采用 ≥ 门槛」待后续实现。

## 与完整方案的差距(故意省略)

| 省略项 | 原因 |
|---|---|
| GraphQL 批量层(Tier1 正式版) | 需 token,未认证不可用 |
| 昨日快照 → 真增速 | MVP 用 `星/龄` 作冷启动代理 |
| dependents/下载量 | 生产采用数据源未接;**forks 仅展示,不作 adoption 代理** |
| LLM 评判、飞轮、周报 | 不在「验证 unknown 冒头」的最小路径上 |
