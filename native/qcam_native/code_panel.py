"""Optional client handoff and a separate, explicit review grant."""
import json
from pathlib import Path

from . import terminal, review_access
from .design import PLATE
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from .setup_widgets import action, box, label, rule, WorkspaceDialog
from .studio import decorate


CLIENTS = {
    "codex": ("Codex", "https://developers.openai.com/codex/cli/"),
    "claude": ("Claude Code", "https://code.claude.com/docs/en/quickstart"),
}
INSTALL_COMMANDS = {
    "Claude Code": ("claude plugin marketplace add ./Create-Mill-Marketplace",
                    "claude plugin install qcam@qcam-local"),
    "Codex": ("codex plugin marketplace add ./Create-Mill-Marketplace",
              "codex plugin add qcam@qcam-local"),
}
MARKET_HELP = ("Copy Create-Mill-Marketplace to a permanent folder. Open Terminal in that folder "
               "and run these commands. Requires Node.js.\n")
PLUGINS = {
    "Claude Desktop": ("Create-Mill.mcpb",
        "Open Create-Mill.mcpb in Claude Desktop. Review the permissions and install the extension. "
        "You can also choose Install Extension in the advanced extension settings."),
    "ChatGPT Desktop": ("Create-Mill-Desktop.zip",
        "Where plugin uploads are enabled, choose Plugins → Add ZIP file on the web. "
        "Select Create-Mill-Desktop.zip. Install Create Mill and start a local chat in the desktop app. The tools need Node.js."),
    "Claude Code": ("Create-Mill-Marketplace",
        MARKET_HELP + "After installing qcam@qcam-local, start a new Claude Code session."),
    "Codex": ("Create-Mill-Marketplace",
        MARKET_HELP + "Start a new Codex session. Use /plugins to manage Create Mill."),
    "Browser chat": ("Create-Mill-Chat.zip",
        "In ChatGPT, use Plugins → Add ZIP file to import Create-Mill-Chat.zip where available. "
        "You can also paste a copied summary directly into a chat. Web chats cannot read this Mac."),
}


def attach(owner, bar, *, mill=False):
    owner.review_access = review_access.ReviewAccess(owner)
    # Use a separate row only while sharing so the title and Stop action both fit.
    owner.sharing_band = W.QWidget()
    owner.sharing_band.setObjectName("reviewGrant")
    owner.sharing_band.setStyleSheet(PLATE.style("""
        QWidget#reviewGrant{background:#fff3df;border-bottom:1px solid #ebc791}
        QWidget#reviewGrant QLabel{color:$warning;font-weight:550}
        QWidget#reviewGrant QPushButton{min-height:25px;color:$warning;border:1px solid #cf963f}
        QWidget#reviewGrant QPushButton:focus{border:2px solid $focus}
    """))
    line = box(owner.sharing_band,True,(16,4,14,4))
    owner.share_status = label()
    line.addWidget(owner.share_status,1)
    owner.stop_sharing = action("Stop sharing counts", owner.review_access.stop, "line",
                                "Stop sharing the current summary with local apps")
    line.addWidget(owner.stop_sharing)
    owner.sharing_band.hide()
    owner.code_button = action("Code", lambda: show(owner), tip="Code · Terminal and Create Mill plugins")
    bar.addWidget(decorate(owner.code_button,"terminal","#ebf0f7" if mill else "#222a35",18))


def actions(owner):
    yield "Code  ·  Terminal, Codex, Claude and ChatGPT plugins", owner.code_button, "Assistant"
    yield "Stop sharing counts  ·  Review", owner.stop_sharing, "Assistant"


def show(owner):
    if (not owner.code_button.isVisible() or not owner.code_button.isEnabled()
            or W.QApplication.activeModalWidget() not in (None,owner)):
        return
    if getattr(owner,"mill",None):
        owner.mill.player.pause()
    else:
        owner.simulation.pause()
    dialog = CodeDialog(owner)
    try:
        dialog.exec()
    finally:
        dialog.deleteLater()


def _external(url):
    if W.QApplication.platformName() in ("offscreen","minimal"):
        return False
    return G.QDesktopServices.openUrl(url)


def _package_folder():
    root = Path(__file__).resolve().parents[1]
    if root.name=="App" and root.parent.name=="Resources" and root.parent.parent.name=="Contents":
        return root.parent / "Plugins"
    return None


