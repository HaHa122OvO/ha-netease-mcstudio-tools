"""MCP descriptions and command-line routing for structure tools."""
from contextlib import nullcontext
from functools import partial
import json

from . import structure_commands as commands
from . import structure_sessions as sessions
from .structure_images import RENDER_OPTIONS, VIEWS, render_batch, render_file, render_layout


T = {"type":"string"}
I = {"type":"integer"}
N = {"type":"number"}
B = {"type":"boolean"}
O = {"type":"object"}
A = {"type":"array"}
POINT = {"type":"array","items":I,"minItems":3,"maxItems":3}
DATA = {"type":["object","string"],"description":"带 $nbt 类型标签的 NBT JSON 对象或其 JSON 文本"}
MASK = {"type":["string","object"],"description":"方块 ID，或 {block, states} 筛选条件"}
OPS = {"type":"array","minItems":1,"items":O,"description":"批量操作。方块支持 set、set_many、fill、clear、replace、hollow、outline、wall、line、circle、ellipse、sphere、cylinder、arch、roof、stairs、scatter、gradient、copy、move、mirror、rotate。坐标为结构内 XYZ；区域两端均包含。"}
REGION = {"from":POINT,"to":POINT}
PAGE = {"offset":I,"limit":I}
FILTERS = {"filter":MASK,"layer":I,"ignore_air":B,"compact":B,"block_entities":B,**REGION,**PAGE}
EDIT = {"revision":T,"dry_run":B,"validate":B}
PLACEMENT = {**EDIT,**REGION,"destination":POINT,"rotation":I,"mirror":{"enum":["x","z","xz"]},
             "ignore_air":B,"include_entities":B}
FIO = {"path":T}
SID = {"session_id":T}
VIEWS_SCHEMA = {"enum":list(VIEWS)}
RENDER = {**REGION,"view":VIEWS_SCHEMA,"width":I,"height":I,"yaw":N,"pitch":N,"min_y":I,"max_y":I,
          "hidden_blocks":{"type":"array","items":T},"texture_overrides":O,
          "section_axis":{"enum":["x","y","z"]},"section_coordinate":I,"animation_time":N,
          **dict.fromkeys(("show_grid","show_bounds","hide_roof","render_custom_models","render_entities","ambient_occlusion",
                           "lighting","transparent_background","overwrite","inline"),B),
          "output":{"type":"string","description":"本机 PNG 绝对路径"}}
PLACEMENTS = {"type":"array","minItems":1,"items":{"type":"object","required":["path"],
               "properties":{"path":T,"offset":POINT}}, "description":"路径与建筑群内 XYZ 偏移"}
SESSION_OPS = {**SID,"operations":OPS,"dry_run":B}


def enhanced_read(project,args):
    if args.get("palette_only"):
        return commands.palette(project,args)
    if any(key in args for key in ("from","to","filter","compact","ignore_air","layer","block_entities")):
        if "position" in args:
            raise ValueError("position 读取方块实体时不能同时读取区域")
        return commands.region(project,args)
    return commands.read_structure_json(project,args.get("path"),args.get("position"),args.get("offset"),args.get("limit"))


def custom_info(project,args):
    from pathlib import Path
    from structure_preview.models import project_models
    from structure_preview.operations import block_id
    catalog = project_models(Path(project.folder))
    info = catalog.describe(block_id(args.get("block")))
    if not info["registered"]:
        raise ValueError("当前作品未注册该自定义方块")
    if not args.get("include_geometry",True):
        info.pop("geometry_definition",None)
    return info


