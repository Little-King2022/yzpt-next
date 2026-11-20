"""Remove inline provider thinking from public text, including fragmented tags."""

from .public_identifiers import PublicIdentifiers


class ThinkingFilter:
    def __init__(self):
        self.pending = ""
        self.hidden = False

    def feed(self, text: str, *, final: bool = False) -> str:
        self.pending += text
        output = ""
        while self.pending:
            tag = "</think>" if self.hidden else "<think>"
            index = self.pending.lower().find(tag)
            if index >= 0:
                if not self.hidden:
                    output += self.pending[:index]
                self.pending = self.pending[index + len(tag):]
                self.hidden = not self.hidden
                continue
            keep = 0
            if not final:
                for size in range(1, min(len(self.pending), len(tag) - 1) + 1):
                    if self.pending[-size:].lower() == tag[:size]:
                        keep = size
            if not self.hidden:
                output += self.pending[:-keep] if keep else self.pending
            self.pending = self.pending[-keep:] if keep else ""
            break
        return output


class PublicTextEvents:
    def __init__(self, *, legacy: bool = False, hide_identifiers: bool = False):
        self.filters: dict[str, ThinkingFilter] = {}
        self.identifiers: dict[str, PublicIdentifiers] = {}
        self.hide_identifiers = hide_identifiers
        self.legacy = legacy

    def process(self, event: dict) -> list[dict]:
        kind = event.get("type")
        content, end = (("text-delta", "text-end") if self.legacy else
                        ("TEXT_MESSAGE_CONTENT", "TEXT_MESSAGE_END"))
        identifier = event.get("id" if self.legacy else "messageId")
        if kind == content and identifier:
            value = self.filters.setdefault(identifier, ThinkingFilter()).feed(event.get("delta", ""))
            if self.hide_identifiers:
                value = self.identifiers.setdefault(identifier, PublicIdentifiers()).feed(value)
            return [event | {"delta": value}] if value else []
        if kind == end and identifier:
            value = self.filters.pop(identifier, ThinkingFilter()).feed("", final=True)
            if self.hide_identifiers:
                value = self.identifiers.pop(identifier, PublicIdentifiers()).feed(value, final=True)
            return ([event | {"type": content, "delta": value}] if value else []) + [event]
        return [event]


def public_text(text: str) -> str:
    return ThinkingFilter().feed(text, final=True)
