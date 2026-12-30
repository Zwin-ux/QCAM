"""Nominal disk coverage for verified two-stage through counterbores."""
from dataclasses import dataclass
import math

from . import regions, stepped_profiles
from .cutter_library import Cutter, CutterLibrary
from .openings import _number
from .setup_project import Body

# Numerical representation only, not a manufacturing tolerance.
EPS = 1e-7
_MAX_STAGE_ROW_PAIRS = 1_000_000


@dataclass(frozen=True, slots=True)
class StageAssessment:
    face: int
    start_mm: float
    end_mm: float
    diameter_mm: float
    nominal_mm3: float
    tool: Cutter | None
    candidates: int
    ties: tuple[Cutter, ...]
    reason: str

    @property
    def required_reach_mm(self) -> float:
        return self.end_mm

    @property
    def covered_mm3(self) -> float:
        return self.nominal_mm3 if self.tool is not None else 0.


@dataclass(frozen=True, slots=True)
class CounterboreAssessment:
    profile: stepped_profiles.Profile
    library_sha256: str
    stages: tuple[StageAssessment, StageAssessment]

    @property
    def status(self) -> str:
        assigned = sum(stage.tool is not None for stage in self.stages)
        return ("unresolved", "partial", "full")[assigned]

    @property
    def nominal_mm3(self) -> float:
        return sum(stage.nominal_mm3 for stage in self.stages)

    @property
    def covered_mm3(self) -> float:
        return sum(stage.covered_mm3 for stage in self.stages)

    @property
    def remaining_mm3(self) -> float:
        return sum((stage.nominal_mm3 for stage in self.stages if stage.tool is None), 0.)


def _check(cancelled):
    if cancelled is not None and cancelled():
        raise InterruptedError


def _intervals(profile):
    wide, pilot = profile.stages
    if (profile.kind != "counterbore" or profile.shoulder_face is None
            or wide.kind != "cylinder" or pilot.kind != "cylinder"
            or not wide.start_diameter_mm > pilot.start_diameter_mm > 0
            or wide.start_diameter_mm != wide.end_diameter_mm
            or pilot.start_diameter_mm != pilot.end_diameter_mm):
        return None

    shoulder = wide.depth_mm
    exit_depth = shoulder + pilot.depth_mm
    if not 0 < shoulder < exit_depth:
        return None
    wide_volume = math.pi * (wide.start_diameter_mm / 2)**2 * shoulder
    pilot_volume = math.pi * (pilot.start_diameter_mm / 2)**2 * (exit_depth - shoulder)
    # Use the same relative volume tolerance as the staged receipt validator.
    if not math.isclose(wide_volume + pilot_volume, profile.volume_mm3, rel_tol=1e-9):
        return None
    return (0., shoulder, wide_volume), (shoulder, exit_depth, pilot_volume)


def _rank_stage(stage, start, end, nominal, rows, cancelled):
    # The concentric union reaches the stage radius and covers the center.
    # A pilot disk's sweep stays within its radius, inside the verified mouth.
    _check(cancelled)
    diameter = stage.start_diameter_mm
    eligible = []
    best = 0.
    for tool in rows:
        _check(cancelled)
        if (tool.kind == "flat end mill" and not tool.reason
                and _number(tool.diameter) and 0 < tool.diameter and diameter / 2 <= tool.diameter <= diameter
                and _number(tool.flute) and tool.flute >= end):
            eligible.append(tool)
            best = max(best, tool.diameter)

    tied = []
    for tool in eligible:
        _check(cancelled)
        if best - tool.diameter <= EPS:
            tied.append(tool)
    ties = tuple(sorted(tied, key=lambda tool: tool.guid))
    winner = ties[0] if ties else None
    reason = "" if winner else "No flat cutter fits this diameter and reaches from the wide mouth."
    return StageAssessment(stage.face, start, end, diameter, nominal, winner, len(eligible), ties, reason)


def assess(body: Body, library: CutterLibrary, *, cancelled=None) -> tuple[CounterboreAssessment, ...]:
    """Rank each stage of the verified directed opening in the supplied library."""
    _check(cancelled)
    if not isinstance(body, Body) or body.regions is None:
        return ()

    # Skip full mesh verification on models with no counterbore observation.
    # Every admitted result still comes from the full stepped-profile verifier.
    try:
        receipt = regions.inspect(body)
    except (AttributeError, TypeError, ValueError):
        receipt = None
    staged = receipt["staged"] if receipt is not None else None
    has_counterbore = staged is not None and any(row["kind"] == "counterbore" for row in staged["openings"])
    _check(cancelled)
    if not has_counterbore:
        return ()

    try:
        profiles = stepped_profiles.verified(body)
    except ValueError:
        profiles = None
    _check(cancelled)

    admitted = []
    for profile in profiles or ():
        _check(cancelled)
        intervals = _intervals(profile)
        if intervals is not None:
            admitted.append((profile, intervals))
    _check(cancelled)
    if 2 * len(admitted) * len(library.rows) > _MAX_STAGE_ROW_PAIRS:
        return ()

    results = []
    for profile, intervals in admitted:
        _check(cancelled)
        wide, pilot = (
            _rank_stage(stage, *interval, library.rows, cancelled)
            for stage, interval in zip(profile.stages, intervals, strict=True)
        )
        results.append(CounterboreAssessment(profile, library.sha256, (wide, pilot)))
    _check(cancelled)
    return tuple(results)
