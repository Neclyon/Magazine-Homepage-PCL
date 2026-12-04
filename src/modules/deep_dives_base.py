"""博文解析的公共部分：块模型、元数据提取、XAML 渲染

各排版工具（SPXXKLP / SPXX / 无工具）只负责「哪些是垃圾、哪些是正文」，
正文怎么摊平、怎么排成 XAML 都在这里。
"""

from __future__ import annotations

import datetime
import html
import re
from dataclasses import dataclass, field
from pathlib import Path

from bs4 import NavigableString

BASE = "https://klpbbs.com"
BOARD_URL = f"{BASE}/forum.php?mod=forumdisplay&fid=111"
THREAD_URL = BASE + "/thread-{tid}-1-1.html"

ROOT = Path(__file__).resolve().parent.parent   # src/
ICON_DIR = ROOT / "assets" / "icons"
DEFAULT_OUTPUT = ROOT.parent / "output" / "deep-dives"

# 图片下面的来源说明，模板里用 imgTitle 样式单独排
CAPTION_RE = re.compile(r"^(?:图片来源|[Ii]mage credit)")
# 帖子末尾的「【译者 译自作者 2025 年 11 月 1 日发布的 英文标题】」，元数据都在这
META_RE = re.compile(
    r"^【?\s*<?(?P<translator>[^<>】]{1,40}?)>?\s*译自\s*"
    r"(?P<author>.+?)\s*"
    r"(?P<year>\d{4})\s*年\s*(?P<month>\d{1,2})\s*月\s*(?P<day>\d{1,2})\s*日\s*"
    r"(?:发布|发表)的?\s*(?P<title>[^】]+)】")

GRAY_COLORS = {
    "silver", "gray", "grey", "darkgray", "darkgrey", "lightgray", "lightgrey",
    "gainsboro", "#808080", "#999999", "#aaaaaa", "#c0c0c0", "#a9a9a9",
}

# SPXX 全家（含 v2 / KLP）共用的落款尾巴
FOOTER_RE = re.compile(
    r"^(?:【本文排版借助了|Powered by SPXX|Converted at|===+)", re.I)


@dataclass
class Thread:
    tid: str
    title: str
    date: str = ""
    tool: str = ""
    translator: str = ""
    source_author: str = ""
    source_date: str = ""
    source_title: str = ""
    blocks: list[dict] = field(default_factory=list)

    @property
    def display_title(self) -> str:
        text = self.title
        while True:
            stripped = re.sub(r"^\s*[\[【（(][^\]】）)]{0,32}[\]】）)]\s*", "", text)
            stripped = re.sub(r"^\d{1,2}/\d{1,2}/\d{1,2}\s*[-－]\s*", "", stripped)
            if stripped == text or not stripped:
                return text.strip()
            text = stripped

    @property
    def info(self) -> str:
        # 只放日期，不署名（楼主名对游客本来就是打码的）
        return self.date or "DEEP DIVES"


class BaseParser:
    """一个排版工具的解析器：清理 DOM、判定噪声行，其余交给基类"""

    name = ""

    EXTRA_NOISE = None

    def clean_soup(self, body) -> None:
        """论坛的壳先拆掉：脚本、AI 速览卡、评分区"""
        for junk in body.select("script, style, .klpai, .cm, .klp-rate"):
            junk.decompose()

    def is_noise(self, text: str) -> bool:
        """单独成块后要丢掉的行"""
        if FOOTER_RE.match(text):
            return True
        return bool(self.EXTRA_NOISE and self.EXTRA_NOISE.match(text))

    def filter_blocks(self, blocks: list[dict]) -> list[dict]:
        """摊平之后再挑一遍：末尾紧跟「译自」那句的作者头像不要"""
        kept = []
        for index, block in enumerate(blocks):
            if block["kind"] == "image":
                src = block["src"].lower()
                following = blocks[index + 1] if index + 1 < len(blocks) else None
                if ("author-avatars" in src or "mojavatar" in src
                        or (following is not None
                            and following["kind"] == "text"
                            and META_RE.match(following["text"]))):
                    continue
            kept.append(block)
        return kept

    def process(self, body) -> list[dict]:
        self.clean_soup(body)
        blocks = _parse(body)
        kept = [block for block in blocks
                if block["kind"] != "text" or not self.is_noise(block["text"])]
        return self.filter_blocks(kept)


