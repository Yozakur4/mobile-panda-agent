# A 与 D 的接口与验收 · 第 4 版

A 拥有唯一的执行循环。D 的推荐工具只读统计，拿不到执行后端。一次移放最多咨询一次。同一物品的抓取、恢复和放置共用一个 `trial_id`。

```mermaid
sequenceDiagram
    participant A as A · Agent
    participant D as D · 推荐与统计
    participant B as B · 执行后端
    A->>B: observe 获取场景
    A->>A: 核对物体、区域、空爪与候选
    opt 两种方法都可用且 A 请求建议
        A->>D: recommend_strategy(context, candidates)
        D-->>A: recommended, statistics, reason
    end
    A->>B: 重新观察
    A->>A: 最终选择或停止
    loop 逐步执行已批准的技能
        A->>B: execute(name, params, guard)
        B-->>A: request_id、回执和新状态
        A->>A: 按 C 的判据验证，决定继续或恢复
    end
    opt 已实际抓取且结果明确
        A->>D: record_result(context, 实际策略, success)
        D-->>A: 本次是否首次写入
    end
    A-->>D: JSONL 交给只读评测
```

## 共用上下文

[TrialContext 和 StrategyTool](../panda_agent/contracts.py) 定义边界。主入口是 [run_trial](../panda_agent/trial.py)，参数包括 B 的后端、解析后的 Goal、上下文和一个实现 StrategyTool 的对象。A 可替换建议实现，D 可脱离执行器单独调用推荐与反馈。

| 字段 | 使用方式 |
|---|---|
| `task_id` | 关联任务。当前 CLI 一条指令一个任务 |
| `trial_id` | 关联一次移放，SQLite 在同一数据库内全局去重。重试与重复回传沿用同一编号，新试验使用新编号 |
| `backend, group, mode, planner` | 分别为后端、策略组、规划方式和规划器 |
| `inject, scenario, item, zone` | 干扰类型、实验条件标签、物体名、目标区。初始位姿或模型版本变更时用不同的 `--scenario` 标识。该标签本身不会改动场景 |
| `context.key` | 由上面八个条件字段统一生成，供 UCB 和评测分组。两个编号不参与分组 |

## 01 · A 查询，D 返回建议

```python
from contextlib import closing
from dataclasses import replace
from panda_agent.contracts import TrialContext
from panda_agent.strategy import ContextUCB

ctx = TrialContext("task-1", "trial-1", item="pear", zone="B")
with closing(ContextUCB(":memory:")) as tool:
    candidates = ("classical", "ppo")
    first = tool.recommend_strategy(ctx, candidates)
    assert first["recommended"] == "classical"
    assert tool.record_result(ctx, "classical", True)
    ctx = replace(ctx, task_id="task-2", trial_id="trial-2")
    reply = tool.recommend_strategy(ctx, candidates)
    assert reply["recommended"] == "ppo"
    # A 复核后改用传统抓放，试验失败，只有传统策略多一次尝试。
    assert tool.record_result(ctx, "classical", False)
    assert not tool.record_result(ctx, "classical", False)
    print(tool.stats(ctx.key))
```

[工具返回](../panda_agent/strategy.py) `recommended`、`statistics` 和 `reason`。每个候选有 `attempts`、`successes`、`success_rate`、`ucb_score`。未尝试时后两项为 `null`，优先推荐未探索项。同分按 classical、ppo 顺序处理。已有样本使用成功率加 `sqrt(2 * ln(总次数) / 本策略次数)`。查询不预占试次。

[A 的策略入口](../panda_agent/tool_registry.py) 先检查目标区、物体位置、夹爪和 PPO 工作区。这些筛选不能替代技能实际运动规划。没有候选时停止，只有一种时直接选择。固定对照组禁止切换实现。Agent 组可在复核时改选，已下发的技能不由工具切换。

- `--strategy ucb --planner rule` 在两种方案可用时查询一次，复核后采纳或改选。
- `--strategy ucb --planner llm` 第一次允许返回 `consult` 或候选策略。咨询后只允许从可行策略中选，不能递归咨询。模型须给出简短理由。
- `--strategy llm --planner llm` 不提供 `consult`。决策必须来自白名单，模型不能下发坐标或自行写统计。

