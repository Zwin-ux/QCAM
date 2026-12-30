"""Display-only cues for admitted, revision-bound source rows."""
from collections import Counter
from qcam_core import mill_lex
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W


def _span(start,end,color,*,underline=False,italic=False):
    span = G.QTextLayout.FormatRange()
    span.start,span.length = start,end-start
    fmt = G.QTextCharFormat()
    fmt.setForeground(G.QColor(color))
    if italic:
        fmt.setFontItalic(True)
    if underline:
        fmt.setUnderlineColor(G.QColor("#b46219"))
        fmt.setUnderlineStyle(G.QTextCharFormat.DotLine)
    span.format = fmt
    return span


def formats(annotation, *, muted=False):
    items = []
    for span in annotation.spans:
        if not span.columns or span.kind=="space":
            continue
        first,last = span.columns
        if span.kind=="comment":
            items.append(_span(first,last,"#547268",italic=True))
        elif span.kind=="unresolved":
            items.append(_span(first,last,"#8e4b12",underline=True))
        else:
            items.append(_span(first,first+1,"#516984" if muted else "#1b54be"))
            if last>first+1:
                items.append(_span(first+1,last,"#62748b" if muted else "#172e4a"))
    return items


def counts(annotation):
    if annotation.limited:
        return "Line too long to classify"
    total = Counter(span.kind for span in annotation.spans)
    bits = []
    for kind in ("word","comment","unresolved"):
        n = total[kind]
        if n:
            suffix = "s" if n!=1 and kind!="unresolved" else ""
            bits.append(f"{n} {kind}{suffix}")
    return "   ·   ".join(bits) or "Blank line"


class Preview:
    """Bounded working set. Leave search, diff and selection decorations intact."""
    def __init__(self, snapshot, revision, limit):
        self.snapshot = snapshot
        self.revision = revision
        self.limit = limit
        self.formatted = {}

    def annotation(self,line):
        return mill_lex.annotate(self.snapshot,line,revision=self.revision,preview_bytes=self.limit)

    def visible(self, view):
        block = view.firstVisibleBlock()
        offset = view.contentOffset()
        bottom = view.viewport().height()
        keep = {}
        while block.isValid():
            rect = view.blockBoundingGeometry(block).translated(offset)
            if rect.top() > bottom:
                break
            n = block.blockNumber()+1
            if not 1<=n<=len(self.snapshot.lines):
                break
            layout = block.layout()
            if n not in self.formatted:
                layout.setFormats(formats(self.annotation(n)))
            keep[n] = block
            block = block.next()
        for number, prior in self.formatted.items():
            if number not in keep and prior.isValid():
                prior.layout().clearFormats()
        self.formatted = keep


class SourceRows(W.QStyledItemDelegate):
    """Monospaced, UTF-16 aligned preview for the playback list."""
    def paint(self,p,opt,index):
        records = index.model()
        if not records.snapshot:
            super().paint(p,opt,index)
            return
        rect=opt.rect
        number=index.row()+1
        active=opt.state & W.QStyle.State_Selected
        stopped=records.blocker and number==records.blocker.line
        marked=number in records.breakpoints
        p.save()
        try:
            p.setClipRect(rect)
            if active:
                p.fillRect(rect,G.QColor("#dceaff" if not stopped else "#ffe0cf"))
            elif stopped:
                p.fillRect(rect,G.QColor("#fff0e6"))
            elif opt.state & W.QStyle.State_MouseOver:
                p.fillRect(rect,G.QColor("#eff4fa"))
            p.setFont(records.fixed)
            fm=p.fontMetrics()
            gap=fm.horizontalAdvance("0")*max(3,len(str(records.rowCount())))+21
            p.setPen(G.QColor("#b33719" if stopped else "#365c97" if active else "#68778b"))
            p.drawText(C.QRectF(rect.x()+1,rect.y(),gap-11,rect.height()),
                       Qt.AlignVCenter|Qt.AlignRight,str(number))
            if marked:
                p.setPen(Qt.NoPen)
                p.setBrush(G.QColor("#ab3a27"))
                p.drawEllipse(C.QPointF(rect.x()+7,rect.center().y()+.5),3.6,3.6)
            if stopped:
                p.setPen(G.QColor("#b33719"))
                p.drawText(rect.adjusted(gap-8,0,0,0),Qt.AlignVCenter|Qt.AlignLeft,"!")
            desc = mill_lex.annotate(records.snapshot,number,revision=records.revision,preview_bytes=240)
            text = records.payload(desc)
            layout = G.QTextLayout(text,records.fixed)
            opts=G.QTextOption()
            opts.setWrapMode(G.QTextOption.NoWrap)
            opts.setTabStopDistance(fm.horizontalAdvance(" ")*3)
            layout.setTextOption(opts)
            layout.setFormats(formats(desc,muted=number>records.last))
            layout.beginLayout()
            row=layout.createLine()
            if row.isValid():
                row.setLineWidth(max(1,rect.width()-gap-5))
            layout.endLayout()
            if row.isValid():
                p.setPen(G.QColor("#506787"))
                bottom = rect.y()+.5*(rect.height()-row.height())
                clipped = desc.clipped or row.naturalTextWidth()>rect.width()-gap-6
                if clipped:
                    p.drawText(rect.adjusted(0,0,-5,0), Qt.AlignRight|Qt.AlignVCenter, "…")
                p.setClipRect(rect.adjusted(gap,0,-18 if clipped else -3,0))
                layout.draw(p,C.QPointF(rect.x()+gap,bottom))
        finally:
            p.restore()