# ---------------------------------------------------------------- 正文摊平


def _looks_gray(color: str) -> bool:
    match = re.fullmatch(r"#([0-9a-f]{6})", color)
    if not match:
        return False
    raw = match.group(1)
    channels = [int(raw[i:i + 2], 16) for i in (0, 2, 4)]
    return max(channels) - min(channels) < 24 and 0x60 <= channels[0] <= 0xd8


def _style_gray(color: str) -> bool:
    color = color.strip().lower()
    return color in GRAY_COLORS or _looks_gray(color)


def _flatten(node, style: dict, out: list) -> None:
    """把正文摊平成一串事件：text / br / img / hr / li / quote …"""
    for child in node.children:
        if isinstance(child, NavigableString):
            text = str(child)
            out.append(("text" if text.strip() else "space", text, style))
            continue
        name = getattr(child, "name", None)
        if not name or name in ("script", "style"):
            continue

        if name == "br":
            out.append(("br", "", style))
        elif name == "img":
            src = child.get("file") or child.get("src") or ""
            if src and "nopic" not in src:
                out.append(("img", src, style))
        elif name == "hr":
            out.append(("hr", "", style))
        elif name in ("ul", "ol"):
            for item in child.find_all("li", recursive=False):
                out.append(("li", "", style))
                _flatten(item, style, out)
        elif name == "blockquote":
            out.append(("quote_start", "", style))
            _flatten(child, style, out)
            out.append(("quote_end", "", style))
        else:
            inner = dict(style)
            if name in ("div", "center"):
                align = (child.get("align") or ("center" if name == "center" else "")).lower()
                if align == "center":
                    inner["center"] = True
                elif align in ("left", "right"):
                    inner["center"] = False
            elif name == "font":
                color = child.get("color") or ""
                if color:
                    inner["gray"] = _style_gray(color)
                size = (child.get("size") or "").strip()
                if size.isdigit():
                    inner["size"] = int(size)
            elif name in ("strong", "b"):
                inner["bold"] = True

            _flatten(child, inner, out)
            if name in ("div", "p"):
                out.append(("br", "", style))


def _squeeze(text: str) -> str:
    """把正文里的换行、连续空白压成一个空格，中文不受影响"""
    return re.sub(r"[ \t\r\n\u3000]+", " ", text)


def _parse(body) -> list[dict]:
    events: list = []
    _flatten(body, {"gray": False, "bold": False, "center": False, "size": 0}, events)

    blocks: list[dict] = []
    buffer: list[tuple[str, dict]] = []
    state = {"quote": 0, "bullet": False}

    def flush() -> None:
        nonlocal buffer
        if buffer:
            runs = [[_squeeze(text), style] for text, style in buffer]
            runs = [item for item in runs if item[0]]
            while runs and not runs[0][0].strip():
                runs.pop(0)
            while runs and not runs[-1][0].strip():
                runs.pop()
            if runs:
                # 顶部那条授权声明前面的竖线没有意义
                runs[0][0] = runs[0][0].lstrip("| ")
                runs[-1][0] = runs[-1][0].rstrip()
                runs = [tuple(item) for item in runs if item[0]]
            text = "".join(item[0] for item in runs).strip()
            if text and runs:
                blocks.append({
                    "kind": "text",
                    "text": text,
                    "runs": runs,
                    "style": runs[0][1],
                    "quote": state["quote"] > 0,
                    "bullet": state["bullet"],
                })
        buffer = []
        state["bullet"] = False

    for kind, value, style in events:
        if kind == "text":
            buffer.append((value, style))
        elif kind == "space":
            if buffer:
                buffer.append((value, style))
        elif kind == "br":
            flush()
        elif kind == "img":
            flush()
            blocks.append({"kind": "image", "src": value})
        elif kind == "hr":
            flush()
            blocks.append({"kind": "divider"})
        elif kind == "li":
            flush()
            state["bullet"] = True
        elif kind == "quote_start":
            flush()
            state["quote"] += 1
        elif kind == "quote_end":
            flush()
            state["quote"] = max(0, state["quote"] - 1)
    flush()
    return _tidy(blocks)


