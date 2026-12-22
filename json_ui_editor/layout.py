"基岩 JSON UI 的画布布局和预览值。"
from dataclasses import dataclass
from math import ceil, isfinite
from functools import lru_cache
import ast
import operator
import re

from PIL import Image, ImageFont

ANCHORS = {
    "top_left": (0, 0), "top_middle": (0.5, 0), "top_right": (1, 0),
    "left_middle": (0, 0.5), "center": (0.5, 0.5), "right_middle": (1, 0.5),
    "bottom_left": (0, 1), "bottom_middle": (0.5, 1), "bottom_right": (1, 1),
}
SIZE_TOKEN = re.compile(r"\s*([+-]?)\s*(\d+(?:\.\d*)?|\.\d+)\s*([%][a-z]*|px)?")
VALUE_TOKEN = re.compile(r"""'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|[$#][a-zA-Z_][\w.]*|(?<![<>=!])=(?!=)|!(?!=)""")
BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
          ast.Div: operator.truediv, ast.Mod: operator.mod}
COMPARE = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
           ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge}
PREVIEW_BINDINGS = {"#hud_visible": True, "#hud_alpha": 1.0, "#hud_propagate_alpha": True,
                    "#item_name": "", "#is_container_screen": False}
# 离线预览没有设备安全区，默认使用完整画布。
PREVIEW_VARIABLES = {"$touch": True,
                     "$left_horizontal_safezone_size": [0, "100%"],
                     "$right_horizontal_safezone_size": [0, "100%"],
                     "$top_vertical_safezone_size": ["100%", 0],
                     "$bottom_vertical_safezone_size": ["100%", 0]}


def numeric(value, fallback=0):
    return value if type(value) in (int, float) and abs(value) <= 1000000 and isfinite(value) else fallback


def resolve(value, variables, depth=0):
    if not isinstance(value, str) or depth >= 12:
        return value
    if value in variables:
        target = variables[value]
        return resolve(target, variables, depth + 1) if target != value else value
    if not (value.startswith("(") and value.endswith(")") and len(value) <= 800):
        return value
    slots = {}

    def reference(match):
        text = match.group()
        if text[0] in ("'", '"'):
            return text
        if text in ("=", "!"):
            return "==" if text == "=" else " not "
        name = f"_value{len(slots)}"
        slots[name] = resolve(variables.get(text, text), variables, depth + 1)
        return name

    # 只解析界面表达式涉及的字面量、变量和有限运算符。
    source = VALUE_TOKEN.sub(reference, value)
    try:
        def get(node):
            if isinstance(node, ast.Constant) and type(node.value) in (int, float, str, bool, type(None)):
                return node.value
            if isinstance(node, ast.Name):
                return {"true": True, "false": False, "null": None, **slots}[node.id]
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.Not, ast.USub, ast.UAdd)):
                operand = get(node.operand)
                return not operand if isinstance(node.op, ast.Not) else (
                    -numeric(operand) if isinstance(node.op, ast.USub) else numeric(operand))
            if isinstance(node, ast.BinOp) and type(node.op) in BINARY:
                left, right = get(node.left), get(node.right)
                if isinstance(left, str) or isinstance(right, str):
                    if isinstance(node.op, ast.Add) and isinstance(left, str) and isinstance(right, str):
                        result = left + right
                    elif isinstance(node.op, ast.Sub) and isinstance(left, str) and isinstance(right, str):
                        result = left.replace(right, "") if right else left
                    else:
                        raise ValueError("字符串运算不支持")
                    if len(result) > 16000:
                        raise ValueError("预览文本过长")
                    return result
                return numeric(BINARY[type(node.op)](numeric(left), numeric(right)))
            if isinstance(node, ast.BoolOp):
                values = (bool(get(term)) for term in node.values)
                return all(values) if isinstance(node.op, ast.And) else any(values)
            if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in COMPARE:
                return COMPARE[type(node.ops[0])](get(node.left), get(node.comparators[0]))
            raise ValueError("表达式不支持")

        return get(ast.parse(source.strip(), mode="eval").body)
    except (SyntaxError, ValueError, TypeError, KeyError, ArithmeticError, RecursionError):
        return value


