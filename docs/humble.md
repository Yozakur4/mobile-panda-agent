# 在 Ubuntu 22.04 上用 ROS 2 Humble 运行课程仿真

面向 **x86_64、系统 Python 3.10、已安装 ROS 2 Humble Desktop** 的电脑。课程任务书和[课程仓库](https://github.com/PIControlLab/mobile_manipulation/blob/cfa5f21fe3633a6d6b0fa611a86536d45cb9012f/README.md)指定 Ubuntu 24.04 和 Jazzy。本文提供 Humble 开发环境的适配步骤，尚未在目标机实测构建与仿真联调。验收前请在课程指定环境复测。

## 首次配置

打开 Bash，退出 Conda 或其他虚拟环境。若终端已加载其他 ROS 发行版，请换到干净的 Bash 终端。以下命令从 **主仓库 `mobile-panda-agent/`** 开始，后文各终端也从这里开始。

```bash
uname -m
/usr/bin/python3 --version
source /opt/ros/humble/setup.bash
echo "$ROS_DISTRO"
```

依次确认输出为 `x86_64`、`Python 3.10.x` 和 `humble`。安装缺少的系统包并检验 ROS 的 Python 模块。

```bash
sudo apt update
sudo apt install git python3-venv python3-colcon-common-extensions \
  ros-humble-tf2-ros-py ros-humble-robot-state-publisher \
  ros-humble-joint-state-publisher ros-humble-launch-ros libegl1 libgl1
/usr/bin/python3 -c 'import rclpy, launch_ros, ament_index_python; from tf2_ros import TransformBroadcaster'
git submodule update --init --recursive
```

在同一终端创建仿真环境、下载 Panda 模型并构建 ROS 工作区。括号中的命令在子 Shell 中执行，遇错即停，结束后仍在主仓库根目录。

```bash
(
  set -e
  cd vendor/mobile_manipulation
  /usr/bin/python3 -m venv .venv
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -r requirements.txt
  .venv/bin/python -m pip check
  .venv/bin/python scripts/download_menagerie.py
  test -s assets/mujoco_menagerie/franka_emika_panda/panda.xml
  cd ros2_sim_ws
  colcon build --symlink-install
)
```

确认 `mobile_panda_description` 和 `mobile_panda_bridge` 两个包均构建成功。换电脑时在目标机重新创建虚拟环境和构建工作区。

## 启动仿真并检查控制接口

**终端一** 启动仿真。等日志出现 `Scene ready` 后保持运行。在图形桌面上想看 MuJoCo 窗口，可去掉 `viewer:=false`。

```bash
source scripts/setup_humble.bash
ros2 launch mobile_panda_bridge simulation.launch.py viewer:=false
```

**终端二** 检查相机、场景、位姿、关节及底盘、机械臂、夹爪的控制响应。

```bash
source scripts/setup_humble.bash
ros2 run mobile_panda_bridge teleop_check
```

看到 `"passed": true` 表示基础接口通过。这个测试会移动机器人，也没有调用技能库。

## 重启后单独验证技能

**终端一** 按 Ctrl+C 停止仿真，等进程退出后重新启动，恢复初始场景。

```bash
ros2 launch mobile_panda_bridge simulation.launch.py viewer:=false
```

再次看到 `Scene ready` 后，在**终端二**运行一条复位技能。

```bash
ros2 run mobile_panda_bridge run_skill reset_arm
```

看到 `"success": true` 表示该技能请求和结果能往返，手臂复位成功。若失败，记录终端二的 `message` 和终端一的报错。导航、抓放和抽屉操作仍需分别验证。开始 Agent 实验前建议再次重启仿真，回到主仓库按 [README](../README.md) 操作。

## 工作目录与限制

- 每个新终端都要单独 `source scripts/setup_humble.bash`。在其他目录时可用脚本的绝对路径加载。脚本按自身位置定位子模块，设置 `MOBILE_PANDA_ROOT` 和 `MOBILE_PANDA_SIM_PYTHON`，不会切换当前目录或修改 `~/.bashrc`。
- ROS 节点使用系统 Python，MuJoCo 子进程使用子模块内的 `.venv`。无需激活该环境。请跳过课程仓库里的 `setup.sh`，它写死了 Jazzy 和另一处仓库路径。
- 子模块内的命令应先切换到 `vendor/mobile_manipulation/`，从那里执行 `cd ../..` 可返回主仓库。不要在同一仿真上同时运行手动测试和 Agent。
- 无窗口模式仍需用 EGL 渲染相机。启动时报 EGL 错误，请先检查显卡驱动和 EGL 支持。Apple 芯片上的 ARM64 虚拟机不在本文适配范围内，课程锁定的 `mplib==0.1.1` 缺少对应的 Linux ARM64 预编译包。