def _tidy(blocks: list[dict]) -> list[dict]:
    kept: list[dict] = []
    for block in blocks:
        if block["kind"] == "text":
            text = block["text"].strip()
            if not text:
                continue
            block["text"] = text
        if block["kind"] == "divider" and kept and kept[-1]["kind"] == "divider":
            continue
        kept.append(block)
    while kept and kept[-1]["kind"] == "divider":
        kept.pop()
    return kept


def extract_meta(thread: Thread) -> None:
    """从结尾那句「【译者 译自作者 某年某月某日发布的 标题】」里抠元数据，并把这句从正文摘掉"""
    for index, block in enumerate(thread.blocks):
        if block["kind"] != "text":
            continue
        match = META_RE.match(block["text"])
        if not match:
            continue
        thread.translator = match.group("translator").strip()
        author = match.group("author").strip()
        title = match.group("title").strip()
        # 有些帖子写成「…发布的 标题；原作者 xxx」，标题后面的尾巴单独处理
        parts = re.split(r"[；;]", title, maxsplit=1)
        title = parts[0].strip()
        if len(parts) > 1:
            extra = re.search(r"原作者[:：]?\s*(.+)$", parts[1])
            if extra:
                author = extra.group(1).strip()
        thread.source_author = author
        thread.source_date = "%s-%02d-%02d" % (
            match.group("year"), int(match.group("month")), int(match.group("day")))
        thread.source_title = title
        thread.blocks.pop(index)
        return


# ---------------------------------------------------------------- XAML

