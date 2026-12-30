"""Shared source-space raster and hit testing for bounded public assemblies."""
from .fixture_view import FixtureView, Point, _render
from .qt_compat import Qt, Signal


class AssemblyView(FixtureView):
    picked = Signal(int)

    def __init__(self):
        super().__init__()
        self._hit = self._click = None

    def render_pose(self, project, width, height, palette, *, paints=None, creases=None):
        layers = [(n, project(self.bodies[n-1].xyz), self.bodies[n-1].triangles,
                   creases.get(n, ()) if creases else ())
                  for n in self.visible]
        pixels = bytearray(width*height)
        xray = self._xray.isChecked()
        if xray:
            front = set(self.numbers or self.active)
            middle = [layer for layer in layers if layer[0] not in front]
            near = [layer for layer in layers if layer[0] in front]
            result = []
            if middle:
                back = bytearray(len(pixels))
                image = _render(middle, width, height, palette=palette, identities=back,paints=paints)
                result.append((image, .29, Point()))
            image = _render(near, width, height, palette=palette, identities=pixels,paints=paints)
            result.append((image, .56 if self.common else .80, Point()))
            if middle:
                # Each visible pixel picks its foremost layer. The red common
                # overlay is review evidence, never an extra assembly body.
                for i, body in enumerate(back):
                    if not pixels[i]:
                        pixels[i] = body
        else:
            image = _render(layers, width, height, palette=palette, identities=pixels,paints=paints)
            result = [(image, 1., Point())]
        self._hit = pixels, width, height
        if self.common and xray:
            shared = 3, project(self.common.xyz), self.common.triangles, ()
            result.append((_render([shared], width, height), 1., Point()))
        return result

    def mousePressEvent(self, event):
        self._click = (event.position() if event.button() == Qt.LeftButton
                       and not event.modifiers() else None)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._click is not None:
            if (event.position()-self._click).manhattanLength() <= 3:
                return
            self._click = None
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        click, self._click = self._click, None
        super().mouseReleaseEvent(event)
        if (self._cache is None or not self._hit or click is None
                or (event.position()-click).manhattanLength() > 3):
            return
        data, width, height = self._hit
        x = int((click.x() - self.area.left()) * width / self.area.width())
        y = int((click.y() - self.area.top()) * height / self.area.height())
        if self.area.contains(click) and 0 <= x < width and 0 <= y < height:
            body = data[x+y*width]
            if body:
                self.picked.emit(body)
