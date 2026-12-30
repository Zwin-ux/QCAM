"""Open only the explicitly selected, digest-pinned external public example."""
from dataclasses import dataclass
from pathlib import Path
from qcam_core import mill_material, mill_reference, mill_source
from .qt_compat import QtWidgets as W
from .setup_widgets import action


@dataclass(frozen=True,slots=True)
class Example:
    title: str
    group: str
    path: str
    digest: str
    show: str


def examples():
    for digest,entry in mill_material.SOURCES.items():
        yield Example(entry.name,"Sampled stock","camotics/"+entry.path,digest,"stock")
    for digest,name in mill_reference.CAMOTICS.items():
        if digest not in mill_material.SOURCES:
            path = f"camotics/tests/tplTests/{name}/expect/stdout"
            yield Example(name.removesuffix("Test"),"Generated paths",path,digest,"path")
    for pair in mill_reference.LINUX:
        group = ("Drilling cycles" if pair.path.startswith("g81/") else
                 "Arc studies" if pair.path.startswith("good/") else "Published records")
        yield Example(pair.name,group,"linuxcnc/tests/interp/"+pair.path,pair.source,
                      "record" if group=="Published records" else "path")


CASES = tuple(examples())


class Examples:
    def __init__(self,mill):
        self.mill = mill
        self.root = getattr(mill.window.parentWidget(),"mill_library",None)
        self.button = action("Examples",self.menu,"line","Open a pinned local example")

    def choose(self):
        folder = W.QFileDialog.getExistingDirectory(self.mill,"Open the public study inputs folder")
        if folder:
            self.root = Path(folder)
            self.menu()

    def menu(self):
        self.mill.player.pause()
        if self.root is None:
            self.choose()
            return
        menu = W.QMenu(self.mill)
        groups = {}
        for example in CASES:
            if example.group not in groups:
                groups[example.group] = menu.addMenu(example.group)
            item = groups[example.group].addAction(example.title)
            item.triggered.connect(lambda _,ex=example:self.open(ex))
        menu.addSeparator()
        menu.addAction("Open machine library…").triggered.connect(self.mill.show_machines)
        menu.addAction("Vertical mill in 3D").triggered.connect(lambda:self.mill.show_models("vmc"))
        menu.addAction("Gantry router in 3D").triggered.connect(lambda:self.mill.show_models("router"))
        menu.addAction("Inspect the Carvera Air vise").triggered.connect(self.mill.show_fixture)
        menu.addAction("Choose another inputs folder…").triggered.connect(self.choose)
        menu.exec(self.button.mapToGlobal(self.button.rect().bottomLeft()))
        menu.deleteLater()

    def open(self,example,*,coverage=False,passes=False):
        m = self.mill
        if m.job is not None or m.files.drafts.pending or example not in CASES:
            return False
        m.show_editor()
        if m.editor._refuse_replacement():
            return False
        try:
            if self.root is None or not self.root.is_absolute() or self.root.is_symlink():
                raise ValueError
            path = self.root / example.path
            if (m.editor.in_drafts(path) or not path.resolve().is_relative_to(self.root.resolve())
                    or any(p.is_symlink() for p in path.parents if p.is_relative_to(self.root))):
                raise ValueError
            session = mill_source.Session()
            session.open(path)
            if session.original.digest!=example.digest:
                raise ValueError
        except (OSError,ValueError,RuntimeError):
            m.editor.status.setText("This example is missing or changed. Choose its original inputs folder.")
            return False
        m.editor.adopt(session,path)
        m.request(page="record" if example.show=="record" else "working",
                  preview="coverage" if coverage else "passes" if passes else example.show)
        return True
