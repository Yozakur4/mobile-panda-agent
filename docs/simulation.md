# 课程仿真与技能验收

B 负责确认仿真能启动、读到新状态、获得技能回执，并从同一初始场景分别开到玄关台和厨房抽屉。C 在该环境验证传统抓放、抽屉开关和后续自研取物。D 用同一套判据复核 PPO 移放。以下是待执行的验收步骤，尚无目标机实测结果。

## 离线检查

在主仓库根目录使用 Python 3.10 或更高版本。无需 ROS、模型密钥或 GPU。

```bash
python3 -m unittest -v tests.test_ros_backend tests.test_course_contract
python3 -m unittest -v tests.test_skills
```

第一组检查回执匹配、超时和课程状态字段，缺少课程子模块时会跳过课程契约测试。第二组验证停靠位、抓空、释放后滚动、持物关屉和 PPO 工作区限制。它们都不能证明机械臂在真实仿真中能到达目标。

## B 独立验证 ROS 2 与两处停靠位

先按 [Humble 指南](humble.md)完成安装与 `teleop_check`。该检查会移动机器人。退出原仿真，打开两个 Bash 终端，各自进入主仓库根目录。以下检查只使用课程接口，不需要等待 A 的规划器或 D 的推荐工具。

**终端一** 每次开始独立试验都按 Ctrl+C 结束上一次仿真，等进程退出后重新执行第二行。等到日志出现 `Scene ready` 再操作终端二。

```bash
source scripts/setup_humble.bash
ros2 launch mobile_panda_bridge simulation.launch.py viewer:=false
```

**终端二** 建立记录目录，定义只读的状态采样函数，再测试手臂复位。每轮试验用新的目录保存记录。

```bash
source scripts/setup_humble.bash
mkdir -p runs
out=$(mktemp -d runs/sim-XXXXXX)
echo "$out"
panda_snapshot() {
    /usr/bin/python3 - "$out/$1.json" <<'PY'
from contextlib import closing
import json
from pathlib import Path
import sys
from panda_agent.ros_backend import RosBackend
from panda_agent.world import World

with closing(RosBackend(timeout=30)) as backend:
    raw = backend.observe()
state = World.read(raw)
Path(sys.argv[1]).write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
print(raw["trajectory"], raw["steps"], state.base, state.width, state.drawer)
PY
}
panda_snapshot initial
ros2 run mobile_panda_bridge run_skill reset_arm | tee "$out/reset_arm.json"
```

`initial.json` 应包含 `base_pose`、`objects`、`tcp_pose`、`articulations` 和两指位置 `gripper_width`。终端依次显示场景编号、物理步数、底盘位姿、两指开口之和与抽屉开度。复位回执应为 `"success": true`。手臂复位不会恢复整个场景。

**第一次重启后**，在终端二单独验证玄关台。课程导航只做直线反馈控制，不自动绕障。

```bash
panda_snapshot console-before
ros2 run mobile_panda_bridge run_skill navigate --param target='[-2.95,-1.15,3.1416]' | tee "$out/console-result.json"
panda_snapshot console-after
```

**第二次重启后**，在终端二从默认起点验证厨房中间上层抽屉。

```bash
panda_snapshot drawer-before
ros2 run mobile_panda_bridge run_skill navigate --param target='[-1.15,1.83,1.989]' | tee "$out/drawer-result.json"
panda_snapshot drawer-after
```

最后读取两份导航回执和四帧原始状态。坐标采用 `map`，距离单位为米，角度单位为弧度。检查时将朝向差折回一个周期，避免把 π 和 −π 误判为不同方向。

```bash
/usr/bin/python3 - "$out" <<'PY'
import json, math, sys
from pathlib import Path
from panda_agent.world import DOCKS, World

def read(name):
    return json.loads((Path(sys.argv[1]) / f"{name}.json").read_text())

for dock in ("console", "drawer"):
    before, after = (read(f"{dock}-{tag}") for tag in ("before", "after"))
    state = World.read(after)
    target = DOCKS[dock]
    distance = math.dist(state.base[:2], target[:2])
    angle = abs(math.remainder(state.base[2] - target[2], 2 * math.pi))
    fresh = before["trajectory"] == after["trajectory"] and after["steps"] > before["steps"]
    passed = fresh and read(f"{dock}-result")["success"] is True and state.at(dock)
    print(dock, f"误差 {distance:.3f} m 和 {angle:.3f} rad", "通过" if passed else "未通过")
PY
```

两次均须获得成功回执，平面误差小于 5 cm，朝向误差小于 0.08 rad。B 将启动命令、环境版本和上述目录交给 C、D。若超时，先检查仿真终端，原技能可能仍在执行。避免重发或启动第二个控制客户端。

## C 传统技能与 D 的 PPO 对照

