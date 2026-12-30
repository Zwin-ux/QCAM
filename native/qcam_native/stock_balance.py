"""Compact comparison of modeled final plate stock and the original solid."""
from .qt_compat import Qt, QtCore as C, QtGui as G, QtWidgets as W
from .setup_widgets import box, label, rule


def cubic(value):
    if value==0:
        return "0.0"
    if abs(value)<.05 or abs(value)>=10_000_000:
        return f"{value:.4g}"
    return f"{value:,.1f}"


class _VolumeBar(W.QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(12)
        self.stock=None

    def paintEvent(self,event):
        s=self.stock
        if not s:
            return
        p=G.QPainter(self)
        try:
            # The three disjoint volumes sum to the blank volume. Never
            # inflate a thin slice for visibility. Values are also numeric.
            x=0.
            for size,ink in ((s.target,"#62748d"),(s.unresolved,"#c97614"),(s.covered,"#008279")):
                width=self.width()*size/s.initial
                p.fillRect(C.QRectF(x,2,width,8),G.QColor(ink))
                x+=width
        finally:
            p.end()


class StockBalance(W.QWidget):
    def __init__(self):
        super().__init__()
        self.setAccessibleName("Nominal final plate stock in cubic millimeters")
        col=box(self,spacing=5)
        heading=box(horizontal=True)
        heading.addWidget(label("Final stock","heading"),1)
        heading.addWidget(label("mm³","muted"))
        col.addLayout(heading)
        self.bar=_VolumeBar()
        col.addWidget(self.bar)
        self.rows={}
        for name,ink in (("Blank",None),("STEP solid","#455870"),("Removed","#00736a"),
                         ("Excess","#9d5000"),("Remaining",None)):
            if name=="Remaining":
                col.addWidget(rule())
            row=box(horizontal=True,spacing=5)
            field=label("")
            field.setTextInteractionFlags(Qt.TextSelectableByMouse)
            field.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Preferred)
            field.setAlignment(Qt.AlignRight|Qt.AlignVCenter)
            field.setStyleSheet("font-weight:600;color:"+(ink or "#152133"))
            title=label(name)
            if ink:
                title.setStyleSheet("color:"+ink)
            row.addWidget(title)
            row.addWidget(field,1)
            self.rows[name]=field
            col.addLayout(row)
        self.note=label("","muted",True)
        col.addWidget(self.note)

    def bind(self,stock):
        if not stock.available:
            raise ValueError("No complete plate balance is available.")
        self.bar.stock=stock
        self.bar.update()
        values=(stock.initial,stock.target,stock.covered,stock.unresolved,
                stock.initial-stock.covered)
        detail=[]
        for (name,field),amount in zip(self.rows.items(),values,strict=True):
            field.setText(cubic(amount))
            full=f"{name}   {amount:,.9g} mm³"
            field.setAccessibleName(full)
            field.setToolTip(full)
            detail.append(full)
        self.note.setText("Amber areas retain excess material." if stock.unresolved>0 else
                          "All openings covered in the nominal model.")
        self.setAccessibleDescription(". ".join(detail))
        self.bar.setToolTip(self.accessibleDescription())