def _mill_values(side):
    blocker = side["blocker"]
    marker = "Seen" if side["ended"] else "Unassessed" if blocker else "Missing"
    stop = f'{blocker["line"]:,} · {blocker["code"].replace("_", " ")}' if blocker else "None"
    return (f'{side["last_line"]:,} / {side["lines"]:,}', f'{side["events"]:,}',
            f'{side["motions"]:,}', f'{side["warnings"]:,}', marker, stop,
            f'{side["unassessed_lines"]:,}')


def description(summary):
    """Human labels for every shared measurement. The exact JSON stays one click away."""
    kind = summary["kind"]
    if kind == "design":
        return "Design", "Recognition on the primary STEP part", (
            ("Faces", f'{summary["faces"]:,}'),
            ("Recognized features", f'{summary["features"]:,}'),
            ("Through holes", f'{summary["through_holes"]:,}'),
            ("Blind holes", f'{summary["blind_holes"]:,}'),
            ("Slots", f'{summary["slots"]:,}'),
            ("Other features", f'{summary["other_features"]:,}'),
        )
    if kind == "cam":
        total = summary["features"]
        first = summary["first_issue"]
        headline = f'{summary["full"]:,} of {total:,} openings fully covered' if total else "No openings assessed"
        return "CAM", headline, (
            ("Full", f'{summary["full"]:,}'),
            ("Partial", f'{summary["partial"]:,}'),
            ("Unresolved", f'{summary["unresolved"]:,}'),
            ("Unsupported", f'{summary["unsupported"]:,}'),
            ("Unclassified faces", f'{summary["unclassified_faces"]:,}'),
            ("First issue", f'Feature {first:,} · {summary["first_status"]}' if first else "None"),
        )
    labels = ("Last line / total", "Events", "Motions", "Warnings", "End marker", "Blocker", "Unassessed lines")
    rows = zip(labels, _mill_values(summary["original"]), _mill_values(summary["working"]))
    return "Virtual Mill", "Original and working copy", (("", "Original", "Working"), *rows)