每条命令均在重启后的独立场景执行。终端二沿用上面的环境和 `out` 目录。先让 C 检查 A 区抓放和上层抽屉开关，再由 C、D 在相同 B 区初值下比较传统与 PPO 两条路径。四条命令分别执行，切勿整段连续粘贴。

| 试验 | 终端二运行的命令 |
|---|---|
| 传统抓放 | `/usr/bin/python3 -m panda_agent "把梨放到玄关台A区" --backend ros --strategy classical > "$out/pear-A.jsonl"` |
| 抽屉开关 | `/usr/bin/python3 -m panda_agent "打开上层抽屉然后关好" --backend ros > "$out/cycle.jsonl"` |
| B 区传统 | `/usr/bin/python3 -m panda_agent "把梨放到B区" --backend ros --strategy classical > "$out/classical-B.jsonl"` |
| B 区 PPO | `/usr/bin/python3 -m panda_agent "把梨放到B区" --backend ros --strategy ppo > "$out/ppo-B.jsonl"` |

[课程话题](https://github.com/PIControlLab/mobile_manipulation/blob/cfa5f21fe3633a6d6b0fa611a86536d45cb9012f/docs/ros2_interface.md)均使用 `/mobile_panda/` 前缀。下方是 `skill_request` 和 `skill_result` 的示意载荷，均封装为 `std_msgs/msg/String`。课程 `run_skill` 终端只打印结果摘要。Agent 为每次实际请求生成唯一编号，只采信同一编号的回执。

```jsonl
{"request_id":"demo-01","name":"pick","params":{"object":"pear"}}
{"request_id":"demo-01","success":true,"message":"pick(pear) done","info":{}}
```

- **抓取** 对比前后 `state`，要求同一物体抬升至少 4.5 cm、靠近末端且夹爪未完全张开。状态没有直接提供持物标志，须同时核对技能回执。
- **释放** A 区目标为 `(-3.40, -1.00)`，B 区候选目标为 `(-3.31, -1.31)`。传统 `place` 指定 `frame="map"`。检查已松爪、台面高度合理、水平误差不超过 4 cm、连续两帧位移小于 1 cm、指定邻物位移不超过 2 cm。
- **抽屉** 只测 `kitchen_counter.middle_slide_top`。先验证开度至少 20 cm，再验证距零位不超过 3 cm。关屉前确认空手。仅凭最终处于关闭状态不能证明先开后关。
- **PPO** [适配器](../panda_agent/ppo_adapter.py)只构造参数。A 在实际发送前复核状态，统一经 B 的后端执行。B 区对照另用训练停靠位 `(-2.78, -1.43, π)`。只选玄关台上位于 x ∈ [−3.46, −3.30]、y ∈ [−1.62, −1.26] 的梨或柠檬，先确认目标区无邻物占用。抓取调用 `rl_pick_move(object, goal=[x,y,1.068])`，放置调用 `rl_place(target=[x,y])`。两步合为一次移放。课程策略使用 45 维观测和 8 维动作，见[训练定义](https://github.com/PIControlLab/mobile_manipulation/blob/cfa5f21fe3633a6d6b0fa611a86536d45cb9012f/skills/library/learned/tasks.py)。若抓后松手，记录回执和两指开口，检查[夹爪同步候选补丁](../patches/ppo-gripper.patch)。补丁默认未应用，B 区可达性与补丁效果仍需验证。

## C 自研抽屉取物的拟议接口

目前没有注册 `pick_from_drawer`，不能向仿真发送该技能。课程 [pick](https://github.com/PIControlLab/mobile_manipulation/blob/cfa5f21fe3633a6d6b0fa611a86536d45cb9012f/skills/library/pick.py) 适用桌面抓取，[close](https://github.com/PIControlLab/mobile_manipulation/blob/cfa5f21fe3633a6d6b0fa611a86536d45cb9012f/skills/library/articulate.py) 要求空手。首轮先用一个抽屉和一种物品验证以下约定。

| 交接项 | 拟议内容 |
|---|---|
| D 提供初值 | 固定物体名、抽屉内初始位姿和试次编号。记录开屉前后物体相对抽屉的位置 |
| C 定义参数 | `object`、`articulation`、`joint`。先绑定厨房中间上层抽屉，接近与退出轨迹由技能计算 |
| C 核对前置条件 | 底盘到位，空爪，抽屉已打开，物体在标定的可达区，退出通道无碰撞 |
| C 返回证据 | 沿用 `success/message/info`。记录同一物品抬升量、离开抽屉边界、夹爪开度及抽屉剩余开度，区分不可达、空抓、掉落和退出受阻 |
| A 与 D 联调 | 先开屉、取物、暂放、空手关屉，再重抓同一物品、运送和最终放置。逐步记录编号与反馈，暂放成功不能计为最终完成 |

C 须按厨房实际台面高度标定暂放点，验证关屉动作不会碰到暂放物，再验证能重新抓起。玄关台的 0.918 m 高度和 A、B 区坐标不适用于厨房暂放。
