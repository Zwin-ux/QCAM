"""Compare the nominal outcomes of two automatic studies of one STEP solid."""
from dataclasses import dataclass

from .simulation import PocketResidual, Study
from .study_report import report


MAX_ALTERNATIVES = 8


@dataclass(frozen=True, slots=True)
class PocketBreakdown:
    """Remaining material for the two nominal local end envelopes."""
    a: PocketResidual | None
    b: PocketResidual | None
    a_remaining_mm3: float
    b_remaining_mm3: float
    depth_delta_mm3: float | None
    corners_delta_mm3: float | None


def _require_matching_studies(study, against):
    if (study.source_key != against.source_key or study.geometry != against.geometry
            or study.other_faces != against.other_faces or len(study.choices) != len(against.choices)):
        raise ValueError("Compare two studies of the same STEP solid.")


def pocket_breakdown(active: Study, candidate: Study, index: int) -> PocketBreakdown | None:
    """Read depth and corner remainder at the original zero-based occurrence."""
    _require_matching_studies(active, candidate)
    if type(index) is not int or not 0 <= index < len(active.choices):
        raise ValueError("Choose a recognized feature by its original index.")
    first, second = active.choices[index], candidate.choices[index]
    if first.hole != second.hole:
        raise ValueError("The recognized features differ. Run both studies again.")
    if not first.pocket:
        return None

    a_remaining, b_remaining = first.residual, second.residual
    if a_remaining is None or b_remaining is None:
        raise ValueError("The pocket remainder is unavailable. Run both studies again.")
    a, b = first.pocket_residual, second.pocket_residual
    depth_delta = corners_delta = None
    if a is not None and b is not None:
        depth_delta = b.depth_mm3 - a.depth_mm3
        corners_delta = b.corners_mm3 - a.corners_mm3
    return PocketBreakdown(a, b, a_remaining, b_remaining, depth_delta, corners_delta)


def _side(feature, choice):
    disk = choice.disk
    side = dict(status=feature["status"], remaining_mm3=feature["remaining_mm3"],
                reason=feature["reason"], tool_guid=feature["tool_guid"], row=feature["row"],
                diameter_mm=disk.diameter if disk else None, flute_mm=disk.flute if disk else None,
                ties=feature["ties"], holder_available=feature["holder_available"],
                holder_issue=feature["holder_issue"])
    if "slot_sweep" in feature:
        side["slot_sweep"] = feature["slot_sweep"]
    return side


def compare(study, against):
    """Use feature identity and geometry, never size or screen order alone."""
    _require_matching_studies(study, against)
    a, b = report(study), report(against)
    sources = dict(a["sources_sha256"], against=against.library.sha256)
    counts = dict(total=len(study.choices), changed=0, gained_full=0, lost_full=0)
    for key in ("library", "against"):
        counts[key] = dict(full=0, partial=0, unresolved=0, unsupported=0)
    rows = []
    for first, second, feature, other in zip(study.choices, against.choices,
                                              a["features"], b["features"], strict=True):
        if first.hole != second.hole:
            raise ValueError("The recognized features differ. Run both studies again.")
        before, after = _side(feature, first), _side(other, second)
        changes = [key for key in before | after if before.get(key) != after.get(key)]
        # A valid holder may have changed shape under the same cutter ID.
        if (before["holder_available"] and after["holder_available"]
                and first.disk.segments != second.disk.segments):
            changes.append("holder_profile")
        counts["library"][before["status"]] += 1
        counts["against"][after["status"]] += 1
        counts["changed"] += bool(changes)
        counts["gained_full"] += before["status"] != "full" and after["status"] == "full"
        counts["lost_full"] += before["status"] == "full" and after["status"] != "full"
        delta = None if first.residual is None or second.residual is None else second.residual - first.residual
        rows.append(dict(feature=feature["feature"], feature_key=feature["feature_key"],
                         kind=feature["kind"], nominal_mm3=feature["nominal_mm3"],
                         library=before, against=after, changes=changes, remaining_delta_mm3=delta))
    return dict(sources_sha256=sources, length_unit="mm", volume_unit="mm3",
                unclassified_faces=study.other_faces, counts=counts, features=rows,
                scope="Local nominal coverage only. Remaining delta is against minus library. "
                      "Unknown volumes stay null. Other faces and physical clearance are unassessed.")


def compare_many(study, alternatives):
    """Compare each study against the active study in selection order."""
    if not 1 <= len(alternatives) <= MAX_ALTERNATIVES:
        raise ValueError(f"Choose one to {MAX_ALTERNATIVES} alternatives.")
    results = []
    for number, alternative in enumerate(alternatives, 1):
        try:
            results.append(compare(study, alternative))
        except ValueError as exc:
            raise ValueError(f"Selection {number}. {exc}") from exc
    return tuple(results)
