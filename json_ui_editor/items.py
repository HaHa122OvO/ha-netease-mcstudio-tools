"Offline art for the JSON UI inventory item renderer."
from functools import lru_cache
from itertools import chain

from PIL import Image, ImageChops, ImageEnhance

from structure_preview.nbt import Block
from structure_preview.scene import DIRECTIONS, Materials, json_file, texture_name

from .model import safe_files

# Stable legacy values used by the installed UI and the NetEase renderer documentation.
LEGACY = {
    1: "stone", 2: "grass_block", 3: "dirt", 4: "cobblestone", 5: "planks", 12: "sand",
    13: "gravel", 17: "log", 20: "glass", 41: "gold_block", 42: "iron_block", 57: "diamond_block",
    264: "diamond", 265: "iron_ingot", 266: "gold_ingot", 267: "iron_sword", 276: "diamond_sword",
    388: "emerald", 742: "netherite_ingot",
}


def cube_face(tile, origin, right, bottom):
    ux, uy = right[0] - origin[0], right[1] - origin[1]
    vx, vy = bottom[0] - origin[0], bottom[1] - origin[1]
    det = ux * vy - uy * vx
    a, b = vy * tile.width / det, -vx * tile.width / det
    d, e = -uy * tile.height / det, ux * tile.height / det
    return tile.transform((128, 128), Image.Transform.AFFINE,
                          (a, b, -a*origin[0] - b*origin[1], d, e, -d*origin[0] - e*origin[1]),
                          Image.Resampling.NEAREST)


class ItemArt:
    def __init__(self, assets):
        self.assets = assets
        self.materials = Materials(tuple(reversed(assets.packs)), assets.behavior_packs)
        self.atlases = tuple(json_file(pack / "textures" / "item_texture.json").get("texture_data", {})
                             for pack in self.materials.packs)
        self.icons = {}
        for pack in (*assets.behavior_packs, *reversed(assets.packs)):
            for folder in ("items", "netease_items_beh", "netease_items_res"):
                for path in safe_files(pack / folder, {".json", ".jsonc"}):
                    item = json_file(path).get("minecraft:item")
                    if not isinstance(item, dict):
                        continue
                    description, components = item.get("description"), item.get("components")
                    if not isinstance(description, dict) or not isinstance(components, dict):
                        continue
                    identifier, icon = description.get("identifier"), components.get("minecraft:icon")
                    if isinstance(icon, dict) and isinstance(icon.get("textures"), dict):
                        icon = icon["textures"].get("default")
                    if isinstance(identifier, str) and (icon := texture_name(icon)):
                        self.icons[identifier] = icon
        self.icon = lru_cache(maxsize=192)(self.icon)

    def icon(self, identifier, aux):
        vanilla, _, tail = identifier.partition(":")
        keys = (self.icons.get(identifier, ""), identifier, tail) if vanilla == "minecraft" else (self.icons.get(identifier, ""), identifier)
        atlas = (texture_name(table.get(key), aux) for table in self.atlases if isinstance(table, dict) for key in keys if key)
        direct = f"textures/items/{tail}" if vanilla == "minecraft" else ""
        for reference in chain(atlas, keys[:1], (direct,)):
            if not reference:
                continue
            path = self.assets.texture(reference)
            if path:
                try:
                    from .preview import load_image
                    return load_image(path, path.stat().st_mtime_ns)
                except (OSError, ValueError, Image.DecompressionBombError):
                    continue
        if identifier == "minecraft:grass":
            identifier = "minecraft:grass_block"
        faces = dict(zip(DIRECTIONS, self.materials.block_faces(Block(identifier, {}))))
        if any(faces.get(side) is None for side in ("up", "south", "east")):
            return None
        art = Image.new("RGBA", (128, 128))
        for side, origin, right, bottom, shade in (
            ("up", (64, 3), (126, 33), (2, 33), 1),
            ("south", (2, 33), (64, 63), (2, 94), .83),
            ("east", (64, 63), (126, 33), (64, 124), .66),
        ):
            tile = self.materials.images[faces[side]]
            if identifier == "minecraft:grass_block" and side != "up" and faces.get("down") and tile.getchannel("A").getextrema()[0] < 255:
                dirt = self.materials.images[faces["down"]].resize(tile.size, Image.Resampling.NEAREST)
                overlay = ImageChops.multiply(tile.convert("RGB"), Image.new("RGB", tile.size, (139, 190, 91)))
                overlay.putalpha(tile.getchannel("A"))
                dirt.alpha_composite(overlay)
                tile = dirt
            drawn = cube_face(ImageEnhance.Brightness(tile).enhance(shade), origin, right, bottom)
            art.alpha_composite(drawn)
        return art


def item_properties(props):
    packed = props.get("_item_id_aux")
    name = props.get("offline_item") or props.get("_item_name")
    if isinstance(name, str) and name and not name.startswith(("#", "$")):
        aux = props.get("_item_aux")
        return name if ":" in name else "minecraft:" + name, aux if type(aux) is int else 0
    if type(packed) is not int:
        return None
    legacy = LEGACY.get(packed >> 16)
    return ("minecraft:" + legacy, packed & 65535) if legacy else None
