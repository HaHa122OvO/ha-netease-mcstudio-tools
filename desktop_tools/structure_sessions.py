"""Durable edit sessions shared by MCP and individual CLI invocations."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile, gettempdir
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED

from structure_preview.nbt import MAX_BYTES, root_tag
from structure_preview.operations import StructureEdit, revision
from structure_preview.placement import apply_blocks
from structure_preview.snbt import encode_document
from .structure_commands import open_edit, save


def root(project):
    token = sha256(os.path.normcase(str(Path(project.folder).resolve())).encode()).hexdigest()[:24]
    path = Path(gettempdir())/"ha-menu-structure-sessions"/token
    path.mkdir(parents=True,exist_ok=True)
    return path


@contextmanager
def session_file(project, args):
    token = args.get("session_id")
    if not isinstance(token,str) or not re.fullmatch(r"[0-9a-f]{32}",token):
        raise ValueError("session_id 格式无效")
    directory = root(project)
    from structure_preview.concurrency import exclusive_structure_change
    target = directory/f"{token}.zip"
    with exclusive_structure_change(target,"session"):
        if not target.is_file():
            raise ValueError("编辑会话不存在")
        yield target


def write_session(path, metadata, history):
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent,delete=False) as stream:
            temporary = Path(stream.name)
            with ZipFile(stream,"w",ZIP_DEFLATED) as archive:
                archive.writestr("session.json",json.dumps(metadata,ensure_ascii=False))
                for i,snapshot in enumerate(history):
                    archive.writestr(f"state-{i}.nbt",snapshot)
        os.replace(temporary,path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def encode_edit(name, edit):
    output = encode_document(name,edit.root,None,b"")
    if len(output)>MAX_BYTES:
        raise ValueError("会话中的结构超过 128 MiB")
    return output


def open_session(project,args):
    document,edit = open_edit(project,args.get("path"))
    token = uuid4().hex
    metadata = {"session_id":token,"path":args["path"],"revision":revision(document),"cursor":0,"saved_cursor":0}
    write_session(root(project)/f"{token}.zip",metadata,[encode_edit(document.name,edit)])
    return metadata


def session_action(project,args,action):
    with session_file(project,args) as path:
        if action == "close":
            path.unlink()
            return {"session_id":args["session_id"],"closed":True}
        with ZipFile(path) as archive:
            metadata = json.loads(archive.read("session.json"))
            entries = [item for item in archive.infolist() if re.fullmatch(r"state-\d+.nbt",item.filename)]
            cursor = metadata["cursor"]
            if any(item.file_size > MAX_BYTES for item in entries):
                raise ValueError("编辑会话包含超出大小上限的结构")
            current = archive.read(f"state-{cursor}.nbt")
            name,root_data,_ = root_tag(current,typed=True)
            edit = StructureEdit(root_data)
            if action == "preview":
                if args.get("render",False):
                    from .structure_images import render_file
                    return {**metadata, **render_file(project,{**args,"path":metadata["path"],"_session_preview":True},
                                                     edit=edit)}
                return {**metadata, "statistics":edit.info(), "dirty":cursor!=metadata["saved_cursor"]}
            history = [archive.read(f"state-{i}.nbt") for i in range(len(entries))]
        outcome = {}
        if action == "apply":
            outcome["operations"] = apply_blocks(edit,args.get("operations"))
            if args.get("dry_run",False):
                return {**metadata,**outcome,"dry_run":True}
            snapshot = encode_edit(name,edit)
            if snapshot != current:
                history[cursor+1:] = [snapshot]
                if metadata["saved_cursor"] > cursor:
                    metadata["saved_cursor"] = -1
                cursor += 1
                while len(history)>16 or (len(history)>1 and sum(map(len,history))>2*MAX_BYTES):
                    history.pop(0)
                    cursor -= 1
                    metadata["saved_cursor"] = max(-1,metadata["saved_cursor"]-1)
        elif action == "undo":
            cursor = max(0,cursor-1)
        elif action == "redo":
            cursor = min(len(history)-1,cursor+1)
        elif action == "save":
            document,_ = open_edit(project,metadata["path"])
            outcome = save(document,edit,{**args,"revision":metadata["revision"]})
            if not outcome.get("dry_run"):
                metadata["revision"] = outcome["revision"]
                metadata["saved_cursor"] = cursor
        metadata["cursor"] = cursor
        write_session(path,metadata,history)
        return {**metadata,**outcome,"dirty":cursor!=metadata["saved_cursor"],"can_undo":cursor>0,
                "can_redo":cursor+1<len(history)}