## 02 · A 调用技能，D 提供 PPO 参数，B 发请求

| 操作 | 传统策略 · C | PPO 策略 · D |
|---|---|---|
| 抓取 | `pick(object)` | `rl_pick_move(object, goal)` |
| 放置 | `place(target, frame="map")` | `rl_place(target)` |

[参数适配](../panda_agent/ppo_adapter.py) 复用课程 worker 中的权重。实际请求统一走 `backend.execute(name, params, guard=...)`。发送前再次检查状态，按 `request_id` 匹配结果，使用动作后的新状态核对效果。抽屉内取物属于 C 的专用技能，当前未注册。

## 03 · A 回传，D 按实际执行计数

`record_result(context, strategy, success) -> bool` 接收实际策略和明确的布尔结果。首次更新返回 True，重复返回 False。去重与计数在同一 SQLite 事务内。一次 CLI 运行会生成新编号，重新运行命令等于开始新试次。

- 在 `finish` 前仅对实际发起过抓取且结果明确的试次回传。导航失败、抓取前被拒绝、结果未知都不记策略胜负。
- 明确空抓后最终恢复成功按一次成功计。多次重试保持策略不变。固定策略组和跳过推荐的试次各自在本组记录，不影响其他实验。
- 旧的 `choose` / `record` 仅兼容旧调用。新流程只用推荐与去重反馈接口。旧字符串分组的历史不会混入新分组。
- A 的用户偏好与 D 的策略统计分表保存。只保存偏好的 `preference_saved` 事件不会进入机器人任务统计。

## 04 · A 输出 JSONL，D 只读复核

| 事件 | 关键字段 |
|---|---|
| `start` | 目标和决策。`recommended_strategy` 未咨询时为空，`selected_strategy` 为最终选择，无可行策略或非移放时为空。`choice_reason` 解释选择或改选 |
| `recommendation` | 可选，包含 D 返回的建议、统计快照和理由 |
| `step` | `step_id` 从 1 开始，`subgoal` 标记当前目标。记录实际技能、参数、执行前后状态及回执。超时可能没有回执或后帧 |
| `stats` | 仅首次成功记账后输出，含分组和两种策略累计值 |
| `finish` | 两个编号、分组条件、两种策略字段、`choice_reason`、`outcome`、`success`、`grasp_attempted`、`recorded`、`disturbance`、`steps`、`retries`、`seconds` 和 `reason` |

[evaluation](../panda_agent/evaluation/metrics.py) 只读取 `finish`，按试次去重，冲突记录会报错。`outcome=unknown` 单列，成功率分母只算明确结果。采纳率按采纳次数除以有效推荐次数。恢复率只统计受扰且结果明确的任务。分母为零时输出 `null`。独立的物理轨迹和长程时序复核仍需 D 与 C 在仿真中完善。

## 四方交接前的离线验收

```bash
python3 -m unittest -v tests.test_decision tests.test_handoff tests.test_strategy_tool
mkdir -p runs
python3 -m examples.handoff > runs/handoff.jsonl
python3 -m panda_agent.evaluation runs/handoff.jsonl
```

演示用临时数据库运行 9 次真实的离线流程，汇总为 7 组。重复反馈另由事务测试验证。无需 ROS、GPU 或大模型密钥。

| 用例 | 预期行为 |
|---|---|
| 采纳 | 同条件第二次推荐 PPO，执行两段 PPO 技能，计一次成功 |
| 改选 | `shift` 第二次推荐 PPO，目标移出训练区，A 改用传统策略。该组传统策略累计 2 次，PPO 仍为 0。[改选后失败的用例](../tests/test_strategy_tool.py)还会核对只有传统策略增加一次尝试，成功数不变 |
| 跳过 | 玄关台 A 区只有传统方案，推荐字段为 null，传统成功一次 |
| 未抓取 | `once + reject` 在首个动作被拒绝后停止，两种策略都不计次 |
| 结果未知 | `timeout` 不重复下发，评测只增加 unknown |
| 重复反馈 | 同一 `trial_id` 重复提交，数据库只计第一次。相同日志重复输入也只统计一次 |

额外对照 `miss` 下的 `once` 与 `react`，前者在第一次空抓后结束，后者复位重抓。离线样例仅用于核对接口，不能据此比较两种控制方法的物理成功率。
