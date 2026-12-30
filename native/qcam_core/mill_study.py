"""One revision-bound, offline path study. No side effects and no machine connection."""
from dataclasses import asdict, dataclass, field, replace
from hashlib import sha256
import json
from math import ceil
from . import mill_blocks as blocks
from .mill_plot import Plot, sketch
from .mill_reference import CAMOTICS, Trace, paired, parse_record
from . import mill_material, mill_bounds, mill_relief_bounds

ENGINE = "mill-study-1"
MODES = {
    "explicit": ("From program", blocks.CURVES, blocks.State(),
                 "The program must state units and distance mode. No opening position or plane is assumed."),
    "xy": ("Absolute · XY", blocks.CURVES, blocks.State(distance="G90", plane="G17"),
           "Assume absolute XYZ and the XY plane. The opening position remains unknown."),
    "xy_end": ("Absolute · XY · M30", blocks.CURVES_XY_END, blocks.XY_END_START,
               "Assume absolute XYZ and XY plane. Start unknown. Standalone M30 marks the end only."),
    "tplang": ("CAMotics · tplang", blocks.GENERATOR, blocks.GENERATOR_START,
               "Standalone generator coordinates start at zero. Omitted axes retain their last value."),
    "project": ("CAMotics · XYZ", blocks.EXAMPLE, blocks.EXAMPLE_START,
                "Absolute XY-plane study. Initial position unknown until all three axes are supplied."),
    "nominal_xyz": ("Nominal XYZ endpoints", blocks.NOMINAL_XYZ, blocks.NOMINAL_XYZ_START,
                    "Programmed endpoints. G64 blending unmodeled."),
}
LIMITS = blocks.Limits()


class PairedStockRefused(ValueError):
    """The tapered project did not produce material bound to the Original review."""


def suggested(digest):
    if digest in CAMOTICS:
        return "tplang"
    if digest == mill_material.VCARVE:
        return "nominal_xyz"
    if digest in mill_material.SOURCES:
        return "project"
    pair = paired(digest)
    return "xy" if pair and pair.path.startswith("good/") else "explicit"


def content_key(source, working, mode, record=None, material=None, pitch=250):
    if type(mode) is not str or mode not in MODES:
        raise ValueError("Choose a supported review profile.")
    _, profile, initial, _ = MODES[mode]
    body = dict(engine=ENGINE, source=source, working=working, mode=mode, profile=profile,
                initial=asdict(initial), limits=asdict(LIMITS), record=record)
    if material is not None:
        body.update(material=sha256(material).hexdigest(), pitch_um=pitch)
    encoded = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")
    return sha256(encoded).hexdigest()


@dataclass(frozen=True, slots=True)
class Match:
    agreed: int
    total: int
    evaluated: int
    discrepancy: str
    # Physical reference rows by run event. Zero means no justified association.
    rows: tuple[int, ...]

    @property
    def complete(self):
        return self.total == self.evaluated == self.agreed and not self.discrepancy


def _close(first, second, precision):
    return all(abs(x - y) <= precision for x, y in zip(first, second, strict=True))


def difference(review, event, expected):
    """Compare one movement in its stated units, at the record's printed precision."""
    if review.rows[event.line - 1].state.units != expected.units:
        return "Units differ"
    if event.kind != expected.kind:
        return "Motion type differs"
    if not _close(event.end_mm, expected.end_mm, expected.precision_mm):
        return "Endpoint differs"
    if event.arc:
        if event.arc.plane != expected.arc.plane or event.arc.turns != expected.arc.turns:
            return "Plane or rotation differs"
        if not _close(event.arc.center_uv, expected.arc.center_uv, expected.precision_mm):
            return "Center differs"
    return ""


def align(review, trace):
    """Compare identical source bytes in order. Never infer a link after a disagreement."""
    if review.sha256 != trace.pair.source:
        raise ValueError("Different source. Reference comparison unavailable.")
    rows = [0] * len(review.events)
    total = len(trace.motions)
    count = agreed = 0
    discrepancy = ""
    for index, event in enumerate(review.events):
        if event.end_mm is None:
            continue
        count += 1
        if discrepancy:
            continue
        if count > total:
            discrepancy = "Additional motion"
            continue
        expected = trace.motions[count - 1]
        discrepancy = difference(review, event, expected)
        if not discrepancy:
            rows[index] = expected.record
            agreed += 1
    if not discrepancy and count < total:
        discrepancy = "Assessment stopped" if review.blocker else "Additional reference records"
    if not discrepancy and review.blocker:
        discrepancy = "Assessment stopped"
    return Match(agreed, total, count, discrepancy, tuple(rows))


