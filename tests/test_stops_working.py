"""The run fails on a homaic call Home Assistant will remove, so its wording must still be recognized."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.helpers.deprecation import deprecated_function
from homeassistant.helpers.frame import report_usage

import custom_components.homaic

from . import stops_working


@deprecated_function("the_new_way", breaks_in_ha_version="2099.1")
def old_function() -> None:
    """A Home Assistant function that will be removed."""


def old_call() -> None:
    """A Home Assistant call that will stop working."""
    report_usage("calls the old way", breaks_in_ha_version="2099.1")


@pytest.mark.parametrize("call", [old_function, old_call])
async def test_a_call_that_will_stop_working_is_collected(hass: HomeAssistant, call: Callable[[], None]) -> None:
    before = len(stops_working.lines)
    # Home Assistant finds the caller by its file, so this calls from a file in the homaic folder
    file = Path(custom_components.homaic.__file__).parent / f"{call.__name__}.py"
    exec(compile("call()", str(file), "exec"), {"call": call})
    (line,) = stops_working.lines[before:]
    del stops_working.lines[before:]
    assert "2099.1" in line