class SummaryGrid(W.QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("counts")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setAccessibleName("Review counts")
        self.setStyleSheet(PLATE.style("""
            QWidget#counts {background:#f6f8fc;border:1px solid #d8e0ed;border-radius:${radius}px}
            QLabel#value {color:$ink;font-weight:550}
        """))
        grid = W.QGridLayout(self)
        grid.setContentsMargins(13, 8, 13, 8)
        grid.setSpacing(2)
        grid.setColumnStretch(0, 1)
        self.rows = []
        for i in range(8):
            row = [label("", "value" if j else "") for j in range(3)]
            for j, field in enumerate(row):
                if j:
                    field.setAlignment(Qt.AlignVCenter | Qt.AlignRight)
                grid.addWidget(field, i, j)
            self.rows.append(row)

    def display(self, values):
        columns = len(values[0])
        self.layout().setColumnStretch(1, int(columns == 3))
        self.layout().setColumnStretch(2, int(columns == 3))
        for i, row in enumerate(self.rows):
            for j, field in enumerate(row):
                used = i < len(values) and j < columns
                field.setText(values[i][j] if used else "")
                field.setVisible(used)
                if used:
                    name = values[i][0] + (" " + values[0][j] if j and columns == 3 else "")
                    field.setAccessibleName((name + " " + values[i][j]).strip() if j else name)


class CodeDialog(WorkspaceDialog):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.access = owner.review_access
        self.setWindowTitle("Code")
        self.resize(568,506)
        layout = box(self,margins=(24,16,24,16),spacing=12)
        self.tabs = W.QTabBar()
        self.tabs.setAccessibleName("Code options")
        self.tabs.setExpanding(False)
        self.tabs.setFocusPolicy(Qt.StrongFocus)
        self.pages = W.QStackedWidget()
        self.notice = label("","muted",True)
        self.notice.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.notice.setFocusPolicy(Qt.NoFocus)
        layout.addWidget(self.tabs)
        layout.addWidget(self.pages,1)
        for title,fill in (("Terminal",self._clients),("Share review",self._sharing),("Plugins",self._plugins)):
            self.tabs.addTab(title)
            page = W.QWidget()
            self.pages.addWidget(page)
            fill(box(page,spacing=10))
        self.tabs.currentChanged.connect(self._switch)
        self.access.stopped.connect(self._ended)
        layout.addWidget(rule())
        footer = box(horizontal=True,spacing=12)
        footer.addWidget(self.notice,1)
        self.close_button = action("Done", self.accept, "line")
        footer.addWidget(self.close_button)
        layout.addLayout(footer)
        self.tabs.setFocus()
        self._switch(0)

    def _switch(self, index):
        self.pages.setCurrentIndex(index)
        self.notice.clear()
        if index == 0:
            self.refresh()
        elif index == 1:
            self.preview()

    def _clients(self, col):
        col.setSpacing(16)
        heading = box(horizontal=True)
        heading.addWidget(label("Open in Terminal","big"),1)
        self.retry = action("Check again",self.refresh,"line",tip="Check standard command-line installation folders")
        heading.addWidget(self.retry)
        col.addLayout(heading)
        self.client_help = label("", "muted", True)
        col.addWidget(self.client_help)
        self.rows = {}
        for client,(name,_) in CLIENTS.items():
            col.addWidget(rule())
            row = box(horizontal=True,spacing=8)
            fields = box(spacing=4)
            fields.addWidget(label(name,"heading"))
            hint = label("","muted",True)
            fields.addWidget(hint)
            row.addLayout(fields,1)
            login = action("Sign in",lambda key=client:self.launch(key,"login"),"line")
            start = action("Open",lambda key=client:self.launch(key,"open"),"main")
            guide = action("Install guide ↗",lambda key=client:self.guide(key),"line",
                           "Open the official "+name+" installation guide")
            self.rows[client] = hint,login,start,guide
            for button in (login,start,guide):
                row.addWidget(button)
            col.addLayout(row)
        col.addWidget(rule())
        col.addWidget(label("Working with a part","heading"))
        self.working = label("", "", True)
        col.addWidget(self.working)
        col.addStretch()

    def refresh(self):
        self.notice.clear()
        for client,(hint,login,start,guide) in self.rows.items():
            name = CLIENTS[client][0]
            found = terminal.executable(client) is not None
            direct = found and W.QApplication.platformName()=="cocoa" and _package_folder() is not None
            guide.setVisible(not found)
            hint.setText("Command available   ·   " + terminal.COMMANDS[client,"open"] if found
                         else "Command not found in standard folders")
            for button,intent,title in ((login,"login","Sign in"),(start,"open","Open")):
                button.setVisible(found or intent=="login")
                text = title if direct else "Copy "+("sign-in" if intent=="login" else "command")
                button.setText(text)
                button.setAccessibleName(text+" · "+name)
                button.setToolTip(("Run in Terminal   " if direct else "Copy   ")+terminal.COMMANDS[client,intent])
                button.setProperty("launch",direct)
        direct = any(start.property("launch") for _, _, start, _ in self.rows.values())
        if direct:
            self.client_help.setText("Choose Open to use an existing login. Sign in opens the client’s login screen.")
        elif any(start.isVisibleTo(self) for _, _, start, _ in self.rows.values()):
            self.client_help.setText("Use Copy command for an existing login, or Copy sign-in for a new one.")
        else:
            self.client_help.setText("Install one client, then choose Check again. You can also copy a sign-in command.")
        context = "Open and Sign in use a separate folder. " if direct else ""
        self.working.setText(context + "Pasted commands run in your current Terminal folder. "
                             "Choose an empty folder first. Use Share review to discuss a part.")
        self.notice.setText("Sign-in and account details stay with the client.")

    def launch(self, client, intent):
        button = self.rows[client][1 if intent=="login" else 2]
        if not button.isEnabled() or not button.isVisibleTo(self):
            return
        command = terminal.COMMANDS[client,intent]
        if not button.property("launch"):
            W.QApplication.clipboard().setText(command)
            self.notice.setText(f"Copied {command}. Check your current folder before pasting in Terminal.")
            return
        if terminal.request(client,intent,W.QApplication.platformName()):
            self.notice.setText("Continue in Terminal. Your client may open a browser." if intent=="login"
                                else "Launch requested. Continue in Terminal.")
        else:
            self.notice.setText(f"Terminal did not open. Check the installation or run {command} yourself.")

    def guide(self, client):
        url = CLIENTS[client][1]
        if not _external(C.QUrl(url)):
            self.notice.setText(url)

    def _sharing(self, col):
        self.current = self.summary = None
        self.review_title = label("","big")
        self.details = label("","",True)
        self.details.setTextInteractionFlags(Qt.TextSelectableByMouse)
        heading = box(horizontal=True)
        heading.addWidget(self.review_title,1)
        self.toggle = action("Show data", self.toggle_data, "line")
        heading.addWidget(self.toggle)
        col.addLayout(heading)
        col.addWidget(self.details)
        self.raw = W.QPlainTextEdit()
        self.raw.setReadOnly(True)
        self.raw.setAccessibleName("Exact review summary")
        self.raw.setFont(G.QFontDatabase.systemFont(G.QFontDatabase.FixedFont))
        self.raw.setMinimumHeight(76)
        self.readout = W.QStackedWidget()
        self.grid = SummaryGrid()
        self.readout.addWidget(self.grid)
        self.readout.addWidget(self.raw)
        col.addWidget(self.readout,1)
        self.scope = label("","muted",True)
        self.scope.setMinimumHeight(4 * self.scope.fontMetrics().lineSpacing())
        col.addWidget(self.scope)
        self.buttons = box(horizontal=True)
        self.copy = action("Copy summary",self.copy_review,"line")
        self.share = action("Share for 10 minutes",self.grant,"main")
        self.stop = action("Stop sharing counts",self.revoke,"line")
        self.buttons.addWidget(self.copy)
        self.locate = action("", self.inspect_issue, "line")
        self.buttons.addWidget(self.locate)
        self.buttons.addStretch()
        self.buttons.addWidget(self.share)
        self.buttons.addWidget(self.stop)
        col.addLayout(self.buttons)

    def toggle_data(self):
        self.readout.setCurrentWidget(self.raw if self.readout.currentWidget() is self.grid else self.grid)
        self.toggle.setText("Show data" if self.readout.currentWidget() is self.grid else "Show counts")
        self.toggle.setAccessibleName(self.toggle.text())

    def preview(self):
        self.access.check()
        self.current = review_access.source(self.owner)
        self.summary = None
        if self.current is not None:
            try:
                self.summary = review_access.counts(self.owner,self.current)
            except ValueError:
                self.current = None
        enabled = self.summary is not None
        self.copy.setEnabled(enabled)
        self.readout.setVisible(enabled)
        self.toggle.setVisible(enabled)
        if self.readout.currentWidget() is self.raw:
            self.toggle_data()
        active = self.access.server is not None
        self.share.setVisible(not active)
        linked = enabled and review_access.supported() and self.access.linked()
        self.share.setEnabled(enabled and review_access.supported() and not linked)
        self.stop.setVisible(active)
        self.locate.hide()
        if not enabled:
            self.raw.clear()
            self.grid.display((("", ""),))
            self.review_title.setText("No review to share")
            self.details.setText("Open a single STEP part in Design, view its CAM study or "
                                 "assess a program in Virtual Mill. Return here to see the summary.")
            self.scope.setText("Nothing is shared until you choose to share or copy a summary.")
            return
        title, headline, rows = description(self.summary)
        self.review_title.setText(title+" review")
        self.details.setText(headline)
        self.grid.display(rows)
        issue = self._destination()
        if issue:
            target, number = issue
            caption = f"Show {target} {number:,}"
            self.locate.setText(caption)
            self.locate.setAccessibleName(caption)
            self.locate.setToolTip("Inspect this result in Create Mill without copying data or starting a new share")
            self.locate.show()
        self.raw.setPlainText(json.dumps(self.summary,indent=2,allow_nan=False))
        if not review_access.supported():
            self.scope.setText("Local sharing is unavailable here. Copy the summary to use it in a chat. "
                               "Your assistant may send these counts to its provider.")
            self.notice.setText("Review the data before copying it.")
            return
        if linked:
            self.scope.setText("A CAM Link is open or its connection remains. Link lets local apps read detailed "
                               "results and navigate playback. Choose Stop link in CAM before sharing counts. "
                               "You can still copy this summary.")
            self.notice.setText("Copying a summary leaves CAM Link unchanged.")
            return
        self.scope.setText("For 10 minutes, any app under your Mac account can read these counts. "
                           "An assistant may send them to its provider. Stopping cannot recall copies. "
                           "No files, paths, dimensions or code are included.")
        self.notice.setText("Shared locally. Stop sharing counts here or below the header." if active
                            else "Copy for chat, or share with an installed Create Mill plugin.")

    def _destination(self):
        if self.summary and self.summary["kind"] == "cam" and self.summary["first_issue"]:
            return "feature", self.summary["first_issue"]
        if self.summary and self.summary["kind"] == "mill":
            block = self.summary["working"]["blocker"]
            if block:
                return "line", block["line"]
        return None

    def _current(self):
        try:
            return self.summary is not None and self.summary == review_access.counts(self.owner, self.current)
        except ValueError:
            return False

    def inspect_issue(self):
        # A local, user-initiated jump only. No value is supplied by a client.
        issue = self._destination()
        if not issue or not self._current():
            self.preview()
            self.notice.setText("The review changed. Check it before navigating.")
            return
        target, number = issue
        self.accept()
        if target == "feature":
            self.owner.simulation.jump(number - 1)
        else:
            self.owner.mill.show_working_blocker(number)

    def copy_review(self):
        if self._current():
            W.QApplication.clipboard().setText(review_access.encode(self.summary).decode("ascii").strip())
            self.notice.setText("Copied. Paste only into a chat you trust.")
        else:
            self.preview()
            self.notice.setText("The review changed. Check it before copying.")

    def grant(self):
        if self.summary is not None and self.access.start(self.current,self.summary):
            self.accept()
        else:
            self.preview()
            self.notice.setText("Could not share. Check the current review and other Create Mill windows, or copy the summary.")

    def _ended(self):
        if self.isVisible() and self.tabs.currentIndex()==1:
            self.stop.hide()
            self.share.show()
            self.notice.setText("The review share has ended.")

    def revoke(self):
        self.access.stop()
        self.preview()
        self.notice.setText("Sharing stopped.")

    def _plugins(self, col):
        col.setSpacing(11)
        col.addWidget(label("Add Create Mill to your assistant","big"))
        self.client = W.QComboBox()
        self.client.setAccessibleName("Install a Create Mill plugin for")
        self.client.addItems(PLUGINS.keys())
        choose = box(horizontal=True)
        choose.addWidget(self.client,1)
        self.reveal = decorate(action("Show plugin files",self.reveal_files,"line"),"open")
        choose.addWidget(self.reveal)
        col.addLayout(choose)
        self.instructions = label("","",True)
        self.instructions.setAccessibleName("Plugin installation instructions")
        self.instructions.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        col.addWidget(self.instructions)
        self.steps = W.QWidget()
        rows = box(self.steps, spacing=5)
        self.commands = []
        for index in range(2):
            row = box(horizontal=True)
            text = label()
            text.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
            text.setFont(G.QFontDatabase.systemFont(G.QFontDatabase.FixedFont))
            text.setStyleSheet(PLATE.style("color:$ink;background:#f4f6fa;padding:6px 8px;border-radius:4px"))
            copy = action(f"Copy {index+1}", lambda i=index: self.copy_install(i), "line")
            row.addWidget(text,1)
            row.addWidget(copy)
            rows.addLayout(row)
            self.commands.append((text, copy))
        col.addWidget(self.steps)
        col.addWidget(rule())
        col.addWidget(label("Try a review","heading"))
        self.example = label("", "", True)
        col.addWidget(self.example)
        self.prompt = "What should I check first in this Create Mill review?"
        self.try_prompt = action("Copy question", self.copy_prompt, "line")
        col.addWidget(self.try_prompt,0,Qt.AlignLeft)
        col.addStretch()
        self.client.currentIndexChanged.connect(self.instructions_for)
        self.instructions_for()

    def copy_prompt(self):
        W.QApplication.clipboard().setText(self.prompt)
        self.notice.setText("Question copied. Your review stays in Create Mill.")

    def copy_install(self, index):
        commands = INSTALL_COMMANDS.get(self.client.currentText())
        if commands and self.steps.isVisibleTo(self) and self.commands[index][1].isEnabled():
            W.QApplication.clipboard().setText(commands[index])
            self.notice.setText(f"Command {index+1} copied. Run it from the folder containing Create-Mill-Marketplace.")

    def instructions_for(self):
        name = self.client.currentText()
        self.instructions.setText(PLUGINS[name][1])
        commands = INSTALL_COMMANDS.get(name)
        self.steps.setVisible(bool(commands))
        for i, (text, copy) in enumerate(self.commands):
            text.setText(commands[i] if commands else "")
            copy.setAccessibleName(f"Copy {name} installation command {i+1}")
        intro = ("Paste your question and a copied summary into chat."
                 if name == "Browser chat" else "In Share review, approve a summary. Then ask your assistant.")
        self.example.setText(intro + "\n“" + self.prompt + "”")
        self.notice.clear()

    def reveal_files(self):
        directory = _package_folder()
        name = PLUGINS[self.client.currentText()][0]
        if directory is not None and not directory.is_symlink() and (directory/name).exists():
            if _external(C.QUrl.fromLocalFile(str(directory))):
                self.notice.setText("Choose "+name+" in the plugin folder.")
                return
        self.notice.setText("Look for "+name+" in the Create Mill plugin download. See Plugins in the README.")
