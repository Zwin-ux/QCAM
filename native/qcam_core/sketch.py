"""Session-only planar sketch in mm, projected from a verified STEP plate."""
from collections import Counter
from dataclasses import dataclass, replace
from itertools import combinations
import math

from . import bore_revision, plate_edit, plate_stock, study_report
from .setup_project import numeric


# Numeric contact band for the profile check, independent of the screen snap radius.
_EPS = 1e-6
_LIMIT = 640  # Four sides, up to 512 imported openings and room for edits.
_HISTORY = 100
Point = tuple[float, float]


@dataclass(frozen=True, slots=True)
class BoreLink:
    """Opening numbers are meaningful only in their respective immutable studies."""
    original_index: int
    source_key: str
    index: int
    diameter: float
    # Preserve the original target on every link, even if its sketch circle
    # is deleted or resized back to its original diameter.
    projected_target: int | None = None


@dataclass(frozen=True, slots=True)
class Entity:
    kind: str
    a: Point
    b: Point | None = None
    radius: float = 0.
    construction: bool = False
    link: BoreLink | None = None
    silhouette: bool = False
    detached: bool = False

    def anchors(self):
        x, y = self.a
        yield self.a
        if self.b is not None:
            yield self.b
            yield ((x+self.b[0])/2, (y+self.b[1])/2)
        else:
            r = self.radius
            yield from ((x-r, y), (x+r, y), (x, y-r), (x, y+r))

    def distance(self, point):
        if self.b is None:
            return abs(math.dist(self.a, point) - self.radius)
        return plate_stock._point_distance(point, self.a, self.b)


def _point(value):
    if type(value) not in (tuple, list) or len(value) != 2:
        raise ValueError("Choose a point on the sketch plane.")
    return numeric(value[0]), numeric(value[1])


def _radius(value):
    if numeric(value) <= _EPS:
        raise ValueError("Choose a positive circle radius.")
    return float(value)


def _box(a, b, construction=False):
    if abs(a[0]-b[0]) <= _EPS or abs(a[1]-b[1]) <= _EPS:
        raise ValueError("Choose opposite corners with a positive width and height.")
    corners = (a, (b[0], a[1]), b, (a[0], b[1]), a)
    return tuple(Entity("line", p, q, construction=construction)
                 for p, q in zip(corners, corners[1:]))


def _touch(first, second):
    """Any contour contact is ambiguous, except one shared endpoint of two lines."""
    if first.b is None and second.b is None:
        d = math.dist(first.a, second.a)
        return abs(first.radius-second.radius)-_EPS <= d <= first.radius+second.radius+_EPS
    if first.b is None or second.b is None:
        circle, line = (first, second) if first.b is None else (second, first)
        far = max(math.dist(circle.a, line.a), math.dist(circle.a, line.b))
        return line.distance(circle.a)-_EPS <= circle.radius <= far+_EPS
    a, b, c, d = first.a, first.b, second.a, second.b
    if a in (c, d) or b in (c, d):
        # At a common vertex reject a segment doubling back on the preceding one.
        return (second.distance(b if a in (c, d) else a) <= _EPS or
                first.distance(d if c in (a, b) else c) <= _EPS)
    return plate_stock._distance(a, b, c, d) <= _EPS


def _issue(entities):
    edges = [e for e in entities if not e.construction]
    if not edges:
        return "Empty profile. Draw a closed contour."
    seen = set()
    degree = Counter()
    for edge in edges:
        if edge.b is None:
            key = (edge.a, edge.radius)
        else:
            key = tuple(sorted((edge.a, edge.b)))
            degree.update(key)
        if key in seen:
            return "Duplicate geometry. Delete one of the coincident edges."
        seen.add(key)
    if any(n > 2 for n in degree.values()) or any(_touch(a, b) for a, b in combinations(edges, 2)):
        return "Crossing or touching contours. Separate the edges."
    if any(n == 1 for n in degree.values()):
        return "Open contour. Snap the remaining endpoints together."
    return ""


