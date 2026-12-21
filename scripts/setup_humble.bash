# 在 Bash 中用 source 加载，只影响当前终端。
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    echo '请在项目根目录执行 source scripts/setup_humble.bash' >&2
    exit 1
fi
if [[ -n "${ROS_DISTRO:-}" && "$ROS_DISTRO" != humble ]]; then
    echo "已加载 ROS ${ROS_DISTRO}，请在未加载其他 ROS 发行版的 Bash 终端中重试。" >&2
    return 1
fi

_panda_root="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)" || return 1
_panda_root+="/vendor/mobile_manipulation"
for _panda_file in \
    "$_panda_root/skills/ros2/worker.py" \
    /opt/ros/humble/setup.bash \
    "$_panda_root/.venv/bin/python" \
    "$_panda_root/assets/mujoco_menagerie/franka_emika_panda/panda.xml" \
    "$_panda_root/ros2_sim_ws/install/local_setup.bash"; do
    if [[ ! -s "$_panda_file" ]]; then
        echo "缺少 ${_panda_file}，请按 docs/humble.md 完成首次配置。" >&2
        unset _panda_root _panda_file
        return 1
    fi
done
unset _panda_file

if ! source /opt/ros/humble/setup.bash || ! source "$_panda_root/ros2_sim_ws/install/local_setup.bash"; then
    unset _panda_root
    return 1
fi
export MOBILE_PANDA_ROOT="$_panda_root"
export MOBILE_PANDA_SIM_PYTHON="$_panda_root/.venv/bin/python"
unset _panda_root