@dataclass(frozen=True, slots=True)
class Path:
    review: blocks.Review
    plot: Plot | None
    issue: str

    def index_at(self, line):
        """No event is fabricated for a comment or an unassessed source line."""
        if type(line) is int and 1 <= line <= self.review.last_line:
            row = self.review.rows[line - 1]
            return row.first_event if row.event_count else None
        return None


@dataclass(frozen=True, slots=True)
class Study:
    key: str
    mode: str
    original: Path
    working: Path
    reference: Trace | None
    reference_plot: Plot | None
    alignment: Match | None
    comparison: object | None
    removal: mill_material.Removal | None = None
    material: bytes | None = field(default=None, repr=False)
    pitch: int = 250
    coverage: mill_bounds.Study | None = field(default=None, repr=False)

    def current(self, original_digest, working_digest, revision, mode):
        if (type(revision) is not int or revision != self.working.review.revision
                or self.mode != mode or self.original.review.sha256 != original_digest
                or self.working.review.sha256 != working_digest):
            return False
        record = self.reference.pair.record if self.reference else None
        return self.key == content_key(original_digest, working_digest, mode, record, self.material, self.pitch)


def _matching_sample(record, removal, stock, pitch):
    width, length, _ = stock.spans
    columns, rows = ceil(width / pitch), ceil(length / pitch)
    return (type(removal) is mill_material.Removal and removal.stock == stock
            and (removal.columns, removal.rows) == (columns, rows)
            and (removal.pitch_x, removal.pitch_y) == (width / columns, length / rows)
            and len(removal.offsets) == len(record.events) + 1
            and len(removal.volumes) == len(removal.offsets)
            and len(removal.feed_extents) == len(record.events))


def _require_nominal_sample(record, removal, stock, pitch):
    if not _matching_sample(record, removal, stock, pitch):
        raise ValueError("The tapered stock and Original review describe different grids or events.")


def relief_bounds_available(study) -> bool:
    """Admit only an accepted and unchanged paired relief grid."""
    if (type(study) is not Study or study.mode != "project" or study.reference is not None
            or study.reference_plot is not None or study.alignment is not None or study.comparison is not None
            or study.original is not study.working or type(study.working) is not Path
            or type(study.pitch) is not int or study.pitch not in (500, 250, 125)
            or type(study.removal) is not mill_material.Removal or study.coverage is not None):
        return False
    review, removal = study.working.review, study.removal
    spacing = study.pitch / 1000
    stock = mill_relief_bounds._accepted_stock(review, study.material, spacing)
    return (stock is not None
            and mill_relief_bounds._sample_matches(removal, stock, spacing, len(review.events))
            and study.current(review.sha256, review.sha256, review.revision, "project"))


def build_relief_bounds(study, source, *, cancelled=None) -> mill_relief_bounds.Study:
    """Build one optional result from the accepted snapshots and center grid."""
    mill_relief_bounds._poll(cancelled)
    if not relief_bounds_available(study):
        raise ValueError("Depth range requires the accepted unchanged paired relief study.")
    review = study.working.review
    material, pitch, removal = study.material, study.pitch / 1000, study.removal
    if not mill_relief_bounds._sample_offsets_match(review, removal):
        raise ValueError("Depth range requires the accepted stock event offsets.")
    result = mill_relief_bounds.solve(source, material, review=review, pitch=pitch, cancelled=cancelled)
    mill_relief_bounds._poll(cancelled)
    if (not relief_bounds_available(study) or study.working.review is not review
            or study.material is not material or study.pitch / 1000 != pitch or study.removal is not removal
            or not mill_relief_bounds.matches(result, review, material, pitch, removal)):
        raise ValueError("Depth range and accepted stock describe different grids or events.")
    return result