# 样式表沿用仓库早期 assets/templates/bbsmain.fstring.xaml（SPXXMB 时代的博文模板），
# 只把正文的 Paragraph 换成 TextBlock：CE 的 FlowDocument 里塞不进图片
STYLE_RESOURCES = """    <StackPanel.Resources>
        <Style TargetType="StackPanel" x:Key="ContentStack">
            <Setter Property="Margin" Value="20,20,20,20"/>
        </Style>
        <Style TargetType="Image" x:Key="InnerImage">
            <Setter Property="MaxHeight" Value="500"/>
            <Setter Property="HorizontalAlignment" Value="Center"/>
        </Style>
        <Style TargetType="TextBlock">
            <Setter Property="TextWrapping" Value="Wrap"/>
            <Setter Property="HorizontalAlignment" Value="Left"/>
            <Setter Property="FontSize" Value="14"/>
            <Setter Property="Foreground" Value="{DynamicResource ColorBrush1}"/>
        </Style>
        <Style TargetType="TextBlock" x:Key="H1">
            <Setter Property="FontSize" Value="24"/>
            <Setter Property="Margin" Value="0,10,0,10"/>
            <Setter Property="FontWeight" Value="Bold"/>
            <Setter Property="Foreground" Value="{DynamicResource ColorBrush3}"/>
        </Style>
        <Style TargetType="TextBlock" x:Key="H2">
            <Setter Property="FontSize" Value="22"/>
            <Setter Property="Margin" Value="0,10,0,5"/>
            <Setter Property="FontWeight" Value="Bold"/>
            <Setter Property="Foreground" Value="{DynamicResource ColorBrush3}"/>
        </Style>
        <Style TargetType="TextBlock" x:Key="H3">
            <Setter Property="FontSize" Value="18"/>
            <Setter Property="Margin" Value="0,5,0,5"/>
            <Setter Property="FontWeight" Value="Bold"/>
            <Setter Property="Foreground" Value="{DynamicResource ColorBrush4}"/>
        </Style>
        <Style TargetType="TextBlock" x:Key="H5">
            <Setter Property="FontSize" Value="15"/>
            <Setter Property="Margin" Value="0,3,0,5"/>
            <Setter Property="Foreground" Value="{DynamicResource ColorBrushGray3}"/>
        </Style>
        <Style TargetType="TextBlock" x:Key="H7">
            <Setter Property="FontSize" Value="14"/>
            <Setter Property="Margin" Value="0,2,0,2"/>
            <Setter Property="Foreground" Value="{DynamicResource ColorBrushGray3}"/>
        </Style>
        <Style TargetType="Border" x:Key="Quote">
            <Setter Property="BorderThickness" Value="5,0,0,0"/>
            <Setter Property="BorderBrush" Value="{DynamicResource ColorBrush4}"/>
            <Setter Property="Padding" Value="10,5"/>
            <Setter Property="Margin" Value="0,5"/>
        </Style>
        <Style TargetType="TextBlock" x:Key="imgTitle">
            <Setter Property="FontSize" Value="14"/>
            <Setter Property="Foreground" Value="#FF777777"/>
            <Setter Property="HorizontalAlignment" Value="Center"/>
            <Setter Property="Margin" Value="0,0,0,15"/>
        </Style>
        <Style TargetType="Border" x:Key="HeadImageBorder">
            <Setter Property="HorizontalAlignment" Value="Center"/>
            <Setter Property="BorderThickness" Value="4"/>
            <Setter Property="VerticalAlignment" Value="Top"/>
            <Setter Property="BorderBrush" Value="{DynamicResource ColorBrush3}"/>
            <Setter Property="CornerRadius" Value="7"/>
            <Setter Property="MaxHeight" Value="140"/>
        </Style>
        <Style TargetType="Border" x:Key="TitleBorder">
            <Setter Property="Margin" Value="0,-20,-1,10"/>
            <Setter Property="Background" Value="{DynamicResource ColorBrush3}"/>
            <Setter Property="Width" Value="170"/>
            <Setter Property="Height" Value="30"/>
            <Setter Property="CornerRadius" Value="7"/>
            <Setter Property="BorderThickness" Value="0,0,0,2"/>
            <Setter Property="BorderBrush" Value="{DynamicResource ColorBrush2}"/>
        </Style>
        <Style TargetType="TextBlock" x:Key="TitleBlock">
            <Setter Property="HorizontalAlignment" Value="Center"/>
            <Setter Property="TextAlignment" Value="Center"/>
            <Setter Property="VerticalAlignment" Value="Center"/>
            <Setter Property="Foreground" Value="{DynamicResource ColorBrush7}"/>
            <Setter Property="Width" Value="180"/>
            <Setter Property="TextWrapping" Value="Wrap"/>
            <Setter Property="FontSize" Value="18"/>
        </Style>
    </StackPanel.Resources>"""


def _esc(text: str) -> str:
    return html.escape(text, quote=True)


esc = _esc


def _icon(name: str) -> str:
    try:
        return (ICON_DIR / f"{name}.path").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _runs_xaml(block: dict) -> str:
    """正文文字统一走全局样式的 ColorBrush1，只有个别灰字和加粗需要单独包"""
    base_gray = bool(block["style"].get("gray"))
    runs = []
    for text, style in block["runs"]:
        piece = _esc(text)
        if style.get("bold") and not block["style"].get("bold"):
            piece = f"<Bold>{piece}</Bold>"
        if bool(style.get("gray")) and not base_gray:
            piece = '<Run Foreground="{DynamicResource ColorBrushGray3}">' + piece + "</Run>"
        runs.append(piece)
    return "".join(runs)


def _image_xaml(src: str, style_key: str = "", max_height: str = "480",
                margin: str = "0,6") -> list[str]:
    """图片一律走 Border + ImageBrush：里面那张透明 Image 是给 Border 撑尺寸的"""
    src = _esc(src)
    if style_key:
        head = f'            <Border Style="{{StaticResource {style_key}}}">'
    else:
        head = (f'            <Border MaxHeight="{max_height}" '
                'HorizontalAlignment="Center" CornerRadius="7" '
                f'ClipToBounds="True" Margin="{margin}">')
    return [
        head,
        "                <Border.Background>",
        f'                    <ImageBrush ImageSource="{src}" Stretch="UniformToFill" />',
        "                </Border.Background>",
        f'                <Image Source="{src}" Opacity="0" Stretch="Fill" />',
        "            </Border>",
    ]


