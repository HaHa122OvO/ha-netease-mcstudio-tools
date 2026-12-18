"""Optional offline checks for structure geometry and walkable paths."""
from collections import deque
from itertools import product
from math import ceil, floor

from .operations import AIR, block_id, tag_value, vector
from .placement import empty

NEIGHBORS = ((1,0),(-1,0),(0,1),(0,-1))


class Occupancy:
    def __init__(self, edit, catalog=None):
        self.edit = edit
        self.catalog = catalog
        self.size = edit.size
        self.air = {-1,*(i for i,item in enumerate(edit.palette) if block_id(item["name"]) in AIR)}
        self.solid = {i for i,item in enumerate(edit.palette) if i not in self.air and (
            not any(part in block_id(item["name"]) for part in ("water","lava","torch","flower","grass_blade"))
        )}
        self.models = {}
        if catalog:
            for index in self.solid:
                name = block_id(edit.palette[index]["name"])
                if name.startswith("minecraft:"):
                    continue
                spec = catalog.describe(name)
                props = spec["properties"]
                bounds = props.get("netease:aabb",{}).get("collision",[])
                if isinstance(bounds,dict):
                    bounds = [bounds]
                boxes = []
                for item in bounds:
                    lo,hi = item.get("min"),item.get("max")
                    if isinstance(lo,list) and isinstance(hi,list) and len(lo)==len(hi)==3:
                        boxes.append((tuple(lo),tuple(hi)))
                if not boxes and isinstance(props.get("minecraft:collision_box"),dict):
                    box = props["minecraft:collision_box"]
                    origin,size = box.get("origin"),box.get("size")
                    if isinstance(origin,list) and isinstance(size,list) and len(origin)==len(size)==3:
                        lo = tuple(c/16+shift for c,shift in zip(origin,(0.5,0,0.5)))
                        boxes = [(lo,tuple(c+d/16 for c,d in zip(lo,size)))]
                if boxes:
                    self.models[index] = boxes
                if props.get("minecraft:collision_box") is False or (
                    not boxes and props.get("netease:solid",{}).get("value") is False
                ):
                    self.solid.discard(index)

    def inside(self, point):
        return all(0<=x<n for x,n in zip(point,self.size))

    def index(self, point):
        return self.edit.index(point)

    def full(self, point):
        return self.inside(point) and self.edit.layers[0][self.index(point)] in self.solid

    def walkable(self, point):
        x,y,z = point
        return self.inside(point) and y>0 and y+1<self.size[1] and self.full((x,y-1,z)) and (
            not self.full(point) and not self.full((x,y+1,z))
        )

    def connected(self, start, end, *, allowed=None, limit=200_000):
        start,end = vector(start),vector(end)
        self.index(start)
        self.index(end)
        predicate = allowed or self.walkable
        if not predicate(start) or not predicate(end):
            return {"connected":False,"visited":0,"complete":True}
        visited = {start}
        queue = deque([start])
        while queue and len(visited)<=limit:
            point = queue.popleft()
            if point==end:
                return {"connected":True,"visited":len(visited),"complete":True}
            x,y,z = point
            for a,b in NEIGHBORS:
                for step in (0,1,-1):
                    neighbor=(x+a,y+step,z+b)
                    if neighbor not in visited and predicate(neighbor):
                        visited.add(neighbor)
                        queue.append(neighbor)
        return {"connected":False,"visited":len(visited),"complete":not queue}

    def inspect(self, checks, limit, routes):
        warnings,errors=[],[]
        if checks.get("check_accessibility"):
            if not routes:
                warnings.append({"type":"accessibility","reason":"提供 routes 起点与终点即可检查两格高的可行走路径"})
            for route in routes:
                start,end=vector(route["from"]),vector(route["to"])
                result=self.connected(start,end)
                if not result["connected"]:
                    warnings.append({"type":"accessibility","from":start,"to":end,**result,
                                     "reason":"未找到可通行路径" if result["complete"] else "路径搜索达到坐标上限"})
        if checks.get("check_model_bounds") or checks.get("check_collisions"):
            for index,item in enumerate(self.edit.layers[0]):
                if item not in self.models:
                    continue
                point = self.edit.coordinate(index)
                for local_min,local_max in self.models[item]:
                    low = tuple(a+b for a,b in zip(point,local_min))
                    high = tuple(a+b for a,b in zip(point,local_max))
                    if checks.get("check_model_bounds") and any(a<0 or b>n for a,b,n in zip(low,high,self.size)):
                        if len(warnings)<limit:
                            warnings.append({"type":"model_bounds","position":point,"bounds":[low,high],
                                             "reason":"方块碰撞范围延伸到结构边界外"})
                    if not checks.get("check_collisions") or len(errors)>=limit:
                        continue
                    bounds = (range(max(0,floor(a)),min(ceil(b),n)) for a,b,n in zip(low,high,self.size))
                    for peer in product(*bounds):
                        if peer==point or not self.full(peer):
                            continue
                        if len(errors)>=limit:
                            break
                        errors.append({"type":"model_overlap","position":point,"other_position":peer,
                                       "reason":"自定义方块碰撞箱与其他实心方块占用相同网格"})
        return errors,warnings


def layout_routes(edit, routes):
    occupancy=Occupancy(edit)
    results=[]
    for route in routes:
        road=route.get("block")
        allowed=None
        if road is not None:
            road=block_id(road)
            def check(point):
                if not occupancy.inside(point):
                    return False
                entry=edit.entry(edit.index(point))
                return entry is not None and block_id(entry["name"])==road
            allowed=check
        start,end=vector(route["from"]),vector(route["to"])
        result=occupancy.connected(start,end,allowed=allowed)
        results.append({"from":start,"to":end,"block":road,**result})
    return results
