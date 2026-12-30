"""Path-free study reports and display values for automatic study inspectors."""
from dataclasses import asdict

from .openings import _EPS as RIM_TOLERANCE


def volume_text(value):
    """Display mm³ without suggesting full coverage for a positive remainder."""
    if value is None:
        return "Unknown"
    if 0 < value < .0005:
        return "<0.001"
    return f"{value:,.3f}" if value else "0"


def status_of(choice):
    """Use one precedence order in full study reports and limited summaries."""
    if choice.hole.reason:
        return "unsupported"
    if choice.partial:
        return "partial"
    if choice.tool is None:
        return "unresolved"
    return "full"


def _feature(number, choice):
    hole, disk = choice.hole, choice.disk
    status = status_of(choice)
    dimensions = {}
    if not hole.reason:
        dimensions = dict(center_mm=hole.center, axis=hole.axis, depth_mm=hole.depth)
        # The opening normal and in-plane length axis answer different questions.
        # A nearly square pocket has no unique long side at the reader tolerance.
        if choice.slot or (choice.pocket and hole.length - hole.width > RIM_TOLERANCE):
            dimensions["length_axis"] = hole.direction
        if choice.slot:
            dimensions.update(width_mm=hole.diameter, length_mm=hole.diameter + hole.span)
            if hole.kind == "Through slot" and choice.tool is not None:
                offset = choice.slot_offset_mm
                dimensions["slot_sweep"] = dict(mode="straight" if offset is None else "offset",
                                                center_offset_mm=0. if offset is None else offset)
        elif choice.pocket:
            split = choice.pocket_residual
            dimensions.update(width_mm=hole.width, length_mm=hole.length, radius_mm=hole.radius)
            dimensions["pocket_residual"] = asdict(split) if split else None
        else:
            dimensions.update(diameter_mm=hole.diameter)

    # Only a partial preview has its own ranking. The full-coverage tie count
    # is always zero in that case, even with several identical previews.
    return dict(
        feature=number, feature_key=hole.key, kind=hole.kind, status=status,
        **dimensions,
        nominal_mm3=None if hole.reason else choice.volume,
        remaining_mm3=choice.residual, reason=choice.reason or None,
        tool_guid=disk.guid if disk else None, row=disk.row if disk else None,
        ties=choice.preview_ties if choice.partial else choice.ties,
        holder_available=bool(disk.segments and not disk.holder_issue) if disk else None,
        holder_issue=disk.holder_issue if disk and disk.holder_issue else None,
    )


def report(study):
    """Preserve study order so the one-based feature numbers match the CLI."""
    return dict(
        sources_sha256=dict(part=study.source_key.removeprefix("step:"),
                            geometry=study.geometry, library=study.library.sha256),
        length_unit="mm", volume_unit="mm3", unclassified_faces=study.other_faces,
        features=[_feature(i, choice) for i, choice in enumerate(study.choices, 1)],
        scope="Local nominal volumes assume each opening starts filled. Other faces are unassessed.",
    )


def variant(part, study, i, copy, revised, j):
    """Describe a verified enlargement in exactly the same terms in the CLI and desktop."""
    before = report(study)
    after = report(revised)
    return dict(command="variant", sources_sha256=before["sources_sha256"],
                variant_sha256=after["sources_sha256"]["part"],
                original=before["features"][i], revised=after["features"][j],
                original_covered=study.simulated, revised_covered=revised.simulated,
                features=len(study.choices), volume_reduction_mm3=part.mesh["volume"]-copy.mesh["volume"],
                scope="Temporary solid only. The variant may renumber features. No fixture or motion checks.")
