"仅在导出包内清理 Python 源码的注释及文档字符串"
import ast
import codecs
from dataclasses import dataclass
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import re
import token
import tokenize

import fissix


LEGACY_SYNTAX_FIXES = [
    "fissix.fixes.fix_" + name
    for name in ("except", "exec", "ne", "numliterals", "print", "raise", "repr", "tuple_params", "unicode")
]


def legacy_parser():
    with TemporaryDirectory(prefix="ha-python-grammar-") as directory:
        cache = fissix.CACHE_DIR
        fissix.CACHE_DIR = Path(directory)
        try:
            from fissix.refactor import RefactoringTool
            return RefactoringTool(LEGACY_SYNTAX_FIXES)
        finally:
            fissix.CACHE_DIR = cache

NOTICE = (
    "# 如果你通过反编译、逆向工程等方式取得此源码，请注意作品版权归哈氏集团所有。\n"
    "# 未经授权复制、传播或使用源码，可能依法承担相应责任。\n"
)
ASCII_NOTICE = (
    "# Copyright Ha Group. Unauthorized reproduction, distribution or use may incur legal liability.\n"
)
COOKIE = re.compile(r"^[ \t\f]*#.*?coding[:=][ \t]*([-\w.]+)")


@dataclass(frozen=True)
class PythonCleanup:
    comments: bool = False
    docstrings: bool = False
    protect_docstrings: bool = True
    excluded: frozenset[str] = frozenset()


DOCSTRING_REFERENCES = re.compile(rb"\b(?:__doc__|getdoc|register_command_effect|bind_command_function)\b")


def captures_docstrings(source):
    return DOCSTRING_REFERENCES.search(source) is not None


def python3_docs(text, lines):
    tree = ast.parse(text)
    for owner in ast.walk(tree):
        if not isinstance(owner, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if ast.get_docstring(owner, clean=False) is None:
            continue
        node = owner.body[0]
        start_line = lines[node.lineno - 1]
        end_line = lines[node.end_lineno - 1]
        start = len(start_line.encode("utf-8")[:node.col_offset].decode("utf-8"))
        end = len(end_line.encode("utf-8")[:node.end_col_offset].decode("utf-8"))
        yield (node.lineno, start), (node.end_lineno, end), isinstance(owner, ast.Module)


def string_expression(node, symbols):
    if node.type == token.STRING:
        return True
    if node.type != symbols.atom:
        return False
    children = node.children
    if children[0].type == token.LPAR and children[-1].type == token.RPAR:
        children = children[1:-1]
    return bool(children) and all(string_expression(child, symbols) for child in children)


def legacy_docs(text):
    parser = legacy_parser()
    from fissix.pygram import python_symbols as symbols
    tree = parser.driver.parse_string(text if text.endswith("\n") else text + "\n")
    for owner in tree.pre_order():
        if owner.type == symbols.file_input:
            statement = owner.children[0]
            module = True
        elif owner.type in (symbols.funcdef, symbols.classdef):
            body = owner.children[-1]
            statement = body.children[2] if body.type == symbols.suite else body
            module = False
        else:
            continue
        if statement.type != symbols.simple_stmt or not string_expression(statement.children[0], symbols):
            continue
        leaves = list(statement.children[0].leaves())
        first, last = leaves[0], leaves[-1]
        segments = last.value.split("\n")
        end = (last.lineno + len(segments) - 1, len(segments[-1]) if len(segments) > 1
               else last.column + len(last.value))
        yield (first.lineno, first.column), end, module


def strip_python_source(raw, *, comments=True, docstrings=False):
    if not comments and not docstrings:
        return raw
    encoding, _ = tokenize.detect_encoding(BytesIO(raw).readline)
    text = raw.decode(encoding)
    newline = "\r\n" if "\r\n" in text else "\n"
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = StringIO(text).readlines() or [""]
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))

    def offset(position):
        row, column = position
        return offsets[row - 1] + column

    try:
        if docstrings:
            docs = list(python3_docs(text, lines))
        else:
            ast.parse(text)
            docs = ()
        legacy = False
    except SyntaxError:
        docs = list(legacy_docs(text))
        legacy = True
        if not docstrings:
            docs = ()
    edits = []
    for start, end, module in docs:
        a, b = offset(start), offset(end)
        if module:
            remainder = re.match(r"[ \t]*;[ \t]*", text[b:])
            if remainder:
                b += remainder.end()
        edits.append((a, b, "" if module else "pass"))
    header_lines = 1 if lines[0].startswith("#!") else 0
    has_cookie = False
    for index, line in enumerate(lines[:2]):
        if COOKIE.match(line):
            has_cookie = True
            header_lines = index + 1
            break
    else:
        header_lines = min(header_lines, len(lines))
    if comments:
        for item in tokenize.generate_tokens(StringIO(text).readline):
            if item.type != tokenize.COMMENT:
                continue
            line = item.start[0]
            if line <= header_lines and (COOKIE.match(lines[line - 1]) or lines[line - 1].startswith("#!")):
                continue
            at = offset(item.start)
            if not any(a <= at < b for a, b, _ in edits):
                edits.append((at, offset(item.end), ""))
    notice = NOTICE
    try:
        notice.encode(encoding)
    except UnicodeEncodeError:
        notice = ASCII_NOTICE
    if not has_cookie and codecs.lookup(encoding).name == "utf-8":
        notice = "# -*- coding: utf-8 -*-\n" + notice
    if header_lines and not lines[header_lines - 1].endswith("\n"):
        notice = "\n" + notice
    # 先应用源文本编辑，再在同一偏移处插入头部。
    edits.sort(key=lambda edit: edit[0], reverse=True)
    for a, b, replacement in edits:
        text = text[:a] + replacement + text[b:]
    insertion = offsets[header_lines]
    # 编码声明前的普通注释可能已被移除。
    insertion -= sum(b - a - len(rep) for a, b, rep in edits if a < insertion)
    text = text[:insertion] + notice + text[insertion:]
    if legacy:
        list(legacy_docs(text))
    else:
        ast.parse(text)
    return text.replace("\n", newline).encode(encoding)
