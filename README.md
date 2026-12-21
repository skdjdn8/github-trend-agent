# GitHub 趋势 Agent — MVP 骨架

最小链路:`T0 粗筛 → trend_score → gate 三态 → 每日输出(unknown 主角)`。

## 为什么是这个 MVP

唯一值得先验证的问题是:**真正新的项目(unknown)能不能冒头,还是被成熟栈淹没**。
这个问题只能实测,不能靠画图。本骨架就是为回答它。

## 运行

```bash
# 1) mock:无网络,验证路由逻辑
python main.py --mock

# 2) 真实数据(未认证,有速率限制:Search 10/min, REST 60/hr)
python main.py

# 3) 真实数据(带 token,推荐)
#    Windows: set GH_TOKEN=ghp_xxx && python main.py
#    bash:    export GH_TOKEN=ghp_xxx && python main.py
```

## 看什么

- `新面孔(unknown)` 这一栏**有没有东西**,是哪个语言/桶出来的。
- 统计行:`unknown=? pass=? fail=?`。
- 如果 `unknown` 长期为空 → gate 的锚定源/阈值需要校准(这正是 MVP 要暴露的)。

## 与完整方案的差距(故意省略)

| 省略项 | 原因 |
|---|---|
| GraphQL 批量层(Tier1 正式版) | 需 token,未认证不可用 |
| 昨日快照 → 真增速 | MVP 用 `星/龄` 作冷启动代理 |
| dependents/下载量 | 生产用 libraries.io,MPV 用 forks 代理 |
| LLM 评判、飞轮、周报 | 不在「验证 unknown 冒头」的最小路径上 |
