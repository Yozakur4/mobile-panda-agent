# Mobile Panda Agent

用中文指令驱动差速底盘和 Franka Panda 完成导航、抓放与开关抽屉。采用 [ReAct](https://arxiv.org/abs/2210.03629) 的逐步反馈循环，参考 [PARTNR](https://github.com/facebookresearch/partnr-planner/blob/main/habitat_llm/conf/baselines/single_agent_zero_shot_react_summary.yaml) 的场景摘要与顺序约束，执行端沿用[课程 MuJoCo 仿真](https://github.com/PIControlLab/mobile_manipulation/tree/cfa5f21fe3633a6d6b0fa611a86536d45cb9012f)。

**第 4 版分工** 由 A 维护唯一的 Agent。D 的 UCB 工具返回策略建议。是否咨询、是否改选和是否下发都由 A 决定。

[四人分工与首个 PR](docs/team.md) · [A/D 接口与验收](docs/interfaces.md) · [架构与判据](docs/architecture.md) · [B/C 仿真步骤](docs/simulation.md) · [Humble 配置](docs/humble.md)

## 第一次运行

Python 3.10 及以上。离线模式只用标准库，不需要 ROS、GPU、模型密钥或联网调用。进入目录后运行下面的测试和演示。

```bash
git clone --recurse-submodules https://github.com/Yozakur4/mobile-panda-agent.git
cd mobile-panda-agent
python3 -m unittest discover -v
python3 -m panda_agent "把梨放到玄关台A区" --inject miss
python3 -m examples.handoff | python3 -m panda_agent.evaluation -
```

已有仓库请在最新主分支执行 `git submodule update --init --recursive`。缺少子模块时课程契约测试会跳过。

第一条演示依次执行导航、空抓、复位、重抓和放置，最后一行 `finish.success` 为 true。改用 `--mode once` 会在第 2 步停止。第二条演示生成 9 次离线任务并汇总为 7 组。查看 `shift` 组，预期 1 次改选，传统抓放尝试 2 次，PPO 尝试 0 次。

## 每个人从哪里开始

| 人员 | 主要入口 | 立即可跑 |
|---|---|---|
| A · 决策、对话与恢复 | [执行循环](panda_agent/agent.py)、[工具选择](panda_agent/tool_registry.py)、[试次与日志](panda_agent/trial.py) | `python3 -m unittest tests.test_decision tests.test_agent` |
| B · 环境与接口 | [ROS 后端](panda_agent/ros_backend.py)、[状态](panda_agent/world.py) | `python3 -m unittest tests.test_ros_backend tests.test_course_contract` |
| C · 传统抓放与抽屉 | [技能及物理判据](panda_agent/tools.py) | `python3 -m unittest tests.test_skills` |
| D · 推荐、PPO 与评测 | [UCB](panda_agent/strategy.py)、[PPO](panda_agent/ppo_adapter.py)、[评测](panda_agent/evaluation/) | `python3 -m unittest tests.test_strategy_tool tests.test_evaluation` |

共享 [TrialContext 和 StrategyTool](panda_agent/contracts.py)。修改公共接口前，双方先用 [A/D 集成用例](tests/test_handoff.py) 对齐行为。工作分支、各自的首个交付和联调次序见[分工表](docs/team.md)。

## 复现一次 Agent 改选

以下命令每次创建独立目录，避免已有数据改变推荐顺序。两个试次共用同一份临时实验数据。第二次查询推荐 PPO，复核时物体已经移出 PPO 工作区，A 改用传统抓放。只有实际执行的策略更新一次。

```bash
mkdir -p runs
out=$(mktemp -d runs/decision-XXXXXX)
for n in 1 2; do
  python3 -m panda_agent "把梨放到B区" --strategy ucb --inject shift \
    --db "$out/agent.sqlite3" >> "$out/trials.jsonl"
done
python3 -m panda_agent.evaluation "$out/trials.jsonl"
```

`--inject` 仅适用于 mock。支持 `none`、`miss`、`reject`、`timeout`、`false-success`、`shift`。`--scenario` 是统计标签，不会移动场景物体。命令行退出码 0 表示完成，1 表示未完成，2 表示参数、环境或接口错误。结果未知时以 `finish.outcome` 为准。

## 四组策略实验

在玄关台 B 区共同工作区内，固定同一物体与初始条件比较完整移放。`--mode once|react` 单独控制一次规划或逐步反馈。对比模型选策略时，两组使用相同模型、场景和预算。

| 运行参数 | 决策行为 |
|---|---|
| `--strategy classical` | 固定传统抓放，默认 |
| `--strategy ppo` | 固定课程预训练 PPO，条件不满足时停止 |
| `--planner llm --strategy llm` | 模型从可行策略自主选择，没有推荐工具 |
| `--planner llm --strategy ucb` | 模型可直接选择，也可咨询一次再决定 |
| `--planner rule --strategy ucb` | 离线验证用规则策略，有两种可行方案时咨询，复核后决定 |

模型通过兼容 Chat Completions 的服务接入。设置 `PANDA_CHAT_URL` 为完整 HTTPS 端点或本地 HTTP 端点，`PANDA_MODEL` 为模型名，认证信息按需放在 `PANDA_API_KEY`。该模式会将任务、相关场景摘要、近期动作或推荐信息发送到所选服务。配置缺失时会报错。

## 记忆与仿真

```bash
python3 -m panda_agent "以后把梨放到A区" --user demo
python3 -m panda_agent "收纳梨" --user demo --correct B
python3 -m panda_agent "收纳梨" --user demo
```

三次启动默认共用 `runs/agent.sqlite3`。第二条临时改 B 区，第三条仍使用长期默认 A 区。偏好写入不触发机器人动作。

按 [Humble 配置](docs/humble.md)安装环境并构建子模块。在两个 Bash 终端分别进入仓库根目录。

```bash
# 终端一
source scripts/setup_humble.bash
ros2 launch mobile_panda_bridge simulation.launch.py viewer:=false

# 终端二，等 Scene ready
source scripts/setup_humble.bash
/usr/bin/python3 -m panda_agent "去玄关台" --backend ros
```

**验证边界** 已有离线执行、策略推荐和评测框架。模型调用使用替代响应测试，ROS 2 Humble 目标机、在线模型与 PPO 物理表现待实测。真实仿真干扰、抽屉取物与中转、多轮执行中改口、长程独立复核仍需按分工开发。不要将密钥、个人配置、数据库、运行日志或课程任务书提交到仓库。