# One catalog for both entry points. Legacy CLI spellings retain their positional arguments.
CATALOG = (
    ("create_structure_file","structure-create","用带类型的 JSON 或尺寸与填充方块创建结构",commands.create,
     {**FIO,"data":DATA,"root_name":T,"size":POINT,"fill":T,"states":O,"origin":POINT},("path",)),
    ("read_structure_file","structure-read","读取 NBT JSON、单个方块实体或指定区域，可返回紧凑数据和调色板",enhanced_read,
     {**FIO,"position":POINT,"palette_only":B,**FILTERS},("path",)),
    ("write_structure_file","structure-write","完整写入、按坐标写回方块实体或原子批量编辑方块",commands.write,
     {**FIO,"data":DATA,"position":POINT,"operations":OPS,"atomic":B,**EDIT},("path",)),
    ("render_structure_file","structure-render","按相机、楼层、剖面和模型选项将结构渲染为 PNG",render_file,
     {**FIO,**RENDER},("path",)),
    ("get_structure_info","structure-info","查看结构尺寸、体积、方块和实体统计",commands.info,FIO,("path",)),
    ("get_structure_region","structure-region","读取 XYZ 区域方块和状态，支持分页与方块筛选",commands.region,{**FIO,**FILTERS},("path",)),
    ("get_structure_slice","structure-slice","输出指定轴的方块切片，支持字符地图、数组和 PNG",
     commands.slice_read,{**FIO,**RENDER,**PAGE,"axis":{"enum":["x","y","z"]},"coordinate":I,"format":{"enum":["array","text","png"]},"layer":I},
     ("path","coordinate")),
    ("find_structure_blocks","structure-find","按标识和方块状态查找坐标",
     partial(commands.region,only_matches=True),{**FIO,**FILTERS},("path","filter")),
    ("get_structure_palette","structure-palette","读取调色板及每层的实际使用次数",commands.palette,FIO,("path",)),
    ("edit_structure_blocks","structure-edit","按坐标批量放置、填充、替换、生成形体和复制方块",
     commands.edit_blocks,{**FIO,"operations":OPS,"atomic":B,**EDIT},("path","operations")),
    ("edit_structure_entities","structure-entities","按列表索引批量添加、修改和删除实体 NBT",
     commands.edit_entities,{**FIO,"operations":A,**EDIT},("path","operations")),
    ("edit_structure_block_entities","structure-block-entities","按坐标批量写入、合并和移除方块实体 NBT",
     commands.edit_block_entities,{**FIO,"operations":A,**EDIT},("path","operations")),
    ("validate_structure","structure-validate","检查 Bedrock NBT、方块状态、调色板、方块实体与自定义注册",
     commands.validate,{**FIO,"checks":O,"limit":I,"routes":A},("path",)),
    ("render_structure_region","structure-render-region","渲染结构内指定 XYZ 区域",render_file,{**FIO,**RENDER},("path","from","to")),
    ("get_custom_block_info","structure-custom-block","查询自定义方块、模型、贴图、碰撞箱和变种",custom_info,
     {"block":T,"include_geometry":B},("block",)),
    ("transform_structure","structure-transform","旋转、镜像结构及朝向，或移动结构世界原点",
     commands.transform,{**FIO,**EDIT,"rotation":I,"mirror":T,"offset":POINT,"output":T},("path",)),
    ("copy_structure_region","structure-copy-region","在结构内或两个结构间复制区域、方块实体和实体",
     commands.transfer,{**FIO,**PLACEMENT,"target_path":T,"target_revision":T},("path","from","to","destination")),
    ("move_structure_region","structure-move-region","在同一结构内移动区域，支持重叠移动",
     partial(commands.transfer,moving=True),{**FIO,**PLACEMENT},("path","from","to","destination")),
    ("resize_structure","structure-resize","按指定尺寸和锚点扩大或裁剪结构",commands.resize,
     {**FIO,**EDIT,"size":POINT,"anchor":{"enum":["min","center","max"]},"offset":POINT,"fill":T,"output":T},("path","size")),
    ("merge_structures","structure-merge","将多个结构按偏移合并为新结构，可检查占用重叠",commands.merge,
     {"structures":PLACEMENTS,"output":T,"dry_run":B,"check_overlap":B},("structures",)),
    ("split_structure","structure-split","将大型结构按分块尺寸拆成多个结构",commands.split,
     {**FIO,"size":POINT,"output_prefix":T,"revision":T,"dry_run":B},("path","size","output_prefix")),
    ("replace_structure_palette","structure-replace-palette","批量替换调色板材料与状态",commands.replace_palette,
     {**FIO,**EDIT,"replacements":{"type":"array","items":O,"description":"每项包含 source、target，可指定 states 或 keep_states"}},("path","replacements")),
    ("backup_structure","structure-backup","使用通用备份保存原始结构文件",commands.backup,{**FIO,"revision":T},("path",)),
    ("restore_structure","structure-restore","按通用备份 ID 还原结构文件",commands.restore,
     {"backup_id":T,"revision":T,"dry_run":B},("backup_id",)),
    ("compare_structures","structure-compare","比较结构尺寸、两层方块、方块实体与实体",commands.compare,
     {**FIO,"other_path":T,"limit":I},("path","other_path")),
    ("render_structure_layout","structure-render-layout","渲染多结构布局并检查重叠",
     render_layout,{"structures":PLACEMENTS,"check_overlap":B,"routes":A,**RENDER},("structures",)),
    ("render_structure_batch","structure-render-batch","一次渲染多张不同结构或视角的 PNG",render_batch,
     {"items":{"type":"array","items":{"type":"object","properties":{**FIO,**RENDER},"required":["path"]}}},("items",)),
    ("open_structure_session","structure-session-open","打开编辑会话并记录当前文件版本",sessions.open_session,FIO,("path",)),
    ("apply_structure_operations","structure-session-apply","在会话中执行批量编辑，暂不写结构源文件",
     partial(sessions.session_action,action="apply"),SESSION_OPS,("session_id","operations")),
    ("preview_structure_session","structure-session-preview","查看会话内未保存的结构统计或 PNG",
     partial(sessions.session_action,action="preview"),{**SID,**RENDER,"render":B},("session_id",)),
    ("undo_structure_operations","structure-session-undo","撤销会话里的上一批编辑",
     partial(sessions.session_action,action="undo"),SID,("session_id",)),
    ("redo_structure_operations","structure-session-redo","重做会话里的后一批编辑",
     partial(sessions.session_action,action="redo"),SID,("session_id",)),
    ("save_structure_session","structure-session-save","校验并写回会话，检查源文件版本",
     partial(sessions.session_action,action="save"),{**SID,"validate":B,"dry_run":B},("session_id",)),
    ("close_structure_session","structure-session-close","释放会话数据",
     partial(sessions.session_action,action="close"),SID,("session_id",)),
)

