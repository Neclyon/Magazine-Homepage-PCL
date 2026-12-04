"""DEEP DIVES 博文专栏

抓取苦力怕论坛「周边创作」版块里标题含 DEEP DIVES 的帖子，按排版工具分派给
各自的解析器（spxxklp / spxx / plain），再渲染成帮助页 XAML，
和 <tid>.json 一起写到 output/deep-dives/，并给首页「博文专栏」卡片提供列表。

正文用帮助页那套方言（空默认命名空间 + clr-namespace:PCL + clr-namespace:System），
不是主页的 AXAML：帮助页要过 XamlSecurityValidator，using: 前缀会被判非法。
"""

from __future__ import annotations

import html
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
import urllib3
from bs4 import BeautifulSoup
from homepagebuilder.interfaces import script

from deep_dives_base import (
    BOARD_URL,
    DEFAULT_OUTPUT,
    THREAD_URL,
    Thread,
    esc,
    extract_meta,
    render,
)
from deep_dives_spxx import SPXX
from deep_dives_spxx2 import SPXXV2
from deep_dives_spxxklp import SPXXKLP

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

KEY_RE = re.compile(r"deep\s*dives?", re.I)
# 列表页的帖子链接：thread-<tid>-1-<page>.html" ... class="s xst">标题</a>
LIST_RE = re.compile(r'thread-(\d+)-1-\d+\.html"[^>]*class="s xst"[^>]*>([^<]*)')
DATE_RE = re.compile(r"发表于\s*(\d{4}-\d{1,2}-\d{1,2})")

# 「打开帮助」的联网页面必须是 .json，正文是同路径的 .xaml，
# 这是 PCL 的既有约定（见新闻主页 API 与 CustomEvent.GetAbsoluteUrls）
PAGE_BASE = os.environ.get("MAGAZINE_DEEPDIVES_BASE", "https://magazine.neclyon.dev/deep-dives")

LAMP_ON = "pack://application:,,,/images/Blocks/RedstoneLampOn.png"
LAMP_OFF = "pack://application:,,,/images/Blocks/RedstoneLampOff.png"

# 只收用排版工具排过的帖子，手打的结构没有约定
ENABLED = {"SPXXKLP", "SPXX v2", "SPXX"}
# 顺序要紧：v2 的落款里也有 SPXX，得排在 v1 前面
PARSERS = [SPXXKLP(), SPXXV2(), SPXX()]

_session: requests.Session | None = None
_session_lock = threading.Lock()
_threads: list[Thread] | None = None


# ---------------------------------------------------------------- 网络


def _sess() -> requests.Session:
    global _session
    with _session_lock:
        if _session is None:
            session = requests.Session()
            session.verify = False
            # 自定义 UA 会被 Discuz 判成手机版，只回 WML 提示页，只能用浏览器 UA
            session.headers.update({
                "User-Agent": (
                    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/140.0 Safari/537.36"
                ),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9",
            })
            _session = session
        return _session


def _crawl_board() -> dict[str, str]:
    """翻遍周边创作版块全部列表页，收集标题含 DEEP DIVES 的帖子"""
    found: dict[str, str] = {}
    page = 1
    while page <= 60:
        try:
            response = _sess().get(BOARD_URL, params={"page": page}, timeout=30)
        except requests.RequestException as error:
            print(f"[WARN] 版块第 {page} 页请求失败：{error}")
            break
        if not response.ok:
            print(f"[WARN] 版块第 {page} 页返回 {response.status_code}，停止翻页")
            break

        hits = LIST_RE.findall(response.text)
        if not hits:
            break
        for tid, title in hits:
            title = html.unescape(title).strip()
            if KEY_RE.search(title) and tid not in found:
                found[tid] = title
        page += 1
    print(f"DEEP DIVES 帖共 {len(found)} 篇")
    return found


def _fetch_thread(tid: str, title: str) -> Thread:
    response = _sess().get(THREAD_URL.format(tid=tid), timeout=30)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")

    thread = Thread(tid=tid, title=title)
    meta = soup.select_one(".klp-thread-author .k-meta") or soup.select_one(".k-meta")
    if meta:
        match = DATE_RE.search(meta.get_text(" ", strip=True))
        if match:
            thread.date = match.group(1)

    # 正文优先取 div.pcb：有些帖子排版不规整，解析器会把 td.t_f 提前闭合，
    # 剩下的正文被甩到外层，只认 td.t_f 就会拿到半截
    body = (soup.select_one("div.pcb")
            or soup.select_one("td.t_f")
            or soup.select_one("div.t_fsz"))
    if body is None:
        raise ValueError(f"帖 {tid} 找不到正文")

    # 排版工具的落款会被解析器当噪声丢掉，先认出来再动手
    plain_text = body.get_text(" ", strip=True)
    parser = next((item for item in PARSERS if item.matches(plain_text)), None)
    if parser is None:
        thread.tool = ""
        return thread
    thread.tool = parser.name
    thread.blocks = parser.process(body)
    extract_meta(thread)
    return thread


# ---------------------------------------------------------------- 入口


def _output_dir() -> Path:
    configured = os.environ.get("MAGAZINE_DEEPDIVES_DIR")
    return Path(configured) if configured else DEFAULT_OUTPUT


def _load() -> list[Thread]:
    global _threads
    if _threads is not None:
        return _threads

    titles = _crawl_board()
    if not titles:
        print("[WARN] 一篇 DEEP DIVES 也没抓到")
        _threads = []
        return _threads

    target = _output_dir()
    target.mkdir(parents=True, exist_ok=True)
    failed: list[str] = []
    failed_lock = threading.Lock()

    def work(item: tuple[str, str]) -> Thread | None:
        tid, title = item
        thread = None
        for attempt in range(3):
            try:
                thread = _fetch_thread(tid, title)
                break
            except Exception as error:  # noqa: BLE001 单篇失败不拖垮整批
                if attempt == 2:
                    print(f"[WARN] 帖 {tid} 重试三次仍失败：{error}")
                    with failed_lock:
                        failed.append(tid)
                else:
                    time.sleep(1 + attempt)
        if thread is None or thread.tool not in ENABLED:
            return None
        (target / f"{tid}.xaml").write_text(render(thread), encoding="utf-8")
        (target / f"{tid}.json").write_text(
            json.dumps({"Title": thread.display_title}, ensure_ascii=False),
            encoding="utf-8")
        return thread

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(work, titles.items()))

    _threads = [item for item in results if item is not None]
    kept = {thread.tid for thread in _threads}
    skipped = [tid for tid in titles if tid not in kept and tid not in failed]
    if skipped:
        print(f"跳过 {len(skipped)} 篇非排版工具生成的帖子：{', '.join(skipped)}")
    print(f"已写出 {len(_threads)} 篇博文页面到 {target}")
    return _threads


@script("DeepDives")
def deep_dives(context=None, **kwargs):
    """首页「博文专栏」卡片里的条目列表，点击走「打开帮助」跳到对应页面"""
    threads = _load()
    if not threads:
        return '<local:MyTextButton Text="暂时没抓到博文，稍后重试" />'

    items = []
    for index, thread in enumerate(threads):
        lamp = LAMP_ON if index == 0 else LAMP_OFF
        items.append(
            '<local:MyListItem Margin="10,1" ToolTip="点击查看该篇博文" '
            'Logo="%s" Title="%s" Info="%s" Type="Clickable" '
            'EventType="打开帮助" EventData="%s" />'
            % (lamp, esc(thread.display_title), esc(thread.info),
               esc(f"{PAGE_BASE}/{thread.tid}.json"))
        )
    return "\n".join(items)
