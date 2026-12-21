# 单机器人任务规划与执行架构

[四人分工](team.md) · [A 与 D 的接口和六类验收用例](interfaces.md) · [仿真与技能验证](simulation.md)

A 维护单个 Agent 的规划、用户记忆、策略选择和恢复。D 提供只读 UCB 建议、预训练技能适配与统计。物理请求只从 A 的执行循环经 B 的后端下发。C 定义传统技能和物理成功判据。

## 数据流

```mermaid
flowchart TD
    U["中文指令与本轮修正"] --> G["A · 解析目标和用户偏好"]
    G --> P["A · 筛选可用技能与策略"]
    W["B · World 状态摘要"] --> P
    P -->|"可选咨询"| S["D · recommend_strategy"]
    S -->|"推荐值与理由"| F["A · 复核现场并做最终选择"]
    P -->|"固定对照或跳过咨询"| F
    F --> T["C · 传统技能参数 / D · PPO 参数"]
    T --> E["A · 前置检查与技能调度"]
    E --> R["B · ROS 2 或离线后端"]
    R -->|"状态快照"| W
    R -->|"按编号匹配的回执"| V["A · 结合 C 的判据复核新状态"]
    W --> V
    V -->|"继续或恢复"| E
    V -->|"实际策略与明确终局"| H["D · record_result 去重"]
    H -->|"后续试次读取"| S
    V --> L["A · JSONL 日志"]
    L --> Q["D · 独立只读评测"]
```

