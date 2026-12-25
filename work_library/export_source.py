"仅在导出包内清理 Python 源码的注释及文档字符串"
import ast
from dataclasses import dataclass
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import re
import token
import tokenize
from zlib import error as CompressionError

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
from fissix.pgen2.parse import ParseError
from work_library.docstring_usage import DEFINITIONS, DocstringUsage

COOKIE = re.compile(r"^[ \t\f]*#.*?coding[:=][ \t]*([-\w.]+)")


@dataclass(frozen=True)
class PythonCleanup:
    comments: bool = False
    docstrings: bool = False
    excluded: frozenset[str] = frozenset()


SOURCE_ERRORS = (SyntaxError, UnicodeError, LookupError, ParseError, tokenize.TokenError, CompressionError)


def analyze_docstring_uses(sources):
    """解析全部输入模块，定位跨文件与跨行为包的文档读取。"""
    trees = {}
    failed = {}
    parser = None
    for path, data in sources.items():
        try:
            try:
                trees[path] = ast.parse(data)
            except SyntaxError:
                encoding, _ = tokenize.detect_encoding(BytesIO(data).readline)
                text = data.decode(encoding).replace("\r\n", "\n").replace("\r", "\n")
                if parser is None:
                    parser = legacy_parser()
                converted = parser.refactor_string(text if text.endswith("\n") else text + "\n", path)
                trees[path] = ast.parse(str(converted))
        except SOURCE_ERRORS as error:
            failed[path] = str(error)
    analyzer = DocstringUsage(trees, {}, {})
    return analyzer.collect(), failed


def python3_docs(text, lines, keep=()):
    tree = ast.parse(text)
    owner_paths = {tree: ()}
    for owner in ast.walk(tree):
        owner_path = owner_paths[owner]
        for child in ast.iter_child_nodes(owner):
            owner_paths[child] = owner_path + (child.name,) if isinstance(child, DEFINITIONS) else owner_path
        if not isinstance(owner, (ast.Module, *DEFINITIONS)) or owner_path in keep:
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


def legacy_docs(text, keep=()):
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
        if keep:
            path = []
            parent = owner
            while parent is not None:
                if parent.type in (symbols.funcdef, symbols.classdef):
                    path.append(parent.children[1].value)
                parent = parent.parent
            if tuple(reversed(path)) in keep:
                continue
        if statement.type != symbols.simple_stmt or not string_expression(statement.children[0], symbols):
            continue
        leaves = list(statement.children[0].leaves())
        first, last = leaves[0], leaves[-1]
        segments = last.value.split("\n")
        end = (last.lineno + len(segments) - 1, len(segments[-1]) if len(segments) > 1
               else last.column + len(last.value))
        yield (first.lineno, first.column), end, module


def strip_python_source(raw, *, comments=True, docstrings=False, keep_docstrings=()):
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
            docs = list(python3_docs(text, lines, keep_docstrings))
        else:
            ast.parse(text)
            docs = ()
        legacy = False
    except SyntaxError:
        docs = list(legacy_docs(text, keep_docstrings))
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
    for index, line in enumerate(lines[:2]):
        if COOKIE.match(line):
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
    edits.sort(key=lambda edit: edit[0], reverse=True)
    for a, b, replacement in edits:
        text = text[:a] + replacement + text[b:]
    if legacy:
        list(legacy_docs(text))
    else:
        ast.parse(text)
    return text.replace("\n", newline).encode(encoding)