TOOLS = tuple({"name":name,"description":description,"inputSchema":{
    "type":"object","required":["id",*required],"properties":{"id":T,**properties}
}} for name,_,description,_,properties,required in CATALOG)
MCP_TOOLS = {item[0]:item for item in CATALOG}
CLI_TOOLS = {item[1]:item for item in CATALOG}
LEGACY = {"structure-read","structure-write","structure-create","structure-render"}
MUTATIONS = {"create_structure_file","write_structure_file","edit_structure_blocks","edit_structure_entities",
             "edit_structure_block_entities","transform_structure","copy_structure_region","move_structure_region",
             "resize_structure","merge_structures","split_structure","replace_structure_palette","restore_structure",
             "backup_structure","open_structure_session","apply_structure_operations","undo_structure_operations",
             "redo_structure_operations","save_structure_session","close_structure_session"}



def invoke(project,name,args):
    _,_,_,handler,properties,required = MCP_TOOLS[name]
    missing = [key for key in required if key not in args]
    if missing:
        raise ValueError("缺少参数：" + "、".join(missing))
    unknown = set(args)-set(properties)-{"id"}
    if unknown:
        raise ValueError("未知参数：" + "、".join(sorted(unknown)))
    try:
        if name in MUTATIONS:
            from structure_preview.concurrency import exclusive_structure_change
            lock = exclusive_structure_change(project.folder,"project")
        else:
            lock = nullcontext()
        with commands.WRITE_LOCK,lock:
            return handler(project,args)
    except (KeyError,TypeError,IndexError,OverflowError,RecursionError,EOFError) as error:
        raise ValueError(f"结构或参数格式无效：{error}") from error


def add_cli(subparsers):
    from pathlib import Path
    for _,key,description,_,properties,required in CATALOG:
        if key in LEGACY:
            continue
        parser = subparsers.add_parser(key,help=description,description=description)
        parser.add_argument("project")
        if "path" in required:
            parser.add_argument("path")
        for option, schema in properties.items():
            if option == "path":
                continue
            flag = "--"+option.replace("_","-")
            kwargs = {"help":schema["description"]} if "description" in schema else {}
            if schema is POINT:
                kwargs.update(type=int,nargs=3,metavar=("X","Y","Z"))
            elif schema is B:
                from argparse import BooleanOptionalAction
                kwargs["action"] = BooleanOptionalAction
            elif schema in (I,N):
                kwargs["type"] = int if schema is I else float
            elif "enum" in schema:
                kwargs["choices"] = schema["enum"]
            elif isinstance(schema.get("type"),list) or schema.get("type") in ("array","object"):
                kwargs["type"] = cli_json
            parser.add_argument(flag,default=None,**kwargs)
        parser.add_argument("--params",type=Path,help="从 UTF-8 JSON 文件合并参数，命令行选项优先")


def cli_json(text):
    from pathlib import Path
    if text.startswith("@"):
        return json.loads(Path(text[1:]).read_text(encoding="utf-8-sig"))
    if text[:1] not in ("{","[","\""):
        return text
    return json.loads(text)


def cli_invoke(project,args):
    name,_,_,_,properties,_ = CLI_TOOLS[args.file_action]
    params = json.loads(args.params.read_text(encoding="utf-8-sig")) if getattr(args,"params",None) else {}
    if not isinstance(params,dict):
        raise ValueError("--params 文件需要 JSON 对象")
    for key in properties:
        if (value := getattr(args,key,None)) is not None:
            params[key] = value
    if getattr(args,"source",None):
        params["data"] = args.source.read_text(encoding="utf-8-sig")
    if args.file_action == "structure-render":
        params["output"] = str(args.output.absolute())
        params["inline"] = False
    if args.file_action in ("structure-slice","structure-render-region","structure-render-layout","structure-session-preview") and "output" in params:
        from pathlib import Path
        params["output"] = str(Path(params["output"]).absolute())
        params.setdefault("inline",False)
    result = invoke(project,name,params)
    if args.file_action == "structure-read" and not getattr(args,"metadata",False) and "data" in result:
        return result["data"]
    if isinstance(result,dict):
        from base64 import b64encode
        if image := result.pop("image_png",None):
            result["image_base64"] = b64encode(image).decode("ascii")
        if images := result.pop("images_png",None):
            result["images_base64"] = [b64encode(item).decode("ascii") for item in images]
    return result
