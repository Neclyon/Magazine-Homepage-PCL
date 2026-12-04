"""SPXXKLP 用户脚本排的帖子

结构特征：正文顶部有 AI 速览卡片（.klpai）、底部跟一张作者头像和 SPXXKLP 落款，
图片都指向 minecraft.net，不带论坛附件那套东西。
"""

from __future__ import annotations

import re

from deep_dives_base import BaseParser


class SPXXKLP(BaseParser):
    name = "SPXXKLP"

    MARKER = re.compile(r"SPXX\s*KLP", re.I)
    EXTRA_NOISE = re.compile(
        r"^(?:想了解更多游戏资讯|苦力怕论坛 - 游戏资讯版块|【?转载请注明)", re.I)

    def matches(self, text: str) -> bool:
        return bool(self.MARKER.search(text))
