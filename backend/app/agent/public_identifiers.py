"""Keep opaque workspace identifiers in tools and typed navigation targets."""

import re

_ID_TERM = (
    r"(?:(?:内部|成果[包集]?|结果[包集]?|作业|运行|任务|会话|数据集|批次|分析|报告)"
    r"\s*(?:编号|标识符)|(?<![a-z])ids?(?![a-z])|"
    r"(?:job|result(?:_set)?|dataset|experiment|observation|analysis|batch|run|artifact|workspace)_id)"
)
_REQUEST = re.compile(
    rf"(?:显示|列出|给我|告诉我|提供|贴出|复制|查看|返回|是什么|多少|分别是)[^。！？；\n]{{0,28}}{_ID_TERM}"
    rf"|{_ID_TERM}[^。！？；\n]{{0,16}}(?:是多少|是什么|分别是什么|给我|列出来|发给我|复制|也要)"
    rf"|\b(?:show|list|include|display|give\s+me|what\s+(?:is|are))\b[^.!?;\n]{{0,55}}{_ID_TERM}",
    re.IGNORECASE,
)
_NEGATED = re.compile(r"不要|不用|无需|不必|不需要|别|隐藏|省略|去掉|\b(?:don't|do not|hide|omit|without)\b", re.I)
_TOKEN = re.compile(r"`+|~+|[A-Za-z0-9_.:/?%&=#+@\\…-]+")
_OPAQUE = re.compile(
    r"(?:[0-7][0-9A-HJKMNP-TV-Z]{25}|[0-9a-f]{32}|[0-9a-f]{64}|"
    r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|call_[a-z0-9]{16,})", re.I,
)
_ABBREVIATED = re.compile(r"(?:[0-7][0-9A-HJKMNP-TV-Z]{5,24}|[0-9a-f]{8,31})(?:…|\.{3})", re.I)
_FIELD_PREFIX = re.compile(r"(?:ids?|[a-z_]+_id|(?:[a-z_]+_)?(?:sha256|hash))[:=]", re.I)


def identifiers_requested(prompt: str) -> bool:
    return any(_REQUEST.search(clause) and not _NEGATED.search(clause)
               for clause in re.split(r"[。！？；，\n;]", prompt))


class PublicIdentifiers:
    """Hold only an unfinished token so fragments never briefly display an ID."""

    def __init__(self):
        self.pending = ""
        self.fence = ""
        self.long_token = False

    def _visible(self, token: str) -> str:
        if self.long_token:
            self.long_token = False
            return token
        if token.startswith(("`", "~")) and len(token) >= 3:
            if not self.fence:
                self.fence = token
            elif token[0] == self.fence[0] and len(token) >= len(self.fence):
                self.fence = ""
        if self.fence:
            return token
        prefix = _FIELD_PREFIX.match(token)
        start = prefix.end() if prefix else 0
        tail = token[start:]
        if _ABBREVIATED.fullmatch(tail):
            return token[:start] + "…"
        value = tail.rstrip(".:")
        if _OPAQUE.fullmatch(value):
            return token[:start] + "…" + tail[len(value):]
        return token

    def feed(self, text: str, *, final: bool = False) -> str:
        value = self.pending + text
        self.pending = ""
        visible, offset = [], 0
        for match in _TOKEN.finditer(value):
            if match.start() > offset:
                self.long_token = False
                visible.append(value[offset:match.start()])
            token = match.group()
            offset = match.end()
            if offset == len(value) and not final:
                if self.long_token or len(token) > 128:
                    self.long_token = True
                    visible.append(token)
                else:
                    self.pending = token
            else:
                visible.append(self._visible(token))
        if offset < len(value):
            self.long_token = False
            visible.append(value[offset:])
        return "".join(visible)


def hide_internal_identifiers(text: str) -> str:
    return PublicIdentifiers().feed(text, final=True)