def _sample(original, source, material, pitch, cancelled):
    record = original.review
    if record.sha256 == mill_material.VCARVE:
        spacing = pitch / 1000
        try:
            if record.blocker or not record.state.ended:
                raise ValueError("A complete Original path is required for tapered stock.")
            stock = mill_material.interpret(record.sha256, material)
            assessed, removal = mill_material.assess(source, material, revision=record.revision,
                                                     pitch=spacing, cancelled=cancelled)
            if type(assessed) is not blocks.Review or assessed != record:
                raise ValueError("The tapered stock assessment differs from the Original review.")
            _require_nominal_sample(record, removal, stock, spacing)
        except ValueError as exc:
            mill_material._check(cancelled)
            raise PairedStockRefused(str(exc)) from exc
        return removal, None
    removal = mill_material.solve(source, material, pitch=pitch/1000, cancelled=cancelled)
    if len(record.events) + 1 != len(removal.offsets):
        raise ValueError("Record and material positions disagree.")
    coverage = None
    if mill_bounds.supported(record.sha256,pitch/1000):
        coverage = mill_bounds.solve(source,material,revision=record.revision,pitch=pitch/1000,
                                     cancelled=cancelled)
        if ((coverage.stock,coverage.rows,coverage.columns,coverage.event_count,coverage.profile)
                != (removal.stock,removal.rows,removal.columns,len(record.events),record.profile)):
            raise ValueError("Stock and coverage describe different geometry or events.")
        coverage.require_current(source,material,revision=record.revision,pitch=pitch/1000)
    return removal,coverage


def refine(study, source, *, cancelled=None):
    """Halve the grid spacing. Retain the exact event objects and their review policy."""
    if (not isinstance(study,Study) or not study.removal or study.pitch not in (250,500,1000)
            or type(source) is not bytes or study.reference or not study.material):
        raise ValueError("This study has no finer material grid.")
    sha = sha256(source).hexdigest()
    working = study.working.review
    if (study.mode!=suggested(sha) or not study.current(sha,working.sha256,working.revision,study.mode)):
        raise ValueError("The program or revision changed.")
    if (study.removal.stock != mill_material.interpret(sha,study.material) or
            bool(study.coverage) != mill_bounds.supported(sha,study.pitch/1000)):
        raise ValueError("The stock evidence changed.")
    if sha == mill_material.VCARVE:
        original = study.original.review
        if original.revision != working.revision:
            raise ValueError("The Original review changed revision.")
        _require_nominal_sample(original, study.removal, study.removal.stock, study.pitch/1000)
    if study.coverage:
        study.coverage.require_current(source,study.material,revision=working.revision,pitch=study.pitch/1000)
    pitch = study.pitch//2
    removal,coverage = _sample(study.original,source,study.material,pitch,cancelled)
    if bool(coverage)!=bool(study.coverage):
        raise ValueError("The finer grid could not be evaluated.")
    key = content_key(sha,working.sha256,study.mode,material=study.material,pitch=pitch)
    return replace(study,key=key,pitch=pitch,removal=removal,coverage=coverage)


def build(source, working, revision, mode, *, record=None, material=None, pitch=250, cancelled=None):
    """Evaluate both copies under the same assumptions. Results are tied to this revision."""
    if type(mode) is not str or mode not in MODES:
        raise ValueError("Unknown review mode.")
    _, profile, initial, _ = MODES[mode]

    def check():
        if cancelled is not None and cancelled():
            raise ValueError("Study cancelled.")

    def interpret(raw):
        check()
        review = blocks.evaluate(raw, revision=revision, profile=profile, initial=initial,
                                 limits=LIMITS, cancelled=cancelled)
        if review.blocker and review.blocker.code == "cancelled":
            raise ValueError("Study cancelled.")
        check()
        blocks.require_current(review, raw, revision=revision, profile=profile,
                               initial=initial, limits=LIMITS)
        try:
            return Path(review, sketch(review.events, cancelled=cancelled), "")
        except ValueError as exc:
            check()
            return Path(review, None, str(exc))

    if type(source) is not bytes or type(working) is not bytes:
        raise ValueError("The original and working document must be local snapshots.")
    original = interpret(source)
    current = original if source == working else interpret(working)
    comparison = None
    if original is not current:
        from .mill_compare import compare
        check()
        comparison = compare(original.review, current.review, frame="shared program XYZ (mm)",
                             camera="paired review", cancelled=cancelled)
    trace = plot = match = None
    if record is not None:
        check()
        trace = parse_record(original.review.sha256, record)
        plot = sketch(trace.motions, cancelled=cancelled)
        match = align(original.review, trace)
    check()
    if type(pitch) is not int or pitch not in (125, 250, 500, 1000):
        raise ValueError("Use a supported material sampling interval.")
    removal = coverage = None
    if material is not None:
        if record is not None or mode != suggested(original.review.sha256):
            raise ValueError("Cannot bind this stock to the selected profile.")
        removal,coverage = _sample(original,source,material,pitch,cancelled)
    elif pitch != 250:
        raise ValueError("No material is bound to this sampling interval.")
    check()
    key = content_key(original.review.sha256, current.review.sha256, mode,
                      trace.pair.record if trace else None, material, pitch)
    return Study(key, mode, original, current, trace, plot, match, comparison, removal, material, pitch, coverage)
