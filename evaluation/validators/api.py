"""Single shared validation API used by every RCA evaluation runner."""
from .common import Audit
from .validate_raw_to_use import validate_raw_to_use as raw_check
from .validate_use_to_seg import validate_use_to_seg as seg_check
from .validate_visual import validate_visual_preparation as visual_check


def run_check(function, *args):
    try:
        return function(*args)
    except (TypeError, ValueError, AttributeError, KeyError, OverflowError) as exc:
        audit = Audit()
        audit.invalid_input = True
        audit.require("structure", "input", False,
                      "Invalid data could not be validated: " + type(exc).__name__ + ": " + str(exc))
        return audit.report("Invalid validation input", None, None, {}, {}, {},
                            ["This is a failed validation, not a successful preservation result."])


def validate_raw(method, raw, use, raw_path, use_path, runtime):
    return run_check(raw_check, method, raw, use, raw_path, use_path, runtime)


def validate_seg(use, seg, use_path, seg_path, runtime):
    return run_check(seg_check, use, seg, use_path, seg_path, runtime)


def validate_visual(seg, figure):
    return visual_check(seg, figure)