def _block_xaml(block: dict, caption: str = "") -> list[str]:
    kind = block["kind"]
    if kind == "divider":
        return ['            <Border Height="1" Margin="0,8" Opacity="0.5" '
                'Background="{DynamicResource ColorBrush2}" />']

    if kind == "image":
        lines = _image_xaml(block["src"])
        if caption:
            lines.append('            <TextBlock Style="{StaticResource imgTitle}" Text="'
                         + _esc(caption) + '" />')
        return lines

    style = block["style"]
    size = style.get("size") or 0
    gray = bool(style.get("gray"))
    center = bool(style.get("center"))
    # 对齐旧模板的层级：英文标题 H2、中文标题 H2、英文副题 H7、中文副题 H5
    if block.get("bullet"):
        attrs = 'Margin="20,0,0,4"'
    elif center and size >= 6:
        attrs = 'Style="{StaticResource H2}" TextAlignment="Center"'
    elif center and gray:
        attrs = 'Style="{StaticResource H7}" TextAlignment="Center"'
    elif center and size >= 2:
        attrs = 'Style="{StaticResource H5}" TextAlignment="Center"'
    elif center and style.get("bold"):
        attrs = 'Style="{StaticResource H7}" TextAlignment="Center"'
    elif gray:
        attrs = 'Margin="0,0" FontSize="12" Foreground="{DynamicResource ColorBrushGray3}"'
    elif size >= 5:
        attrs = 'Style="{StaticResource H5}"'
    else:
        attrs = 'Margin="0,0,0,4"'

    prefix = "• " if block.get("bullet") else ""
    content = prefix + _runs_xaml(block)

    if block["quote"]:
        return [
            '            <Border Style="{StaticResource Quote}">',
            f"                <TextBlock {attrs}>{content}</TextBlock>",
            "            </Border>",
        ]
    return [f"            <TextBlock {attrs}>{content}</TextBlock>"]


