"""Run the pinned course serializer with a tiny scene stub, no MuJoCo needed."""
from array import array
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from panda_agent.world import World, DRAWER
from panda_agent.mock_backend import MockBackend

COURSE = Path(__file__).resolve().parents[1] / "vendor/mobile_manipulation"


@unittest.skipUnless((COURSE / "skills/catalog.json").exists(), "run git submodule update --init")
class CourseContractTests(unittest.TestCase):
    def test_worker_snapshot_and_gripper_units(self):
        with patch.object(sys, "path", [str(COURSE), *sys.path]):
            from skills.ros2.worker import Simulation
        raw = MockBackend().observe()
        pose = ([0.0, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0])
        scene = SimpleNamespace(
            chassis=0, root=1, objects={"pear": 2}, pose=lambda body: pose, tcp_pose=lambda: pose,
            joint_positions=lambda: array("d", [0.01, 0.02]),
            joint_velocities=lambda: array("d", [0.0, 0.0]),
            articulation_positions=lambda: raw["articulations"])
        messages = []
        worker = SimpleNamespace(scene=scene, images_step=0, images={}, steps=0, trajectory=1,
                                 args=SimpleNamespace(base="wheels"), joint_names=[], sim_time=0,
                                 send=lambda kind, **msg: messages.append(msg))
        Simulation.snapshot(worker)
        state = World.read(json.loads(json.dumps(messages[0])))
        self.assertAlmostEqual(state.width, 0.03)

    def test_drawer_and_console_objects_exist(self):
        data = json.loads((COURSE / "assets/mujoco_kitchen/scene.json").read_text())
        joints = {a["name"]: [link["joint"]["name"] for link in a["links"] if "joint" in link]
                  for a in data["articulations"]}
        self.assertIn(DRAWER["joint"], joints[DRAWER["articulation"]])
        actors = {actor["name"] for actor in data["actors"] if actor["movable"]}
        self.assertTrue({"pear", "lemon"} <= actors)
