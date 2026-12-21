"""Short-lived OS locks shared by structure writes and CLI edit sessions."""
from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
from tempfile import gettempdir
from time import monotonic, sleep


@contextmanager
def exclusive_structure_change(target, kind, *, busy_message="该结构文件或编辑会话正在写入，请稍后重试"):
    canonical = os.path.normcase(str(Path(target).resolve()))
    token = sha256(f"{kind}:{canonical}".encode()).hexdigest()
    root = Path(gettempdir())/"ha-menu-structure-locks"
    root.mkdir(parents=True,exist_ok=True)
    with (root/token).open("a+b") as stream:
        if os.name == "nt":
            from msvcrt import LK_NBLCK, LK_UNLCK, locking
            stream.seek(0)
            acquire = lambda: locking(stream.fileno(),LK_NBLCK,1)
            release = lambda: locking(stream.fileno(),LK_UNLCK,1)
        else:
            from fcntl import LOCK_EX, LOCK_NB, LOCK_UN, flock
            acquire = lambda: flock(stream,LOCK_EX|LOCK_NB)
            release = lambda: flock(stream,LOCK_UN)
        deadline = monotonic()+10
        while True:
            try:
                acquire()
                break
            except OSError as error:
                if monotonic() >= deadline:
                    raise ValueError(busy_message) from error
                sleep(0.05)
        try:
            yield
        finally:
            release()
