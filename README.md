# Mobile Panda Agent

用中文给移动机械臂下达任务，逐步调用导航、抓放和抽屉技能，按环境反馈判断任务是否完成。规划器采用 [ReAct](https://arxiv.org/abs/2210.03629) 的动作观测循环，参考 [PARTNR 单机器人规划](https://github.com/facebookresearch/partnr-planner/blob/main/habitat_llm/conf/baselines/single_agent_zero_shot_react_summary.yaml) 管理状态、工具和任务顺序。执行端保留 [课程 MuJoCo 仿真](https://github.com/PIControlLab/mobile_manipulation/tree/cfa5f21fe3633a6d6b0fa611a86536d45cb9012f)。

[架构与接口](docs/architecture.md) · [四人分工和首个 PR](docs/team.md) · [Ubuntu 22.04 与 Humble 配置](docs/humble.md)

## 五分钟离线演示

使用 Python 3.10 或更高版本。在仓库根目录执行即可，离线模式只用标准库。私有仓库的组员需要先获得访问权限。

```bash
git clone --recurse-submodules https://github.com/Yozakur4/mobile-panda-agent.git
cd mobile-panda-agent
python3 -m unittest discover -v
python3 -m panda_agent "把梨放到玄关台A区" --inject miss
```

最后一条命令模拟第一次空抓。预期动作如下。

```text
navigate  到达玄关台
pick      第一次空抓
reset_arm 复位
pick      重新抓起梨
place     释放，复核落点与邻物
```

默认后端 `mock` 只模拟课程消息，默认规划器 `rule` 通过确定性规则选择动作。这样四个人即使没有 ROS、GPU 和模型密钥也能验证接口。输出为逐行 JSON，`finish.success` 是本次目标判定。退出码 0 表示成功，1 表示任务未完成，2 表示参数、环境或接口异常。

## 先跑哪几条命令

| 目的 | 在项目根目录运行 | 预期现象 |
|---|---|---|
| 对照组 | `python3 -m panda_agent "把梨放到玄关台A区" --mode once --inject miss` | 在第 2 步停止，退出码 1 |
| 反馈恢复 | `python3 -m panda_agent "把梨放到玄关台A区" --mode react --inject miss` | 第 5 步完成 |
| 顺序约束 | `python3 -m panda_agent "打开上层抽屉然后关好"` | 依次导航、开、关 |
| 识别假成功 | `python3 -m panda_agent "把柠檬放到B区" --inject false-success` | 回执成功，环境未达标，判失败 |
| 访问地点 | `python3 -m panda_agent "去玄关台" --inject reject` | 首条命令被拒绝，后续重新导航 |

### 用户偏好和双策略

```bash
python3 -m panda_agent "以后把梨放到A区" --user demo
python3 -m panda_agent "收纳梨" --user demo --correct B
python3 -m panda_agent "收纳梨" --user demo
python3 -m panda_agent "把梨放到B区" --strategy ucb
python3 -m panda_agent "把梨放到B区" --strategy ucb
```

在同一数据库中，第二条临时改去 B 区，第三条仍去 A 区。首次使用 UCB 时依次探索传统策略和 PPO，后续根据统计选择。`--db` 默认为 `runs/agent.sqlite3`。统计按后端、模式、规划器、注入方式、物体和区域隔离。离线成功率只用来测试统计代码，不能当成物理仿真数据。

### 接入大模型

`--planner llm` 使用兼容 Chat Completions 的服务。设置 `PANDA_CHAT_URL` 为包含路径的完整 HTTPS 端点或本地 HTTP 端点，`PANDA_MODEL` 为模型名。需要认证时通过环境变量 `PANDA_API_KEY` 提供密钥。不要把密钥提交到仓库。开启此模式会将任务信息、相关场景状态和近期动作记录发往选定的服务。

```bash
# 示例仅适用于已在此地址启动且提供对应模型的本地服务
export PANDA_CHAT_URL=http://127.0.0.1:8000/v1/chat/completions
export PANDA_MODEL=local-model
python3 -m panda_agent "把梨放到玄关台A区" --planner llm --mode react
```

模型只能选择程序列出的动作。程序构造坐标、下发指令并判定成功。`once` 一次生成整条计划，`react` 每步根据最新状态和反馈选择一个动作。未配置服务时会明确报错，不会静默改用规则。

### 接入老师的 ROS 2 仿真

按 [Humble 配置与验证指南](docs/humble.md) 完成首次安装。新开两个 Bash 终端，各自进入项目根目录。每次独立试验从重新启动的场景开始。

```bash
# 终端一
source scripts/setup_humble.bash
ros2 launch mobile_panda_bridge simulation.launch.py viewer:=false
```

```bash
# 终端二，等待 Scene ready
source scripts/setup_humble.bash
/usr/bin/python3 -m panda_agent "去玄关台" --backend ros
```

再验证 `"把梨放到玄关台A区"`。需要保存轨迹时，将标准输出重定向到 `runs/` 中的 `.jsonl` 文件。后端只面向课程仿真。`--inject` 仅适用于离线演示。ROS 超时后动作仍可能继续执行，先确认仿真状态再操作。PPO 试验前请看[夹爪同步说明](docs/architecture.md#ppo-夹爪同步)。

## 当前范围

| 已实现的框架 | 留给组员的验证与扩展 |
|---|---|
| 单机器人状态摘要、技能白名单、动作前后复核、规则和模型两种决策入口 | 扩展物体与地点、动态规划多个子目标、接入实际模型并留存对照结果 |
| 玄关台移放梨或柠檬、厨房中间上层抽屉开关、ROS 2 客户端 | Ubuntu 联调、避障、自研抽屉内取物和中转操作 |
| 任务执行前改口、SQLite 偏好、两种移放策略与 UCB、离线异常注入 | 实时多轮交互、仿真内可重复扰动、分场景策略曲线 |

离线测试覆盖协议、反馈、时序和记忆。课程仿真和在线模型尚未实测。本仓库借鉴论文设计，未复现 PARTNR 的 Habitat 基准成绩。

## 协作约定

每人从最新 `main` 建功能分支，按[分工表](docs/team.md)提 PR，提交复现命令和测试结果。主仓库只跟踪课程子模块的提交号，自研代码放在 `panda_agent/`。已有克隆可运行 `git submodule update --init --recursive`。不要把本机虚拟环境、模型密钥、数据库和课程任务书上传到 Git。
