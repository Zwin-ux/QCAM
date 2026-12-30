"""An explicit local startup preference. Library bytes never enter this store."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import stat

from qcam_core import setup_project as core
from qcam_core.cutter_library import load_cutters
from .qt_compat import QtCore as C
from .recovery import _private_directory


_LIMIT = 16384
_SCHEMA = "qcam.library/1"
_CHANGED = "The startup library choice changed. Read the current choice before saving."
_INVALID = "Cannot verify the private library setting. The session library is independent."


@dataclass(frozen=True)
class Pin:
    path: Path
    sha256: str


class LibraryMemory:
    def __init__(self,directory):
        self.root=Path(directory)
        self.record=self.root/"library.json"
        self.version=None

    def _pin(self,path,digest):
        core.require(isinstance(path,Path) and path.is_absolute() and ".." not in path.parts
                     and str(path).isprintable() and path.suffix.lower() in (".tools",".json")
                     and not path.is_relative_to(self.root) and not path.is_relative_to(self.root.parent/"Drafts") and type(digest) is str
                     and re.fullmatch(r"[a-f0-9]{64}",digest),_INVALID)
        return Pin(path,digest)

    def _snapshot(self):
        try:
            if not self.root.exists() and not self.root.is_symlink():
                return None,None
            owner=_private_directory(self.root,False)
            try:
                info=self.record.lstat()
            except FileNotFoundError:
                return None,None
            core.require(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and
                         (os.name!="posix" or info.st_uid==os.getuid() and not info.st_mode&0o077),_INVALID)
            raw=core.read_bounded(self.record,_LIMIT)
            doc=json.loads(raw.decode("utf-8"),object_pairs_hook=core._unique)
            core.require(type(doc) is dict and set(doc)=={"schema","path","sha256"}
                         and doc["schema"]==_SCHEMA and type(doc["path"]) is str,_INVALID)
            pin=self._pin(Path(doc["path"]),doc["sha256"])
            core.require(str(pin.path)==doc["path"] and _private_directory(self.root,False)==owner,_INVALID)
            return pin,core.digest(raw)
        except (ValueError,RuntimeError,OSError,RecursionError,TypeError):
            raise ValueError(_INVALID) from None

    def read(self):
        pin,self.version=self._snapshot()
        return pin

    @staticmethod
    def _load(pin):
        try:
            core.require(not pin.path.parent.is_symlink() and not pin.path.is_symlink(),_INVALID)
            return load_cutters(pin.path,expected_sha256=pin.sha256)
        except (ValueError,OSError,RuntimeError):
            raise ValueError("Startup library missing or changed. Choose a library to continue.") from None

    def resolve(self):
        pin=self.read()
        if not pin:
            return None
        library=self._load(pin)
        core.require(self._snapshot()[1]==self.version,_CHANGED)
        return pin,library

    def remember(self,path,expected_sha256):
        pin=self._pin(path,expected_sha256)
        self._load(pin)
        self._commit(pin)
        return pin

    def forget(self):
        self._commit(None)

    def _commit(self,pin):
        guard=None
        try:
            if pin is None and not self.root.exists() and not self.root.is_symlink():
                core.require(self.version is None,_CHANGED)
                return
            owner=_private_directory(self.root,True)
            guard=C.QLockFile(str(self.root/"library.lock"))
            guard.setStaleLockTime(0)
            core.require(guard.tryLock(0),"Another window is updating the startup library.")
            prior,version=self._snapshot()
            core.require(version==self.version and owner==_private_directory(self.root,False),_CHANGED)
            if prior==pin:
                return
            if pin is None:
                self.record.unlink()
                expected=None
            else:
                raw=json.dumps({"schema":_SCHEMA,"path":str(pin.path),"sha256":pin.sha256},
                               ensure_ascii=False,sort_keys=True).encode("utf-8")
                core.require(len(raw)<=_LIMIT,"Choose a shorter library path.")
                expected=core._write_snapshot(self.record,raw,version,_LIMIT)
            core.require(self._snapshot()==(pin,expected) and owner==_private_directory(self.root,False),
                         "Startup choice unconfirmed. Check it before reopening.")
            self.version=expected
        except (OSError,RuntimeError):
            raise ValueError("Cannot save the startup choice. Check the private settings folder.") from None
        finally:
            if guard is not None and guard.isLocked():
                guard.unlock()
