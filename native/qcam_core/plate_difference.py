"""Bind a material comparison to two states of one verified Plate history."""
from . import counterbores, part, plate_faces, plate_history, solid_difference
from .cutter_library import CutterLibrary
from .simulation import Study


DifferenceError = solid_difference.DifferenceError
_INVALID = (ValueError, TypeError, AttributeError, KeyError, IndexError, ArithmeticError,
            RecursionError, part.PartError)


def _check(ok):
    if not ok:
        raise DifferenceError("input")


def _verified(history, before_index, after_index, cancel):
    solid_difference._cancelled(cancel)
    _check(type(history) is plate_history.History)
    try:
        history.__post_init__()
        _check(all(type(index) is int and 0 <= index <= history.cursor
                   for index in (before_index, after_index)))
        states = history.states
        original = history.original
        library = original.study.library
        _check(type(library) is CutterLibrary and plate_history._digest_field(library.sha256))
        if len(states) > 1:
            # Use the same recipe, parent, source, library and stock guards as a save.
            packed = plate_history.pack(history)
        else:
            _check(original._checked_inputs == original._inputs(None)
                   and plate_faces.validated(original.body, original.study) == original.stock)
            packed = None
        bindings = []
        for state in states:
            solid_difference._cancelled(cancel)
            study = state.study
            _check(type(state) is plate_history.State and type(study) is Study
                   and state._checked_inputs[4] is study.library and study.library == library)
            evidence, _ = solid_difference._evidence(state.body, cancel)
            # Stock validation already checks fresh choices and unassigned faces.
            # Complete opening assessments are independent of those counts.
            rows = {row.row: row for row in study.library.rows}
            _check(all(tool is rows.get(tool.row) for choice in study.choices
                       for tool in (choice.tool, choice.preview) if tool is not None))
            assessments = counterbores.assess(state.body, study.library, cancelled=cancel.is_set)
            _check(study.counterbores == assessments)
            bindings.append((state, state.body, study, state.stock, state.change, evidence))
        return states, history.cursor, packed, tuple(bindings)
    except DifferenceError:
        raise
    except InterruptedError:
        raise DifferenceError("cancelled") from None
    except _INVALID:
        raise DifferenceError("input") from None


def compare(history, before_index, after_index, python, cancel) -> solid_difference.Result:
    """Compare two exact revisions up to the current cursor in their original frame."""
    states, cursor, packed, bindings = _verified(history, before_index, after_index, cancel)
    before, after = bindings[before_index][1], bindings[after_index][1]
    result = solid_difference.compare(before, after, python, cancel)
    current, new_cursor, new_pack, checked = _verified(history, before_index, after_index, cancel)
    _check(current is states and new_cursor == cursor and new_pack == packed
           and all(old[5] == new[5] and all(a is b for a, b in zip(old[:5], new[:5]))
                   for old, new in zip(bindings, checked, strict=True)))
    if not solid_difference.matches(before, after, result):
        raise DifferenceError("invalid_result")
    solid_difference._cancelled(cancel)
    return result
