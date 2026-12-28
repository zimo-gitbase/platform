"""Exact literal button bindings in a Vue single-file component. No rendering or JS eval."""
from html.parser import HTMLParser
import re


class _Bindings(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.by_handler = {}
        self.setup = []
        self.setup_start = None

    def handle_starttag(self, tag, attrs):
        at = dict(attrs)
        line = self.getpos()[0]
        if tag == "script" and "setup" in at and "src" not in at:
            self.setup_start = line
        frame = {"tag": tag, "content": [], "handler": "", "line": line}
        # Avoid attributing template-local slot/loop names to a script binding.
        frame["shadow"] = (any(k.startswith(("#", "v-slot", "v-for", "slot-scope")) for k in at)
                           or bool(self.stack and self.stack[-1]["shadow"]))
        if (tag in ("button", "el-button") and not frame["shadow"]
                and self.stack and self.stack[0]["tag"] == "template"):
            event = at.get("@click") or at.get("v-on:click")
            if event:
                name = re.fullmatch(r"\s*([A-Za-z_$][\w$]*)\s*(?:\(\s*\))?\s*", event)
                if name:
                    frame["handler"] = name[1]
                    raw = self.get_starttag_text()
                    attr = re.search(r"(?:\s)(?:@click|v-on:click)\s*=", raw)
                    if attr:
                        frame["line"] = line + raw[:attr.start() + 1].count("\n")
                    frame["label"] = at.get("aria-label") or ""
        if tag not in ("area", "base", "br", "col", "embed", "hr", "img", "input",
                       "link", "meta", "param", "source", "track", "wbr"):
            self.stack.append(frame)

    def handle_endtag(self, tag):
        if tag == "script" and self.setup_start is not None:
            self.setup.append((self.setup_start, self.getpos()[0]))
            self.setup_start = None
        if not self.stack or self.stack[-1]["tag"] != tag:
            return
        frame = self.stack.pop()
        if frame["handler"]:
            raw = frame["label"] or " ".join(frame["content"])
            # Template interpolation describes no fixed control label.
            if not any(c in raw for c in "{}"):
                self.by_handler.setdefault(frame["handler"], []).append((frame["line"], raw))

    def handle_data(self, data):
        if self.stack and self.stack[-1]["handler"]:
            self.stack[-1]["content"].append(data.strip())


def button_bindings(text):
    result = _Bindings()
    try:
        result.feed(text)
        result.close()
    except (ValueError, AssertionError):
        return (), {}
    if len(result.setup) != 1:
        return (), {}
    return result.setup[0], result.by_handler
