"""Compare one STEP stock snapshot at an explicit translation in the part axes."""
from dataclasses import dataclass

from . import setup_project, solid_difference


@dataclass(frozen=True, slots=True)
class Comparison:
    difference: solid_difference.Result

    @property
    def part_mm3(self):
        return self.difference.before_mm3

    @property
    def stock_mm3(self):
        return self.difference.after_mm3

    @property
    def excess_mm3(self):
        return self.difference.added_mm3

    @property
    def shortfall_mm3(self):
        return self.difference.removed_mm3

    @property
    def shared_mm3(self):
        return self.difference.shared_mm3

    @property
    def band_mm(self):
        return self.difference.band_mm

    @property
    def offset(self):
        return self.difference.offset

    @property
    def short(self):
        return self.shortfall_mm3 > 0


def assess(part, stock, python, cancel, *, offset) -> Comparison:
    """Measure Stock − Part and Part − Stock using the exact STEP snapshots."""
    def check_cancel():
        if cancel.is_set():
            raise solid_difference.DifferenceError("cancelled")

    check_cancel()
    try:
        if type(offset) is not tuple:
            raise ValueError
        offset = setup_project.vector(offset)
        if (type(part) is not setup_project.Body or type(stock) is not setup_project.Body
                or part.assembly_v2 is not False or stock.assembly_v2 is not False
                or part.key == stock.key):
            raise ValueError
    except (ValueError, AttributeError):
        raise solid_difference.DifferenceError("input") from None
    check_cancel()
    result = solid_difference.compare(part, stock, python, cancel, offset=offset)
    check_cancel()
    valid = solid_difference.matches(part, stock, result, offset=offset)
    check_cancel()
    if not valid:
        raise solid_difference.DifferenceError("invalid_result")
    return Comparison(result)