[ReAct](https://arxiv.org/abs/2210.03629) 提供逐步选择动作、接收反馈的决策方式。[PARTNR](https://arxiv.org/abs/2411.00081) 提供家庭任务的表示和评测思路，可对照其 [规划器](https://github.com/facebookresearch/partnr-planner/blob/main/habitat_llm/planner/llm_planner.py#L546)。这里采用单机器人和任务相关的关系摘要，暂不引入完整场景图数据库、Habitat 或多智能体通信。

## 模块与交接接口

| 模块 | 输入与输出 | 实现边界 |
|---|---|---|
| [任务与规划](../panda_agent/planner.py) | 中文指令 → `Goal(kind, item, zone)`，再从候选技能中选择 | 规则解析常用句式。开启模型后，未命中的指令也可请求受限解析。持久化偏好必须符合明确的“以后”句式 |
| [记忆](../panda_agent/memory.py) | 用户和物体 → 区域 | 执行前改口优先，其次是明确目标，最后是跨进程偏好。任务历史仅在本轮保留 |
| [世界状态](../panda_agent/world.py) | 课程原始状态 → `World` 和任务关系 | 计算邻近停靠位、手中物体证据、目的区域占用和落点。位置用 m，朝向用 rad，夹爪宽度由左右手指位置相加 |
| [执行循环](../panda_agent/agent.py) | 目标、状态、回执 → `Episode` | 管理步骤预算、已验证子任务和重试。模型仅选白名单内技能，参数由程序生成 |
| [动作转换与验证](../panda_agent/tools.py) | 技能名和目标 → 课程参数 → 后置条件 | 传统放置明确传 `frame="map"`。抽屉 `cycle` 必须先验证打开，再验证关闭 |
| [执行后端](../panda_agent/ros_backend.py) | `observe()` 和 `execute(name, params, guard=...)` | [离线实现](../panda_agent/mock_backend.py) 与 ROS 使用同一种数据结构。一次只允许一个在途请求 |
| [策略统计](../panda_agent/strategy.py) | 候选与历史 → 只读建议 | D 按实际策略去重计数，与 A 的用户偏好分表保存 |
| [策略入口](../panda_agent/tool_registry.py) | A 判断是否咨询、采纳或改选 | 只有两种策略都可用且允许咨询时才开放推荐。固定组遇到条件变化时不跨组切换 |
| [试次记录](../panda_agent/trial.py) | A 将步骤事件组织为一条试次 | 记录推荐值与执行值。D 的[评测模块](../panda_agent/evaluation/)按试次去重，只读日志 |

### 技能协议

对照[课程接口](https://github.com/PIControlLab/mobile_manipulation/blob/cfa5f21fe3633a6d6b0fa611a86536d45cb9012f/docs/ros2_interface.md)。消息类型为 `std_msgs/msg/String`，内容按 JSON 解析。

| 话题 | 方向 | 处理规则 |
|---|---|---|
| `/mobile_panda/status` | 订阅 | 读取已有就绪消息，遇到 fatal 或 worker_exited 立即退出 |
| `/mobile_panda/state` | 订阅 | 等待新的物理步，防止用上一动作前的帧判断成功。trajectory 变化表示场景重置 |
| `/mobile_panda/skill_request` | 发布 | 每步生成独立 request_id，发送一次 |
| `/mobile_panda/skill_result` | 订阅 | 校验 request_id 和 success，忽略其他客户端及迟到消息 |

例如，抓梨时发送的消息如下。实际编号使用 UUID。

```json
{"request_id":"example-02","name":"pick","params":{"object":"pear"}}
```

课程注册了 9 个技能。当前接入 `navigate`、`pick`、`place`、`open`、`close`、`reset_arm`、`rl_pick_move` 和 `rl_place`。`suggest_base_pose` 暂不开放，B 负责验证两个预设停靠位。动态避障和自动选点暂不列入首版。

## 验收条件和恢复

- **导航** 检查平面误差小于 5 cm、角度误差小于 0.08 rad。每次在模型决策后、真正发布前检查最新场景，拒绝已失效的动作。
- **抓取** 需要成功回执、物体抬高至少 4.5 cm，且物体接近 TCP、夹爪没有完全张开。桥接节点未直接发布持物标志，这些阈值是针对梨和柠檬的初始估计，需要在仿真中标定。
- **放置** 检查释放、台面高度、水平误差不超过 4 cm，连续两次观测物体位移小于 1 cm。玄关台指定邻物相对初始位移超过 2 cm 则任务失败。两次采样是初步稳定性检查。
- **开关抽屉** 检查 `kitchen_counter.middle_slide_top`。开度至少 20 cm 算打开，最后距零位不超过 3 cm 算关好。仅看到最终关闭不能完成“先开后关”。
- **恢复** 规则模式遇到空抓时先复位再抓。反馈模式累计 3 次失败或超过动作预算就停止。超时、场景重置、放置结果不明或成功回执与状态相矛盾时避免盲目重复操作。当前未实现动作中断和超时后的自动续做。

### 整条长程任务如何扩展

课程 [pick](https://github.com/PIControlLab/mobile_manipulation/blob/cfa5f21fe3633a6d6b0fa611a86536d45cb9012f/skills/library/pick.py#L42) 未覆盖抽屉内部，[close](https://github.com/PIControlLab/mobile_manipulation/blob/cfa5f21fe3633a6d6b0fa611a86536d45cb9012f/skills/library/articulate.py#L257) 要求夹爪空闲。建议新增抽屉取物技能，按以下顺序联调。

1. B 交接启动方式、状态回执和停靠位。D 配置可重复的抽屉内物体初值，C 试验并标定一个厨房暂放点。
2. C 实现抽屉内抓取与退出轨迹，验证抓取过程中抽屉未被意外推回。
3. 抓到物品后先在可达台面暂放，再空手关抽屉。重新抓起同一物品，导航到目标台面并放置。
4. A 在执行循环按步骤追踪子目标，D 独立复核轨迹。记录抽屉打开、物体离开抽屉、关好抽屉和最终放置的时间顺序。明确标记尚未执行的子任务，从失败点继续。

### 策略实验

A 区使用课程传统技能演示中的落点。B 区是组内为对照实验选定的候选点，需先在仿真中标定。B 区两种方案从同一停靠位出发，使用同一目标坐标。传统方案执行 `pick → place`，PPO 执行 `rl_pick_move → rl_place`。后者多了中间移动步骤，因此比较完整移放结果。UCB 优先推荐未尝试的方案，之后按成功率加探索奖励排序。A 可以不咨询，或因可行性变化等原因改选。比较固定传统、固定 PPO、模型自主选择、模型可咨询 UCB 四组。每个情境独立统计，未知回执不计作失败。

使用相同模型、初始位姿、物体、扰动时刻和动作预算，对照 `once` 与 `react`。记录总试次、成功数、受扰后完成率、动作数和耗时。策略实验额外记录每次建议与选择、采纳率、分物体的成功率和选择比例，不能用模拟回执推断 PPO 的真实表现。

### PPO 夹爪同步

固定版本的 [PolicySkill.act](https://github.com/PIControlLab/mobile_manipulation/blob/cfa5f21fe3633a6d6b0fa611a86536d45cb9012f/skills/library/learned/common.py#L84) 直接将夹爪命令写入仿真，[worker](https://github.com/PIControlLab/mobile_manipulation/blob/cfa5f21fe3633a6d6b0fa611a86536d45cb9012f/skills/ros2/worker.py#L121) 在两次技能调用之间从上下文恢复命令。旧值可能导致抓取后松手。若复现实验确认该问题，停止仿真后可在项目根目录试用[单行补丁](../patches/ppo-gripper.patch)，再重启验证。补丁只做过可应用性检查，未默认修改子模块。

```bash
git -C vendor/mobile_manipulation apply --check ../../patches/ppo-gripper.patch
git -C vendor/mobile_manipulation apply ../../patches/ppo-gripper.patch
```

使用补丁后，子模块会显示本地修改。记录试验是否打了补丁。需要撤销这一处修改时使用 `git -C vendor/mobile_manipulation apply -R ../../patches/ppo-gripper.patch`。
