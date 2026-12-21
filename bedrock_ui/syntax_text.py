"供 Python 和 JSON 源码输入复用的语法配色。"
from collections import defaultdict
import re
from bedrock_ui.qt_api import ui as widgets
from bedrock_ui.qt_text import text_units

PY_WORDS = frozenset(("and as assert break class continue def del elif else except exec finally for from global "
                      "if import in is lambda not or pass print raise return try while with yield").split())
PY3_WORDS = PY_WORDS - {"print", "exec"} | {"async", "await", "nonlocal"}
PY_BUILTINS = frozenset(("basestring bool dict enumerate float int len list long object range raw_input repr "
                         "set str super tuple type unicode xrange zip isinstance hasattr getattr print exec open input format bytes").split())
PYTHON = re.compile(
    r'''(?P<comment>[#][^\n]*)|(?P<string>(?i:[urbf]{0,2})(?:'{3}(?:\\.|(?!'{3})[\s\S])*(?:'{3}|\Z)
    |"{3}(?:\\.|(?!"{3})[\s\S])*(?:"{3}|\Z)|'(?:\\.|[^'\\\n])*'?|"(?:\\.|[^"\\\n])*"?))'''
    r"|(?P<number>(?<!\w)(?:0[xX][0-9a-fA-F]+|0[bB][01]+|0[oO][0-7]+|(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)[lLjJ]?)"
    r"|(?P<word>[^\W\d]\w*)|(?P<operator>[-+*/%=!<>:.,(){}\[\]@&|^~])", re.X)
JSON = re.compile(
    r'(?P<comment>//[^\n]*|/\*[\s\S]*?(?:\*/|\Z))|(?P<key>"(?:\\.|[^"\\])*"(?=\s*:))'
    r'|(?P<string>"(?:\\.|[^"\\\n])*"?)|(?P<number>-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)'
    r'|(?P<literal>\b(?:true|false|null)\b)')
SNBT = re.compile(
    r"""(?P<key>"(?:\\.|[^"\\])*"(?=\s*:)|'(?:\\.|[^'\\])*'(?=\s*:)|[^\s"'{}\[\],:;]+(?=\s*:))"""
    r"""|(?P<string>"(?:\\.|[^"\\\n])*"?|'(?:\\.|[^'\\\n])*'?)"""
    r"|(?P<builtin>[BIL](?=\s*;))"
    r"|(?P<number>[+-]?(?:(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?[bBsSlLfFdD]?|(?:inf(?:inity)?|nan)[fFdD])(?=[\s,}\]]|$))"
    r"|(?P<literal>\b(?:true|false)\b)"
    r"""|(?P<unquoted>[^\s"'{}\[\],:;]+)""")
COLORS = {"keyword": "#f2a676", "name": "#8fc3ff", "literal": "#86d5d3", "key": "#e5a4dc",
          "call": "#92ccff", "operator": "#d1a8f4", "string": "#9bcf8c", "number": "#bca9f5", "comment": "#838e9f", "builtin": "#84bed7"}
LIMIT = 2 * 1024 * 1024
SOURCE_EDIT_IDLE_MS = 650


def color_spans(source, language):
    "返回词法标记和字符区间，可用于尚未写完的源码。"
    if language == "lang":
        offset = 0
        for line in source.splitlines(keepends=True):
            content = line.rstrip("\r\n")
            key, sep, value = content.partition("=")
            if content.lstrip().startswith("#"):
                yield offset, offset + len(content), "comment"
            elif sep and key.strip():
                yield offset, offset + len(key), "key"
                translated, comment, _ = value.partition("\t#")
                end = offset + len(key) + 1 + len(translated)
                yield offset + len(key) + 1, end, "string"
                if comment:
                    yield end, offset + len(content), "comment"
            offset += len(line)
        return
    python = language in ("python27", "python3")
    keywords = PY3_WORDS if language == "python3" else PY_WORDS
    name_next = False
    lexer = PYTHON if python else (SNBT if language == "snbt" else JSON)
    for match in lexer.finditer(source):
        tag = match.lastgroup
        if tag == "word":
            word = match.group()
            if name_next:
                tag = "name"
            elif word in keywords:
                tag = "keyword"
            elif word in ("None", "True", "False"):
                tag = "literal"
            elif word in PY_BUILTINS:
                tag = "builtin"
            elif source[match.end():match.end() + 1] == "(":
                tag = "call"
            else:
                tag = None
            name_next = word in ("def", "class")
        if tag == "unquoted":
            tag = "string"
        if tag:
            yield match.start(), match.end(), tag


class SyntaxText(widgets.Text):
    "对可编辑或只读的源码文本做延迟着色。"

    def __init__(self, parent, *, language, **options):
        super().__init__(parent, **options)
        self.language = language
        self.highlight_job = None
        for tag, color in COLORS.items():
            self.tag_configure("syntax_" + tag, foreground=color)
        self.tag_raise("sel")
        self.bind("<<Modified>>", self._modified, add="+")
        self.bind("<Destroy>", self._cancel, add="+")
        self.document().contentsChange.connect(self.source_edited)

    def _cancel(self, event=None):
        if self.highlight_job is not None:
            self.after_cancel(self.highlight_job)
            self.highlight_job = None

    def _modified(self, event):
        if self.edit_modified():
            self.edit_modified(False)

    def source_edited(self, _position, removed, added):
        if removed or added:
            self._cancel()
            self.highlight_job = self.after(SOURCE_EDIT_IDLE_MS, self.highlight_source)

    def track_ranges(self, point, removed, added):
        # 输入期间仅调整区间位置，停笔后统一更新语法颜色。
        super().track_ranges(point, removed, added, repaint=False)

    def highlight_source(self):
        self._cancel()
        source = self.get("1.0", "end-1c")
        ranges = defaultdict(list)
        if len(source) <= LIMIT:
            cursor = units = 0
            for start, end, tag in color_spans(source, self.language):
                units += text_units(source[cursor:start])
                right = units + text_units(source[start:end])
                if right > units:
                    ranges["syntax_" + tag].append((units, right))
                cursor, units = end, right
        for tag in COLORS:
            self.ranges.pop("syntax_" + tag, None)
        self.ranges.update(ranges)
        self.schedule_highlight()
