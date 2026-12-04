"""早期 SPXX 用户脚本排的帖子（MCBBS 时期那一套）

结构特征：图片走 Discuz 附件，每张图后面跟一个隐藏的鼠标提示块
`.aimg_tip`，里面是「文件名 (xx KB, 下载次数: n) / 下载附件 / 上传时间」。
整块拆掉就干净了，不用逐行匹配。文末还有一行【原帖地址:…】。
"""

from __future__ import annotations

import re

from deep_dives_base import BaseParser


class SPXX(BaseParser):
    name = "SPXX"

    MARKER = re.compile(r"SPXX(?!\s*(?:KLP|v))", re.I)
    EXTRA_NOISE = re.compile(r"^【?原帖地址", re.I)

    def matches(self, text: str) -> bool:
        return bool(self.MARKER.search(text))

    def clean_soup(self, body) -> None:
        super().clean_soup(body)
        # .aimg_tip 是附件图片的悬停提示，正文里不该出现
        for junk in body.select(".aimg_tip"):
            junk.decompose()
