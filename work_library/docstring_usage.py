"""在导出的 Python 源码中查找运行时读取的文档字符串。"""
import ast
from collections import defaultdict
from pathlib import PurePosixPath


DEFINITIONS = (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


def scope_nodes(root):
    """遍历本作用域，内层定义的语句由各自的作用域处理。"""
    for child in ast.iter_child_nodes(root):
        yield child
        if isinstance(child, DEFINITIONS):
            for decorator in child.decorator_list:
                yield decorator
                yield from scope_nodes(decorator)
        elif not isinstance(child, ast.Lambda):
            yield from scope_nodes(child)


def text_value(node):
    if isinstance(node, ast.Constant):
        if isinstance(node.value, str):
            return node.value
        if isinstance(node.value, bytes):
            return node.value.decode("utf-8", errors="replace")
    return None


def identifier(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def argument(call, index, *names):
    for keyword in call.keywords:
        if keyword.arg in names:
            return keyword.value
    return call.args[index] if index < len(call.args) else None


class DocstringUsage:
    def __init__(self, trees, registrations, member_prefixes):
        self.registrations = registrations
        self.member_prefixes = member_prefixes
        self.paths = {}
        self.scopes = {}
        self.children = defaultdict(dict)
        self.bindings = {}
        self.inspect_names = {}
        self.uses = defaultdict(set)
        self.call_arguments = {}
        self.bases = defaultdict(set)
        self.derived = defaultdict(set)
        for path, tree in trees.items():
            full = PurePosixPath(path).with_suffix("").parts
            module = full[:-1] if full[-1] == "__init__" else full
            self.paths[module] = path
            self.add_scope((module, ()), tree)
        for scope, root in self.scopes.items():
            if isinstance(root, ast.ClassDef):
                parent = (scope[0], scope[1][:-1])
                for base in root.bases:
                    for symbol in self.resolve(parent, base):
                        if isinstance(self.scopes.get(symbol), ast.ClassDef):
                            self.bases[scope].add(symbol)
                            self.derived[symbol].add(scope)

    def add_scope(self, scope, root):
        self.scopes[scope] = root
        for node in scope_nodes(root):
            if isinstance(node, DEFINITIONS):
                symbol = (scope[0], scope[1] + (node.name,))
                self.children[scope][node.name] = symbol
                self.add_scope(symbol, node)

    def imports(self, scope, name, level=0):
        module = scope[0]
        current = PurePosixPath(self.paths[module]).parts
        package = module if current[-1] == "__init__.py" else module[:-1]
        if level:
            return {package[:len(package) - level + 1] + name} if level <= len(package) + 1 else set()
        if package + name in self.paths:
            return {package + name}
        if not name:
            return {package}
        return {candidate for candidate in self.paths if candidate[-len(name):] == name}

    def scope_bindings(self, scope):
        if scope in self.bindings:
            return self.bindings[scope]
        names = self.bindings[scope] = defaultdict(list)
        aliases = self.inspect_names[scope] = set()
        nodes = tuple(scope_nodes(self.scopes[scope]))
        appended = defaultdict(list)
        for node in nodes:
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "append" and isinstance(node.func.value, ast.Name) and node.args):
                appended[node.func.value.id].append(node.args[0])

        def bind(target, value):
            if isinstance(target, ast.Name):
                names[target.id].append(value)
            elif isinstance(target, (ast.Tuple, ast.List)) and isinstance(value, (ast.Tuple, ast.List)):
                for item, component in zip(target.elts, value.elts):
                    bind(item, component)

        for node in nodes:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for item in node.names:
                    parts = tuple(item.name.split("."))
                    if isinstance(node, ast.ImportFrom):
                        prefix = tuple(node.module.split(".")) if node.module else ()
                        if node.module == "inspect" and item.name == "getdoc":
                            aliases.add(item.asname or item.name)
                        for container in self.imports(scope, prefix, node.level):
                            names[item.asname or item.name].append((container, parts))
                    else:
                        if item.name == "inspect":
                            aliases.add((item.asname or "inspect") + ".getdoc")
                        for imported in self.imports(scope, parts):
                            if item.asname:
                                names[item.asname].append((imported, ()))
                            else:
                                names[parts[0]].append((imported[:len(imported) - len(parts) + 1], ()))
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    bind(target, node.value)
            elif isinstance(node, ast.AnnAssign) and node.value:
                bind(node.target, node.value)
            elif isinstance(node, ast.For) and isinstance(node.iter, ast.Name):
                for value in appended[node.iter.id]:
                    bind(node.target, value)
        return names

    def lookup(self, scope, name):
        while scope in self.scopes:
            children = self.children[scope]
            values = self.scope_bindings(scope).get(name, ())
            if name in children:
                yield scope, children[name]
            if values:
                for value in values:
                    yield scope, value
            if name in children or values or not scope[1]:
                return
            scope = (scope[0], scope[1][:-1])

    def strings(self, scope, node, seen=frozenset()):
        literal = text_value(node)
        if literal is not None:
            return {literal}
        key = (scope, id(node))
        if not isinstance(node, ast.Name) or key in seen:
            return None
        values = [self.strings(owner, value, seen | {key}) for owner, value in self.lookup(scope, node.id)]
        return set().union(*values) if values and all(value is not None for value in values) else None

    def members(self, source, name=None, prefix=""):
        stack = [source]
        visited = set()
        while stack:
            owner = stack.pop()
            if owner in visited:
                continue
            visited.add(owner)
            module, path = owner
            if name is not None and not path and module + (name,) in self.paths:
                yield (module + (name,), ())
            for child, ref in self.children[owner].items():
                matches = child == name if name is not None else child.startswith(prefix)
                if matches:
                    yield ref
            if name is None or name not in self.children[owner]:
                stack.extend(self.bases[owner])
            if name is None:
                stack.extend(self.derived[owner])

    def resolve(self, scope, node, seen=frozenset()):
        key = (scope, id(node))
        if node is None or key in seen:
            return set()
        seen = seen | {key}
        if isinstance(node, tuple):
            module, path = node
            if node in self.scopes:
                return {node}
            if module + path in self.paths:
                return {(module + path, ())}
            if path and (module, path[:-1]) in self.scopes:
                return {ref for owner, value in self.lookup((module, path[:-1]), path[-1])
                        for ref in self.resolve(owner, value, seen)}
            return {node}
        if isinstance(node, ast.Name):
            if node.id in {"self", "cls"}:
                for size in range(len(scope[1]), 0, -1):
                    owner = (scope[0], scope[1][:size])
                    if isinstance(self.scopes.get(owner), ast.ClassDef):
                        return {owner}
            passed = self.call_arguments.get((scope, node.id), ())
            known = tuple(self.lookup(scope, node.id))
            return {ref for owner, value in (*known, *passed) for ref in self.resolve(owner, value, seen)}
        if isinstance(node, ast.Attribute):
            symbols = self.resolve(scope, node.value, seen)
            return {ref for module, path in symbols
                    for ref in self.resolve(scope, (module, path + (node.attr,)), seen)
                    if ref in self.scopes} | {ref for owner in symbols for ref in self.members(owner, node.attr)}
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "getattr" and len(node.args) >= 2:
                names = self.strings(scope, node.args[1])
                rule = (scope[0][-1], ".".join(scope[1]))
                prefix = self.member_prefixes.get(rule, "")
                selectors = (None,) if names is None else names
                return {ref for owner in self.resolve(scope, node.args[0], seen)
                        for name in selectors for ref in self.members(owner, name, prefix)}
            return {ref for ref in self.resolve(scope, node.func, seen)
                    if isinstance(self.scopes.get(ref), ast.ClassDef)}
        return set()

    def inspect_call(self, scope, call):
        function = identifier(call.func)
        if function == "getattr" and "__doc__" in (self.strings(scope, argument(call, 1)) or ()):
            self.protect(self.resolve(scope, argument(call, 0)))
        inspect_name = (call.func.value.id + "." + function
                        if isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name)
                        else function)
        if inspect_name == "inspect.getdoc" or any(
            inspect_name in self.inspect_names.get((scope[0], scope[1][:size]), ())
            for size in range(len(scope[1]) + 1)
        ):
            self.protect(self.resolve(scope, argument(call, 0, "object")))
        rule = self.registrations.get(function)
        if not rule and isinstance(call.func, ast.Name):
            for _, binding in self.lookup(scope, function):
                if isinstance(binding, tuple) and binding[1]:
                    rule = self.registrations.get(binding[1][-1])
                    if rule:
                        break
        if rule:
            index, names, default_prefix = rule
            targets = self.resolve(scope, argument(call, index, *names))
            if default_prefix is not None:
                requested = argument(call, index + 1, "func_name")
                prefix = default_prefix if requested is None else text_value(requested) or ""
                targets = {child for target in targets for child in self.members(target, prefix=prefix)}
            self.protect(targets)

    def index_call(self, scope, call, incoming):
        for target in self.resolve(scope, call.func):
            function = self.scopes.get(target)
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            arguments = (*function.args.posonlyargs, *function.args.args)
            owner = self.scopes.get((target[0], target[1][:-1]))
            is_bound = (isinstance(call.func, ast.Attribute) and isinstance(owner, ast.ClassDef)
                        and any(identifier(decorator) == "classmethod" for decorator in function.decorator_list))
            if is_bound:
                arguments = arguments[1:]
            for parameter, value in zip(arguments, call.args):
                incoming[target, parameter.arg].append((scope, value))
            parameters = {item.arg for item in (*function.args.args, *function.args.kwonlyargs)}
            for keyword in call.keywords:
                if keyword.arg in parameters:
                    incoming[target, keyword.arg].append((scope, keyword.value))

    def protect(self, targets):
        for module, path in targets:
            if (module, path) in self.scopes:
                self.uses[self.paths[module]].add(path)

    def collect(self):
        incoming = defaultdict(list)
        for scope, root in self.scopes.items():
            self.scope_bindings(scope)
            for node in scope_nodes(root):
                if isinstance(node, ast.Call):
                    self.index_call(scope, node, incoming)
        self.call_arguments = incoming
        for scope, root in self.scopes.items():
            for node in scope_nodes(root):
                if isinstance(node, ast.Attribute) and node.attr == "__doc__" and isinstance(node.ctx, ast.Load):
                    self.protect(self.resolve(scope, node.value))
                elif isinstance(node, ast.Call):
                    self.inspect_call(scope, node)
        return self.uses
