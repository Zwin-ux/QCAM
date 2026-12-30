"""Read-only scope of the selectable offline path interpretations."""
from . import mill_blocks as blocks, mill_study as study
from .mill_plot import MAX_DRAW


def scope(mode: str, *, detailed: bool = False) -> tuple[tuple[str, str], ...]:
    """Return plain-text rows. The full report adds numeric and drawing limits."""
    if type(mode) is not str or mode not in study.MODES:
        raise ValueError("Choose a supported review profile.")
    title, profile, initial, _ = study.MODES[mode]
    limits = study.LIMITS
    curves = profile in (blocks.CURVES, blocks.CURVES_XY_END)
    moves = "G0 rapid, G1 straight feed. G20 inches, G21 mm. Positive F in units/min."
    drawing = f"{MAX_DRAW:,} straight spans or isolated points per drawing"
    if curves:
        start = ("XYZ, plane and distance mode start unknown." if initial.distance is None else
                 "Starts in absolute mode on the XY plane.")
        start += " First point needs complete absolute XYZ."
        moves += " G90/G91 select absolute/incremental. Planes G17/G18/G19."
        extra = (
            ("Arcs", "G2/G3 need a start, plane, feed and in-plane I/J/K center offsets. "
                     "P allows 1–16 turns. No radius format."),
            ("Cycles", "Explicit G81 needs XYZ and R each time, a start, plane, feed and G98 or G99. "
                       f"L allows 1–{limits.max_repeats} repeats. G80 cancels."),
        )
        end = "M2 or literal M30" if profile == blocks.CURVES_XY_END else "M2"
        excluded = ("M30, " if profile == blocks.CURVES else "") + "G64, tool and spindle commands."
        drawing += ", up to 8,192 spans per arc"
    elif profile == blocks.GENERATOR:
        start = "Absolute XYZ from zero in XY. Omitted axes keep their values."
        extra = (("Markers", "Standalone M3 or M4 with positive S, or M5 without S. Display only."),)
        end = "M2 or %"
        excluded = "Arcs, cycles, tool changes, G17, G90, G91, G64 and M30."
    elif profile == blocks.EXAMPLE:
        start = "Absolute XYZ in XY. Opening G0 moves can establish axes separately. G1 travel needs known XYZ."
        moves += " G17 and G90 accepted."
        extra = (("Markers", "M6 with T1 stands alone. M3 with positive S or M5 without S may accompany motion. "
                             "Display only."),)
        end = "M30"
        excluded = "Arcs, cycles, G91, G64, M2, M4 and tools other than T1."
    elif profile == blocks.NOMINAL_XYZ:
        start = "Absolute XYZ in XY. The first point must be a complete G0 destination."
        moves += " G17 and G90 accepted."
        extra = (("Path control", "One standalone G64 with positive P after units and before the first point. "
                                  "Blending is unmodeled."),)
        end = "M2"
        excluded = "Arcs, cycles, G91, M30, tool and spindle commands."
    else:
        raise ValueError("No scope is available for this review profile.")

    rows = (
        ("Start", start),
        ("Moves", moves),
        *extra,
        ("End", f"Standalone {end}. Only blanks and inert comments may follow."),
        ("Excluded", f"{excluded} No macros, active comments, work offsets or compensation."),
        ("Limits", f"UTF-8 · {blocks._MAX_DOCUMENT_BYTES / (1 << 20):g} MiB · {limits.max_lines:,} lines · "
                   f"{limits.max_line_bytes:,} bytes per line · {limits.max_events:,} events"),
        ("Version", f"{title} · {profile} · {study.ENGINE}"),
    )
    if detailed:
        maximum = blocks._MAX_MAGNITUDE
        rows += (
            ("Numbers", f"Ordinary numbers up to 40 characters. XYZ within ±{maximum:,} mm. "
                        f"Feed up to {maximum:,} mm/min."),
            ("Display", f"{drawing}. Actual motion, timing and collisions remain unknown."),
        )
        if curves:
            rows += (("Centers", "Bracket arithmetic only for I/J/K. Supports +, -, * and SQRT with "
                                  "32-character literals, 96 terms and 12 levels."),)
    return rows
