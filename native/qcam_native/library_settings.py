"""Startup is opt-in. Changing a preference never replaces the active study."""
from .setup_widgets import WorkspaceDialog, action, box, label, rule
from .qt_compat import Qt


class LibrarySettings(WorkspaceDialog):
    def __init__(self,sim):
        super().__init__(sim.host)
        self.sim=sim
        self.setWindowTitle("Startup library")
        self.resize(525,414)
        col=box(self,margins=(23,22,23,21),spacing=12)
        col.addWidget(label("Startup library","big"))
        col.addWidget(label("The default is session only. Remembering a library stores its path and "
                            "SHA-256 on this Mac. Create Mill opens it automatically only if the bytes still match.",
                            "muted",True))
        col.addWidget(rule())
        col.addWidget(label("CURRENT SESSION","eyebrow"))
        self.session=label("No library connected","",True)
        col.addWidget(self.session)
        col.addWidget(label("NEXT LAUNCH","eyebrow"))
        self.next_launch=label("","",True)
        col.addWidget(self.next_launch)
        for field in (self.session,self.next_launch):
            field.setTextInteractionFlags(Qt.TextSelectableByMouse)
        col.addStretch()
        self.note=label("Changing this setting leaves your open study in place.","muted",True)
        col.addWidget(self.note)
        row=box(horizontal=True)
        self.forget=action("Forget",self.remove,"line","Remove the remembered path and fingerprint")
        self.remember=action("Remember current",self.set_current,"main")
        self.close_button=action("Close",self.accept,"line")
        row.addWidget(self.forget)
        row.addStretch()
        row.addWidget(self.remember)
        row.addWidget(self.close_button)
        col.addLayout(row)
        self.refresh()

    def refresh(self):
        sim=self.sim
        if sim.library:
            self.session.setText(f"{sim.library_path}\nSHA-256   {sim.library.sha256[:16]}…")
            self.session.setToolTip(sim.library.sha256)
        self.forget.setEnabled(False)
        self.remember.setEnabled(False)
        try:
            pin=sim.memory.read()
        except ValueError as exc:
            self.next_launch.setText(str(exc))
            return
        self.next_launch.setText(f"{pin.path}\nSHA-256   {pin.sha256[:16]}…" if pin else "Session only")
        self.next_launch.setToolTip(pin.sha256 if pin else "")
        self.forget.setEnabled(bool(pin))
        same=pin and sim.library and (pin.path,pin.sha256)==(sim.library_path,sim.library.sha256)
        self.remember.setText("Replace startup library" if pin and not same else "Remember current")
        self.remember.setEnabled(bool(sim.library and not same))
        self.remember.setAccessibleName(self.remember.text())

    def set_current(self):
        sim=self.sim
        if not self.remember.isEnabled() or not sim.library:
            return
        try:
            sim.memory.remember(sim.library_path,sim.library.sha256)
            self.note.setText("On the next launch Create Mill will check this exact library.")
            sim.host.home.startup.setText("Startup library…")
        except ValueError as exc:
            self.note.setText(str(exc))
        self.refresh()

    def remove(self):
        if not self.forget.isEnabled():
            return
        try:
            self.sim.memory.forget()
            issue=self.sim.startup_issue
            if issue and self.sim.library_issue==issue:
                self.sim.library_issue=""
            if issue and self.sim.host.alert.text()==issue:
                self.sim.host.message()
            self.sim.startup_issue=""
            self.note.setText("Startup choice removed. This session is unchanged.")
            self.sim.host.home.startup.setText("Startup library…")
        except ValueError as exc:
            self.note.setText(str(exc))
        self.refresh()