def render(thread: Thread) -> str:
    """把解析好的 Thread 渲染成帮助页 XAML"""
    # 帮助页走的是 XamlSecurityValidator + RuntimeXamlRenderer：只认空的默认命名空间、
    # clr-namespace:PCL 和 clr-namespace:System，using: 前缀会被判非法并退回纯文本
    lines = [
        f"<!-- 由 src/modules/deep_dives 自苦力怕论坛帖 {thread.tid} 生成（{thread.tool} 排版），请勿手改 -->",
        '<StackPanel Margin="0,-10,0,0"',
        '            xmlns:sys="clr-namespace:System;assembly=mscorlib"',
        '            xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"',
        '            xmlns:local="clr-namespace:PCL;assembly=Plain Craft Launcher 2">',
    ]
    lines.append(STYLE_RESOURCES.replace(
        "</StackPanel.Resources>",
        f'        <sys:String x:Key="CreeperIcon">{_icon("creeper")}</sys:String>\n'
        "    </StackPanel.Resources>"))
    lines.extend([
        "    <local:MyCard>",
        '        <StackPanel Style="{StaticResource ContentStack}">',
    ])

    blocks = list(thread.blocks)
    # 标题牌用正文里那块中文标题（模板里正文也照常重复一次）
    title_text = thread.display_title
    for block in blocks:
        if (block["kind"] == "text" and block["style"].get("center")
                and not block["style"].get("gray") and (block["style"].get("size") or 0) >= 6):
            title_text = block["text"]
            break

    head_index = next(
        (index for index, block in enumerate(blocks[:5]) if block["kind"] == "image"), None)
    if head_index is not None:
        head = blocks.pop(head_index)
        lines.extend(_image_xaml(head["src"], style_key="HeadImageBorder"))
        badge = 'Style="{StaticResource TitleBorder}"'
    else:
        badge = ('Background="{DynamicResource ColorBrush3}" CornerRadius="7" '
                 'Padding="14,3" HorizontalAlignment="Center" Margin="0,0,0,12"')

    lines.extend([
        f"            <Border {badge}>",
        '                <TextBlock Style="{StaticResource TitleBlock}" Text="'
        + _esc(title_text) + '" />',
        "            </Border>",
    ])

    index = 0
    while index < len(blocks):
        block = blocks[index]
        caption = ""
        if block["kind"] == "image" and index + 1 < len(blocks):
            following = blocks[index + 1]
            if following["kind"] == "text" and CAPTION_RE.match(following["text"]):
                caption = following["text"]
                index += 1
        lines.extend(_block_xaml(block, caption))
        index += 1

    today = f"{datetime.datetime.now():%Y-%m-%d}"
    source_date = thread.source_date or thread.date or "未知"
    credit = thread.translator or "苦力怕论坛"
    source_author = thread.source_author or ""
    creeper = _esc(THREAD_URL.format(tid=thread.tid))
    lines.extend([
        '            <StackPanel Margin="0,0,0,20">',
        '                <Grid Margin="0,10,20,0">',
        "                    <Grid.ColumnDefinitions>",
        '                        <ColumnDefinition Width="*"/>',
        '                        <ColumnDefinition Width="Auto"/>',
        '                        <ColumnDefinition Width="Auto"/>',
        '                        <ColumnDefinition Width="Auto"/>',
        '                        <ColumnDefinition Width="Auto"/>',
        "                    </Grid.ColumnDefinitions>",
        "                    <Grid.RowDefinitions>",
        '                        <RowDefinition Height="Auto"/>',
        '                        <RowDefinition Height="Auto"/>',
        "                    </Grid.RowDefinitions>",
        '                    <local:MyIconTextButton Grid.Column="0" Text="访问原址" '
        'ToolTip="在苦力怕论坛查看本贴" EventType="打开网页" '
        f'EventData="{creeper}" LogoScale="1.05" '
        'Logo="{StaticResource CreeperIcon}" VerticalAlignment="Center" '
        'HorizontalAlignment="Left" />',
        '                    <Path Grid.Column="1" Width="20" Height="20" '
        'VerticalAlignment="Center" Fill="{DynamicResource ColorBrushGray3}" Stretch="Uniform" '
        'Data="' + _esc(_icon("translate")) + '" />',
        '                    <TextBlock Grid.Column="2" Margin="6,0,0,0" Text="' + _esc(credit) + '" '
        'FontSize="14" VerticalAlignment="Center" '
        'Foreground="{DynamicResource ColorBrushGray3}" />',
        '                    <Path Grid.Column="3" Width="20" Height="20" Margin="16,0,0,0" '
        'VerticalAlignment="Center" Fill="{DynamicResource ColorBrushGray3}" Stretch="Uniform" '
        'Data="' + _esc(_icon("edit")) + '" />',
        '                    <TextBlock Grid.Column="4" Margin="6,0,0,0" Text="'
        + _esc(source_author) + '" FontSize="14" VerticalAlignment="Center" '
        'Foreground="{DynamicResource ColorBrushGray3}" />',
        '                    <TextBlock Grid.Row="1" Grid.Column="1" Grid.ColumnSpan="2" '
        'Margin="0,4,0,0" Text="最后更新: ' + today + '" '
        'FontSize="12" Foreground="{DynamicResource ColorBrushGray3}" />',
        '                    <TextBlock Grid.Row="1" Grid.Column="3" Grid.ColumnSpan="2" '
        'Margin="16,4,0,0" Text="源日期: ' + _esc(source_date) + '" '
        'FontSize="12" Foreground="{DynamicResource ColorBrushGray3}" />',
        "                </Grid>",
        "            </StackPanel>",
        "        </StackPanel>",
        "    </local:MyCard>",
        "</StackPanel>",
    ])
    return "\n".join(lines) + "\n"