def length(value, parent, axis=0, own=(0, 0), content=(0, 0), largest=(0, 0), siblings=(0, 0),
           max_sibling=(0, 0), fallback=0):
    if type(value) in (int, float):
        return numeric(value, fallback)
    if not isinstance(value, str):
        return fallback
    value = value.strip()
    if value == "fill":
        return max(0, parent[axis] - siblings[axis])
    if value in ("auto", "default", "wrap_content"):
        return fallback
    scale = {"%": parent[axis], "%p": parent[axis], "%x": own[0], "%y": own[1], "%c": content[axis],
             "%cm": largest[axis], "%s": siblings[axis], "%sm": max_sibling[axis],
             "%px": parent[0], "%py": parent[1]}
    position, total = 0, 0
    while position < len(value):
        match = SIZE_TOKEN.match(value, position)
        if not match or (position and not match[1]):
            return fallback
        sign, number, unit = match.groups()
        if unit not in (None, "px") and unit not in scale:
            return fallback
        number = numeric(float(number))
        if unit in scale:
            number *= scale[unit] / 100
        total += -number if sign == "-" else number
        position = match.end()
    return total if position else fallback


def vector(value, fallback):
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        return value[:2]
    return fallback


def interpolate(left, right, rate):
    if type(left) in (int, float) and type(right) in (int, float):
        return left + (right - left) * rate
    if isinstance(left, list) and isinstance(right, list) and len(left) == len(right):
        return [interpolate(a, b, rate) for a, b in zip(left, right)]
    return left if rate < 1 else right


def animation_at(value, document, namespace, seconds):
    elapsed = seconds
    seen = set()
    while True:
        if isinstance(value, str) and value.startswith("@"):
            if value in seen:
                return None
            seen.add(value)
            record = document.lookup(value, namespace)
            if not record:
                return None
            namespace, _, value = record
        if not isinstance(value, dict) or not value.get("anim_type"):
            return None
        duration = max(0, numeric(value.get("duration"), 0))
        following = value.get("next")
        if elapsed is not None and elapsed > duration and isinstance(following, str) and following:
            if following in seen:
                elapsed = elapsed % duration if duration else 0
            else:
                elapsed -= duration
                value = following
                continue
        tempo = min(1.0, max(0, elapsed / duration)) if duration and elapsed is not None else 1
        easing = str(value.get("easing", "linear")).lower()
        if easing in ("in_quad", "ease_in_quad"):
            tempo *= tempo
        elif easing in ("out_quad", "ease_out_quad"):
            tempo = 1 - (1 - tempo) ** 2
        return value["anim_type"], interpolate(value.get("from"), value.get("to"), tempo)


def merge_variables(incoming, properties, bindings=None):
    variables = incoming.copy()
    defaults = {key.removesuffix("|default"): value for key, value in properties.items()
                if key.startswith("$") and key.endswith("|default")}
    for key, value in defaults.items():
        variables.setdefault(key, value)
    for key, value in properties.items():
        if key.startswith("$") and "|" not in key and value != key:
            variables[key] = value
    blocks = properties.get("variables", ())
    if isinstance(blocks, dict):
        blocks = [blocks]
    if isinstance(blocks, (list, tuple)):
        for block in blocks:
            if isinstance(block, dict) and resolve(block.get("requires", True), variables | (bindings or {})) is True:
                variables.update({key: value for key, value in block.items() if key.startswith("$")})
    return variables


def visual_value(value, scope):
    value = resolve(value, scope)
    if isinstance(value, list):
        return [resolve(component, scope) for component in value]
    return value


def visual_text(value):
    if not isinstance(value, (str, int, float)):
        return ""
    value = str(value)
    if re.fullmatch(r"[#$][\w.]+", value):
        return ""
    return re.sub(r"§.", "", value[:3500])


def font_size(props):
    sizes = {"small": 8, "normal": 10, "large": 12, "extra_large": 16}
    return max(1, min(128, sizes.get(str(props.get("font_size")), 10) * numeric(props.get("font_scale_factor"), 1)))


