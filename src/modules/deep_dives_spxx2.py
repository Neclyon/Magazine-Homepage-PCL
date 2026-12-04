"""SPXX v2 排的帖子

和 v1 同一套落款，但不再往正文里插 Discuz 附件提示块，也没有【原帖地址】那行；
正文结构和 v1 基本一致，图片已经是干净的 img。
"""

from __future__ import annotations

import re

from deep_dives_base import BaseParser


class SPXXV2(BaseParser):
    name = "SPXX v2"

    MARKER = re.compile(r"SPXX\s*v\s*2", re.I)

    def matches(self, text: str) -> bool:
        return bool(self.MARKER.search(text))
