"""Shared native projection controls. Each renderer owns its coordinate system."""
from math import isclose

from .design import PROJECTIONS
from .setup_widgets import action
from .studio import decorate


def presets(orient, *, style="", extra=()):
    """Return checkable projections in shortcut order, with no implicit selection.

    The renderer updates the checked button after a gesture or a restore.
    Free orbit must be able to clear every preset, so this isn't an exclusive
    QButtonGroup. A view with a restricted plane can disable the others.
    """
    controls = {}
    for index, name in enumerate((*PROJECTIONS, *extra), 1):
        button = action(name, lambda key=name: orient(key), style, f"{name} view   {index}")
        button.setCheckable(True)
        controls[name] = button
    return controls


def camera_strip(row, orient, *, fit_tip="", fit_text="", style=""):
    """Add the four named projections and, optionally, one momentary Fit action."""
    controls = presets(orient, style=style)
    if fit_tip:
        fit = action(fit_text, lambda: orient("Fit"), style, fit_tip)
        if not fit_text:
            decorate(fit, "fit")
        controls["Fit"] = fit
    for button in controls.values():
        row.addWidget(button)
    return controls


def sync_projection(controls, angles, yaw, pitch):
    """Check only the rendered projection. Input angles are degrees."""
    for name, (target, tilt) in angles.items():
        delta = (yaw - target + 180.) % 360. - 180.
        match = isclose(delta, 0., abs_tol=1e-6) and isclose(tilt, pitch, abs_tol=1e-6)
        if controls[name].isChecked() != match:
            controls[name].setChecked(match)