def line_height(props):
    return font_size(props) * 1.2 + max(0, numeric(props.get("line_padding")))


@lru_cache(maxsize=56)
def preview_font(size):
    for filename in ("msyh.ttc", "segoeui.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(filename, size=max(1, size))
        except OSError:
            continue
    return ImageFont.load_default(size=max(1, size))


@lru_cache(maxsize=512)
def text_width(content, size):
    return preview_font(round(size * 2)).getlength(content) / 2


def wrap_text(content, width, measure, wrapping):
    rows = []
    for paragraph in content.split("\n"):
        if not wrapping or not paragraph or measure(paragraph) <= width:
            rows.append(paragraph)
            continue
        row = ""
        for char in paragraph:
            if row and measure(row + char) > width:
                rows.append(row.rstrip())
                row = char.lstrip()
            else:
                row += char
        rows.append(row)
    return rows


def included(props):
    return props.get("ignored") not in (True, "true", "1")


def visible(props):
    value = props.get("visible", True)
    return value not in (False, None, "", "false", "0")


def state_branches(node, props, state):
    keys = ("default_control", "hover_control", "pressed_control", "locked_control", "disabled_control")
    if node.kind == "toggle":
        prefix = "checked" if props["_toggle_checked"] else "unchecked"
        alternate = "locked" if state == "locked" else state
        keys = tuple(f"{base}_{mode}_control" for base in ("checked", "unchecked")
                     for mode in ("hover", "pressed", "locked", "locked_hover")) + ("checked_control", "unchecked_control") + keys
        requested = props.get(f"{prefix}_{alternate}_control" if alternate != "default" else f"{prefix}_control")
        if alternate == "pressed" and requested is None:
            requested = props.get(f"{prefix}_hover_control")
        default = props.get(f"{prefix}_control", prefix)
        conventional = ("checked", "unchecked", "checked_hover", "unchecked_hover")
    elif node.kind in ("button", "edit_box", "slider", "dropdown"):
        requested = props.get(f"{state}_control", state)
        default = props.get("default_control", "default")
        conventional = ("default", "hover", "pressed", "locked", "disabled")
    else:
        return node.children, False
    actual_names = {child.name for child in node.children}
    active = next((name for name in (requested, default) if isinstance(name, str) and name in actual_names), None)
    states = set(conventional) | {props[key] for key in keys if isinstance(props.get(key), str)}
    artwork = [child for child in node.children if child.name == active]
    overlays = [child for child in node.children if child.name not in states]
    return artwork + overlays, bool(artwork)


def effective(node, incoming, bindings, document, seconds):
    variables = merge_variables(incoming, node.properties, bindings)
    defaults = node.properties.get("property_bag")
    bound = {**variables, **(defaults if isinstance(defaults, dict) else {}), **bindings}
    props = {key: visual_value(value, bound) for key, value in node.properties.items()}
    replacement = {"#visible": "visible", "#text": "text", "#alpha": "alpha",
                   "#enabled": "enabled", "#propagate_alpha": "propagate_alpha"}
    items = props.get("bindings")
    if isinstance(items, list):
        for binding in items:
            if not isinstance(binding, dict):
                continue
            name = binding.get("binding_name") or binding.get("source_property_name")
            target = binding.get("binding_name_override") or binding.get("target_property_name") or name
            if not isinstance(name, str) or not isinstance(target, str):
                continue
            value = resolve(name, bound)
            if value != name:
                bound[target] = value
                if target in replacement:
                    props[replacement[target]] = value
        props = {key: visual_value(value, bound) for key, value in props.items()}
    if node.kind == "toggle":
        checked = resolve("#toggle_state", bound)
        if not isinstance(checked, bool):
            checked = props.get("toggle_default_state") is True
        props["_toggle_checked"] = checked
    if props.get("renderer") == "inventory_item_renderer":
        props["_item_id_aux"] = resolve("#item_id_aux", bound)
        props["_item_name"] = resolve("#item_name", bound)
        props["_item_aux"] = resolve("#item_aux", bound)
    if props.get("renderer") == "netease_paper_doll_renderer" and not props.get("offline_model"):
        entity = props.get("entity_identifier") or bound.get("#entity_identifier")
        if isinstance(entity, str) and ":" in entity:
            props["offline_model"] = {"entity_identifier": entity, "init_rot_x": props.get("init_rot_x", 0),
                                      "init_rot_y": props.get("init_rot_y", 180)}
    for key in ("alpha", "offset", "size", "color", "uv"):
        if animation := animation_at(props.get(key), document, node.namespace, seconds):
            props[key] = visual_value(animation[1], bound)
    if seconds is not None:
        anims = props.get("anims", [])
        if isinstance(anims, list):
            for name in anims:
                if (animation := animation_at(name, document, node.namespace, seconds)) and animation[0] in (
                        "alpha", "offset", "size", "color", "uv"):
                    props[animation[0]] = animation[1]
    return props, variables


@dataclass
class Frame:
    node: object
    properties: dict
    rect: tuple
    parent_size: tuple
    layer: int
    clip: tuple | None = None


def grid_dimensions(props):
    values = vector(props.get("grid_dimensions"), (1, 1))
    return tuple(max(1, int(numeric(value, 1))) for value in values)


def template_node(props, namespace, document, variables):
    name = props.get("grid_item_template") or props.get("control_name")
    if not name and isinstance(props.get("factory"), dict):
        name = props["factory"].get("control_name")
    if found := document.lookup(name, namespace):
        ns, key, raw = found
        return document._node(key, raw, ns, None, (), [100], variables)
    return None


def grid_item_count(props, dimensions):
    if props.get("grid_rescaling_type") == "horizontal":
        return max(0, int(numeric(props.get("maximum_grid_items"), dimensions[0] * dimensions[1])))
    return dimensions[0] * dimensions[1]


def uses_units(values, units):
    return any(isinstance(value, str) and any(match[3] in units for match in SIZE_TOKEN.finditer(value))
               for value in values)


def child_lengths(node, props, parent, variables, bindings, document, seconds, fallback, depth=0):
    measured = []
    for child in node.children:
        sub, extended = effective(child, variables, bindings, document, seconds)
        if included(sub) and visible(sub):
            measured.append(fit_size(child, sub, parent, extended, bindings, document, seconds, depth=depth+1))
    largest = tuple(max((child[i] for child in measured), default=fallback[i]) for i in range(2))
    totals = tuple(sum(child[i] for child in measured) for i in range(2)) if measured else largest
    if node.kind == "stack_panel" and measured:
        axis = int(props.get("orientation") != "horizontal")
        totals = tuple(totals[i] if i == axis else largest[i] for i in range(2))
    return totals, largest


@lru_cache(maxsize=64)
def texture_dimensions(path, modified):
    with Image.open(path) as source:
        return source.size


def image_fit(props, document, fallback):
    if not props.get("texture"):
        return fallback
    owner = document.records.get(document.current_path)
    path = document.texture(props["texture"], owner.pack if owner else None)
    if path is None:
        return fallback
    try:
        source = texture_dimensions(path, path.stat().st_mtime_ns)
    except (OSError, ValueError, Image.DecompressionBombError):
        return fallback
    base = vector(props.get("base_size"), source)
    offset = vector(props.get("uv"), (0, 0))
    extent = vector(props.get("uv_size"), (0, 0))
    return tuple(numeric(extent[i]) or max(0, numeric(base[i], source[i])-numeric(offset[i])) for i in range(2))


def fit_size(node, props, parent, variables, bindings, document, seconds, siblings=(0, 0), largest_sibling=(0, 0), depth=0):
    if depth >= 32:
        return (0, 0)
    kind = node.kind
    size = props.get("size")
    size = vector(size, (size, size))
    size = [resolve(value, variables | bindings) for value in size]
    default = parent
    grid_size = None
    if kind == "grid":
        columns, rows = grid_dimensions(props)
        unit = template_node(props, node.namespace, document, variables) if not node.children else None
        items = node.children or ((unit,) if unit else ())
        horizontal = props.get("grid_rescaling_type") == "horizontal"
        if items:
            tentative = (parent[0] if horizontal else parent[0] / columns, parent[1] / rows)
            cells = []
            for child in items:
                sub, scope = effective(child, variables, bindings, document, seconds)
                cells.append(fit_size(child, sub, tentative, scope, bindings, document, seconds, depth=depth+1))
            cell_w, cell_h = (max(cell[i] for cell in cells) for i in range(2))
            if horizontal:
                columns = max(1, int(parent[0] / cell_w)) if cell_w else 1
                rows = ceil(grid_item_count(props, grid_dimensions(props)) / columns)
            grid_size = (min(parent[0], cell_w * columns) if horizontal else cell_w * columns, cell_h * rows)
            default = grid_size
    if kind == "label":
        content = visual_text(props.get("text"))
        rows = content.splitlines() or [""]
        font = font_size(props)
        width = ceil(max(text_width(row, font) for row in rows)) + (2 if content else 0)
        default = (width, ceil(len(rows) * line_height(props)))
    if kind == "image" and "auto" in size:
        intrinsic = image_fit(props, document, default)
        default = tuple(intrinsic[i] if size[i] == "auto" else parent[i] for i in range(2))
    low, high = props.get("min_size"), props.get("max_size")
    low, high = vector(low, (low, low)), vector(high, (high, high))
    scope = variables | bindings
    low = [resolve(value, scope) for value in low]
    high = [resolve(value, scope) for value in high]
    content = largest = default
    if "wrap_content" in size or uses_units((*size, *low, *high), ("%c", "%cm")):
        content, largest = child_lengths(node, props, parent, variables, bindings, document, seconds, default, depth)
    if grid_size is not None:
        content = largest = grid_size

    def axis_size(axis, own):
        arguments = (parent, axis, own, content, largest, siblings, largest_sibling)
        fallback = content[axis] if size[axis] == "wrap_content" else default[axis]
        guess = length(size[axis], *arguments, fallback=fallback)
        lower = length(low[axis], *arguments)
        upper = length(high[axis], *arguments, fallback=4000)
        return max(0, min(upper if upper > 0 else 4000, max(lower, guess), 4000))

    result = [axis_size(axis, default) for axis in range(2)]
    follows = [uses_units((size[i], low[i], high[i]), (("%y",) if i == 0 else ("%x",))) for i in range(2)]
    if follows[0] != follows[1]:
        axis = 0 if follows[0] else 1
        result[axis] = axis_size(axis, result)
    return tuple(result)


def intersects(first, second):
    if first is None:
        return second
    return (max(first[0], second[0]), max(first[1], second[1]),
            min(first[2], second[2]), min(first[3], second[3]))


def layout(root, document, dimensions, bindings=None, seconds=None, show_hidden=False, state="default"):
    if root is None:
        return []
    bindings = {**PREVIEW_BINDINGS, **(bindings or {})}
    frames = []
    budget = [2200]

    def position(node, parent, inherited, z, clip, alpha, resolved=None, size=None, cell=None,
                 siblings=(0, 0), largest_sibling=(0, 0)):
        if budget[0] <= 0:
            return
        budget[0] -= 1
        props, variables = resolved or effective(node, inherited, bindings, document, seconds)
        shown = visible(props)
        if not included(props) or not shown and not show_hidden:
            return
        x, y, pw, ph = parent
        basis = (pw, ph)
        size = size or fit_size(node, props, basis, variables, bindings, document, seconds)
        shift = [resolve(value, bindings | variables) for value in vector(props.get("offset"), (0, 0))]
        a = ANCHORS.get(str(props.get("anchor_from")), ANCHORS["center"])
        b = ANCHORS.get(str(props.get("anchor_to")), ANCHORS["center"])
        if cell:
            for axis, offset in enumerate(cell):
                if offset is not None:
                    a = tuple(value if index != axis else 0 for index, value in enumerate(a))
                    b = tuple(value if index != axis else 0 for index, value in enumerate(b))
                    x, y = (x + offset, y) if axis == 0 else (x, y + offset)
        if node.kind == "screen":
            size = basis
        content = largest = (0, 0)
        if uses_units(shift, ("%c", "%cm")):
            content, largest = child_lengths(node, props, size, variables, bindings, document, seconds, (0, 0))
        offsets = [length(shift[i], basis, i, size, content, largest, siblings, largest_sibling) for i in range(2)]
        movable = (x + pw * a[0] - size[0] * b[0] + offsets[0],
                   y + ph * a[1] - size[1] * b[1] + offsets[1])
        left, top = movable
        width, height = size
        total_alpha = max(0, min(1, alpha * numeric(props.get("alpha"), 1)))
        props["_alpha"] = total_alpha * (1 if shown else 0.32)
        active_state = "locked" if props.get("enabled") is False else state
        children, props["_has_state_art"] = state_branches(node, props, active_state)
        props["_state"] = active_state
        z += int(numeric(props.get("layer"), 0))
        frames.append(Frame(node, props, (left, top, width, height), basis, z, clip))
        if props.get("clips_children") or props.get("clip_all"):
            clip = intersects(clip, (left, top, left + width, top + height))
        child_alpha = total_alpha if props.get("propagate_alpha") else alpha
        columns, rows = grid_dimensions(props)
        is_grid = node.kind == "grid"
        horizontal = is_grid and props.get("grid_rescaling_type") == "horizontal"
        if not children and node.kind in ("grid", "factory", "collection_panel"):
            unit = template_node(props, node.namespace, document, variables)
            if unit is not None:
                count = grid_item_count(props, (columns, rows)) if is_grid else max(1, columns * rows)
                children = [unit] * min(64, count)
        if not children:
            return
        child_contexts = [(child, effective(child, variables, bindings, document, seconds)) for child in children]
        child_contexts = [(child, context) for child, context in child_contexts
                          if included(context[0]) and (show_hidden or visible(context[0]))]
        if not child_contexts:
            return
        children, contexts = zip(*child_contexts)
        cell_parent = (width if horizontal else width / columns, height / rows) if is_grid else size
        sizes = [fit_size(child, sub, cell_parent, extended, bindings, document, seconds)
                 for child, (sub, extended) in zip(children, contexts)]
        total = tuple(sum(value[i] for value in sizes) for i in range(2))
        largest = tuple(sorted((value[i] for value in sizes), reverse=True)[:2] for i in range(2))

        def peer_lengths(child_size):
            remainder = tuple(total[i] - child_size[i] for i in range(2))
            maximum = tuple((largest[i][1] if len(largest[i]) > 1 else 0)
                            if child_size[i] == largest[i][0] else largest[i][0] for i in range(2))
            return remainder, maximum

        if is_grid:
            cell_w, cell_h = (max(value[i] for value in sizes) for i in range(2))
            if horizontal:
                columns = max(1, int(width / cell_w)) if cell_w else 1
            for index, (child, context, child_size) in enumerate(zip(children, contexts, sizes)):
                cell = (left + index % columns * cell_w, top + index // columns * cell_h, cell_w, cell_h)
                siblings, other_maximum = peer_lengths(child_size)
                position(child, cell, variables, z, clip, child_alpha, context, child_size,
                         siblings=siblings, largest_sibling=other_maximum)
            return
        cursor = [0, 0]
        axis = int(props.get("orientation") != "horizontal")
        for child, context, child_size in zip(children, contexts, sizes):
            siblings, other_maximum = peer_lengths(child_size)
            child_size = fit_size(child, context[0], size, context[1], bindings, document, seconds, siblings, other_maximum)
            cell = None
            if node.kind == "stack_panel":
                cell = (None, cursor[1]) if axis else (cursor[0], None)
                cursor[axis] += child_size[axis]
            position(child, (left, top, width, height), variables, z, clip, child_alpha, context, child_size, cell,
                     siblings, other_maximum)

    position(root, (0, 0, *dimensions), PREVIEW_VARIABLES | document.globals, 0, None, 1)
    return sorted(frames, key=lambda frame: frame.layer)
