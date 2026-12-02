"""The CodeTour steps in .tours/ must still point at the line they describe."""

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]


def test_every_tour_step_lands_on_its_identifier():
    tours = sorted((ROOT / ".tours").glob("*.tour"))
    if not tours:
        pytest.skip("no .tours/ here (the test image copies only src and tests)")
    for tour in tours:
        for step in json.loads(tour.read_text())["steps"]:
            lines = (ROOT / step["file"]).read_text().splitlines()
            assert 1 <= step["line"] <= len(lines), (tour.name, step["title"])
            name = step["title"].split(": ")[0].split(".")[-1].strip("`")
            assert name in lines[step["line"] - 1], (tour.name, step["title"], lines[step["line"] - 1])
