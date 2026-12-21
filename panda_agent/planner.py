"""Language interface and small planners. The model may select names, never code."""
import json
import os
import re
from dataclasses import asdict, replace
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from .world import Goal, ITEMS, ZONES


def parse_task(text: str, llm=None) -> Goal:
    """Recognize the starter scenarios. Reject unsupported requests instead of guessing."""
    text = re.sub(r"[\s，。！,!]", "", text).removeprefix("请").removeprefix("帮我")
    if text in ("去玄关台", "到玄关台附近", "去玄关台附近", "移动到玄关台"):
        return Goal("visit")
    drawer = re.fullmatch(r"(打开|关上|关闭)(?:厨房)?(?:中间)?上层抽屉(然后关好|再关上|再关好)?", text)
    if drawer and (not drawer[2] or drawer[1] == "打开"):
        return Goal("cycle" if drawer[2] else "open" if drawer[1] == "打开" else "close")
    move = re.fullmatch(
        r"(以后)?(?:这次)?(?:把|将)?(?:收纳)?(梨|柠檬)(?:都)?(?:收纳|放|移)?(?:到|在)?(?:玄关台)?([ABab])区", text)
    if move:
        return Goal("remember" if move[1] else "move", ITEMS[move[2]], move[3].upper())
    store = re.fullmatch(r"收纳(梨|柠檬)", text)
    if store:
        return Goal("move", ITEMS[store[1]])
    if llm:
        return llm.interpret(text)
    raise ValueError("未识别任务。可试「把梨放到玄关台A区」「打开上层抽屉然后关好」「去玄关台」。")


def resolve(goal, preferences, user, correction=None):
    if correction and goal.kind != "move":
        raise ValueError("只有移放任务支持本轮改目的地")
    if goal.kind == "move":
        zone = preferences.resolve(user, goal.item, correction or goal.zone or None)
        if zone not in ZONES:
            raise ValueError("没有默认收纳位置，请明确指定玄关台 A区 或 B区")
        return replace(goal, zone=zone)
    return goal


class ChatPlanner:
    """Optional chat-completions-compatible endpoint. No model call in offline mode."""

    def __init__(self):
        self.url = os.environ.get("PANDA_CHAT_URL", "")
        self.model = os.environ.get("PANDA_MODEL", "")
        endpoint = urlparse(self.url)
        local = endpoint.hostname in ("localhost", "127.0.0.1", "::1")
        if not (self.model and endpoint.hostname and
                (endpoint.scheme == "https" or (local and endpoint.scheme == "http"))):
            raise ValueError("请设置 PANDA_CHAT_URL（HTTPS 或本地 HTTP）和 PANDA_MODEL")

    def _ask(self, instruction, data):
        headers = {"Content-Type": "application/json"}
        if key := os.environ.get("PANDA_API_KEY"):
            headers["Authorization"] = f"Bearer {key}"
        messages = [{"role": "system", "content": instruction + " 只输出 JSON，不要附加解释。"},
                    {"role": "user", "content": json.dumps(data, ensure_ascii=False, allow_nan=False)}]
        payload = json.dumps({"model": self.model, "messages": messages}).encode()
        with urlopen(Request(self.url, data=payload, headers=headers), timeout=30) as response:
            body = json.load(response)
        try:
            obj = json.loads(body["choices"][0]["message"]["content"])
            if not isinstance(obj, dict):
                raise ValueError("模型未返回 JSON 对象")
            return obj
        except (KeyError, TypeError, IndexError, ValueError) as exc:
            raise ValueError("模型响应格式无效，未下发动作") from exc

    def interpret(self, text):
        result = self._ask(
            '把任务转成 {"kind":"move","item":"pear","zone":"A"}。'
            'move 只允许玄关台上的 pear 梨或 lemon 柠檬移到玄关台 A/B 区，省略目的地时 zone 为 ""。'
            'visit 仅限去玄关台，open/close/cycle 仅限开/关/先开后关厨房中间上层抽屉，'
            '非移放只返回 kind。不支持的任务、持久化要求或有歧义返回 {}。', {"task": text})
        kind = result.get("kind")
        if kind in ("visit", "open", "close", "cycle") and len(result) == 1:
            return Goal(kind)
        if (kind == "move" and result.get("item") in ITEMS.values()
                and result.get("zone") in ("", *ZONES) and len(result) == 3):
            return Goal(**result)
        raise ValueError("无法映射到当前支持的任务")

    def decide(self, goal, summary, options, history, once):
        request = ('一次性规划所有动作，按顺序返回 {"actions":["navigate","pick","place"]}。'
                   if once else '依据最新观测和执行反馈只选择一个动作，返回 {"actions":["pick"]}。')
        result = self._ask(
            "你控制一台移动机械臂。只从 options 选择技能名，移动到指定停靠位后才能操作。"
            "move 要先抓后放，cycle 要先开后关，reset_arm 可用于空抓后复位。" + request,
            {"goal": asdict(goal), "dock": goal.dock, "observation": summary,
             "options": options, "history": history[-6:]})
        actions = result.get("actions")
        if (not isinstance(actions, list) or not 1 <= len(actions) <= (12 if once else 1)
                or any(a not in options for a in actions)):
            raise ValueError("模型输出超出允许的动作集合或步数")
        return actions

    def select_strategy(self, goal, summary, options, advice):
        """Only the high-level Agent can choose to consult or override the tool."""
        result = self._ask(
            '为整次台面移放选择一种策略。仅从 options 选取，classical 是传统控制，ppo 是预训练策略。'
            '若提供 consult 可先查询一次 UCB。advice 仅作参考，可改选另一种可行策略。'
            '返回 {"strategy":"classical","reason":"简短说明选择依据"}。',
            {"goal": asdict(goal), "observation": summary, "options": options, "advice": advice})
        strategy, reason = result.get("strategy"), result.get("reason")
        if strategy not in options or not isinstance(reason, str) or not reason.strip():
            raise ValueError("模型返回的策略不在候选范围内或缺少选择原因")
        return strategy, reason.strip()
