"供 Python 和 JSON 源码输入复用的语法配色。"
from collections import defaultdict
import re
import tkinter as tk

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


def color_spans(source, language):
    "返回词法标记和字符区间，可用于尚未写完的源码。"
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


class SyntaxText(tk.Text):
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

    def _cancel(self, event=None):
        if self.highlight_job is not None:
            self.after_cancel(self.highlight_job)
            self.highlight_job = None

    def _modified(self, event):
        if self.edit_modified():
            self.edit_modified(False)
            self._cancel()
            self.highlight_job = self.after(100, self.highlight_source)

    def highlight_source(self):
        self.highlight_job = None
        for tag in COLORS:
            self.tag_remove("syntax_" + tag, "1.0", "end")
        source = self.get("1.0", "end-1c")
        if len(source) > LIMIT:
            return
        ranges = defaultdict(list)
        line = 1
        column = 0
        cursor = 0
        for start, end, tag in color_spans(source, self.language):
            indices = ranges[tag]
            for offset in (start, end):
                segment = source[cursor:offset]
                count = segment.count("\n")
                if count:
                    line += count
                    column = 0
                    segment = segment.rsplit("\n", 1)[-1]
                # Tk 的列使用 UTF-16 代码单元计算。
                column += len(segment) + sum(ord(char) > 0xFFFF for char in segment)
                indices.append(f"{line}.{column}")
                cursor = offset
        for tag, indices in ranges.items():
            for start in range(0, len(indices), 800):
                self.tag_add("syntax_" + tag, *indices[start:start + 800])
