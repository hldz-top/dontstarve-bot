#!/usr/bin/env python3
"""统一技能契约。生产模式禁止调试截图。

BOT_MODE 每次调用现读环境变量，默认 prod。debug 才允许走截图定位。
"""
import os
from dataclasses import dataclass, field, asdict


def bot_mode():
    return (os.environ.get("BOT_MODE") or "prod").strip().lower() or "prod"


def is_debug():
    return bot_mode() == "debug"


def assert_debug(purpose):
    """prod 下任何调试截图入口都必须炸，不许静默放行。"""
    if not is_debug():
        raise RuntimeError("prod 模式禁止调试截图: %s" % (purpose or ""))


@dataclass
class SkillResult:
    ok: bool
    code: str
    delta: dict = field(default_factory=dict)
    cost_s: float = 0.0
    reason: str = ""
    retryable: bool = False
    next_panel: str | None = None

    def to_dict(self):
        d = asdict(self)
        return d


class SkillRegistry:
    """按名称注册、查询标准技能。同名后注册覆盖先注册。"""

    def __init__(self):
        self._skills = {}

    def register(self, name, skill=None):
        if skill is None:
            skill = name
            name = getattr(skill, "name", None)
        if not name:
            raise ValueError("技能没有名字")
        self._skills[str(name)] = skill
        if getattr(skill, "name", None) in (None, ""):
            try:
                skill.name = str(name)
            except Exception:
                pass
        return skill

    def get(self, name):
        return self._skills.get(name)

    def names(self):
        return sorted(self._skills)

    def __contains__(self, name):
        return name in self._skills