class Sketch:
    """Local coordinates start at the lower corner of the positive stock face."""

    def __init__(self, body, study, stock):
        checked = plate_stock.analyze_stock(body, study)
        if not checked.available or checked != stock:
            raise ValueError(checked.reason or "Plate study changed. Reopen the sketch.")
        axis = checked.axis
        u, v = (axis+1) % 3, (axis+2) % 3
        bounds = body.mesh["bounds"]
        self.plane = "XYZ"[u] + "XYZ"[v]
        self.origin = tuple(bounds[i+3] if i == axis else bounds[i] for i in range(3))
        self.width = numeric(bounds[u+3]-bounds[u])
        self.height = numeric(bounds[v+3]-bounds[v])
        self.source, self.study, self.stock = body, study, stock
        lines = tuple(replace(e, silhouette=True)
                      for e in _box((0., 0.), (self.width, self.height)))
        circles, slots = [], []
        for index, choice in enumerate(study.choices):
            hole = choice.hole
            x, y = hole.center[u]-bounds[u], hole.center[v]-bounds[v]
            r = hole.diameter/2
            if choice.slot:
                dx, dy = hole.direction[u]*hole.span/2, hole.direction[v]*hole.span/2
                slots.append(((x-dx, y-dy), (x+dx, y+dy), r))
            else:
                link = BoreLink(index, study.source_key, index, hole.diameter)
                circles.append(Entity("circle", (x, y), radius=r, link=link))
        self.slots = tuple(slots)
        self.omitted = len(slots)
        self.original = lines + tuple(circles)
        self._undo, self._redo = [], []
        self._show(self.original)

    def _show(self, entities):
        self.entities = entities
        self._issue = _issue(entities)
        # Preserve projected anchors even after the traced entity is deleted.
        anchors = {point for entity in self.original + entities for point in entity.anchors()}
        for a, b, _ in self.slots:
            anchors.update((a, b, ((a[0]+b[0])/2, (a[1]+b[1])/2)))
        self._anchors = sorted(anchors)

    @property
    def dirty(self):
        return self.entities != self.original

    @property
    def can_undo(self):
        return bool(self._undo)

    @property
    def can_redo(self):
        return bool(self._redo)

    def issue(self):
        """An empty string means every non-construction contour closes without contact."""
        return self._issue

    def variant_conflict(self, target):
        """The solid editor always rebuilds a single bore from the original STEP."""
        for edge in self.entities:
            link = edge.link
            if not link:
                continue
            if link.projected_target is not None and link.projected_target != target:
                return "Another bore is projected. Undo that projection or Reset before editing a different bore."
            if (link.original_index != target
                    and edge.radius != self.study.choices[link.original_index].hole.diameter / 2):
                return "Another bore has a local edit. Undo that edit or Reset before editing a different bore."
        return ""

    def enlargement(self):
        """A single diameter change can go to the solid verifier. Slots remain its responsibility."""
        if self.issue():
            return None
        # Detached snapshots have no influence on the solid. A hand-drawn
        # replacement in the same location cannot acquire the original link.
        profile = [e for e in self.entities if not e.detached]
        if len(profile) != len(self.original):
            return None
        changes = []
        for old, new in zip(self.original, profile):
            if old.link:
                if not new.link or old.link.original_index != new.link.original_index:
                    return None
                new = replace(new, link=old.link)
            if new != old:
                changes.append((old, new))
        if len(changes) != 1 or not changes[0][0].link:
            return None
        old, new = changes[0]
        d = round(2 * new.radius, 6)
        if (replace(old, radius=new.radius) != new or abs(2 * new.radius - d) > 1e-9
                or not 2 * old.radius + 1e-5 < d <= 100000
                or self.variant_conflict(old.link.original_index)):
            return None
        return old.link.original_index, d

    def copy_reference(self, index):
        """Trace a construction circle independent of future projected revisions."""
        edge = self._selected(index)
        if not edge.link:
            raise ValueError("Select a linked bore to make a detached copy.")
        self._commit(self.entities + (replace(edge, link=None, construction=True, detached=True),))

    def project_variant(self, original_index, child, updated, record):
        """Rebind to the checked solid in one undo step. Never trust a saved ordinal."""
        text = bore_revision.dumps(record)
        target, diameter = bore_revision.target(text, self.study)
        if (type(original_index) is not int or target != original_index
                or record["active"] != "child" or updated.library != self.study.library
                or plate_stock.analyze_stock(self.source, self.study) != self.stock):
            raise ValueError("Check the original plate, selected bore and active variant.")
        conflict = self.variant_conflict(target)
        if conflict:
            raise ValueError(conflict)
        if len(updated.choices) != len(self.study.choices):
            raise ValueError("A projected opening was lost. The sketch was kept.")
        # Match by 3D center, even when STEP transfer reverses the chosen rim
        # or renumbers the wall. An ambiguous edge must never be guessed.
        links = {}
        for edge in self.entities:
            if not edge.link:
                continue
            i = edge.link.original_index
            old = self.study.choices[i].hole
            try:
                j = plate_edit.locate(updated, old)
            except ValueError:
                raise ValueError("A bore is missing or ambiguous. The sketch was kept.") from None
            new = updated.choices[j].hole
            expected = diameter if i == target else old.diameter
            if (not math.isclose(new.diameter, expected, abs_tol=1e-5, rel_tol=0.)
                    or not math.isclose(new.depth, old.depth, abs_tol=1e-5, rel_tol=0.)
                    or min(math.dist(new.axis, [s*x for x in old.axis]) for s in (1, -1)) > 1e-5):
                raise ValueError("The bore plane or size changed unexpectedly.")
            links[i] = BoreLink(i, updated.source_key, j, new.diameter, target)
        if target not in links or len({link.index for link in links.values()}) != len(links):
            raise ValueError("The selected link is missing or ambiguous.")
        stock = plate_stock.analyze_stock(child, updated)
        if (not stock.available or stock.axis != self.stock.axis
                or math.dist(self.source.mesh["bounds"], child.mesh["bounds"]) > 1e-5):
            raise ValueError("The variant does not match the sketch plane.")
        receipt = study_report.variant(self.source, self.study, target, child, updated, links[target].index)
        bore_revision.reopen(text, receipt, self.study, updated)
        # Keep original in-plane coordinates and unaffected radii exact. Only
        # the targeted diameter can change, even across STEP round-off.
        result = tuple(replace(e, link=links[e.link.original_index],
                               radius=diameter/2 if e.link.original_index == target else e.radius)
                       if e.link else e for e in self.entities)
        issue = _issue(result)
        if issue:
            raise ValueError(issue)
        self._commit(result)

    def snap(self, point, tolerance):
        point, tolerance = _point(point), numeric(tolerance)
        nearest = min(self._anchors, key=lambda p: math.dist(p, point))
        return nearest if math.dist(point, nearest) <= tolerance else point

    def is_anchor(self, point):
        return point in self._anchors

    def hit(self, point, tolerance, after=None):
        point, tolerance = _point(point), numeric(tolerance)
        # Prefer the most recently drawn entity at a tie, including duplicate edges.
        distances = ((edge.distance(point), -i) for i, edge in enumerate(self.entities))
        distance, index = min(distances, default=(math.inf, 0))
        if distance > tolerance:
            return None
        # A new detached copy starts exactly on the linked bore. Repeated
        # clicks cycle only coincident circles, never a nearby different rim.
        edge = self.entities[-index]
        if after is not None and edge.kind == "circle":
            matches = [i for i, e in enumerate(self.entities) if e.kind == "circle"
                       and e.a == edge.a and abs(e.radius - edge.radius) < _EPS]
            if after in matches:
                return matches[matches.index(after) - 1]
        return -index

    def _commit(self, entities):
        if len(entities) > _LIMIT:
            raise ValueError(f"A sketch can contain up to {_LIMIT} entities.")
        if any(type(edge.construction) is not bool for edge in entities):
            raise ValueError("Choose a profile or construction entity.")
        if entities != self.entities:
            self._undo.append(self.entities)
            del self._undo[:-_HISTORY]
            self._redo.clear()
            self._show(entities)

    def line(self, a, b, construction=False):
        a, b = _point(a), _point(b)
        if math.dist(a, b) <= _EPS:
            raise ValueError("Choose two different endpoints.")
        self._commit(self.entities + (Entity("line", a, b, construction=construction),))

    def rectangle(self, a, b, construction=False):
        self._commit(self.entities + _box(_point(a), _point(b), construction))

    def circle(self, center, radius, construction=False):
        edge = Entity("circle", _point(center), radius=_radius(radius), construction=construction)
        self._commit(self.entities + (edge,))

    def _selected(self, index):
        if type(index) is not int or not 0 <= index < len(self.entities):
            raise ValueError("Select an existing sketch entity.")
        return self.entities[index]

    def set_radius(self, index, radius):
        edge = self._selected(index)
        if edge.kind != "circle":
            raise ValueError("Select a circle to edit its diameter.")
        updated = replace(edge, radius=_radius(radius))
        self._commit(self.entities[:index] + (updated,) + self.entities[index+1:])

    def delete(self, index):
        self._selected(index)
        self._commit(self.entities[:index] + self.entities[index+1:])

    def reset(self):
        self._commit(self.original)

    def undo(self):
        if self.can_undo:
            self._redo.append(self.entities)
            self._show(self._undo.pop())

    def redo(self):
        if self.can_redo:
            self._undo.append(self.entities)
            self._show(self._redo.pop())
