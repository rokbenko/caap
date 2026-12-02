import pytest

from caap import notes
from caap.params import apply_params, read_params

SRC = '''import math
PARAMS = {
    "hover_z": 0.06,
    "durations": [1.0, 0.8],
}

def run(s):
    return "done"
'''


def test_read_and_apply_params_changes_only_params():
    assert read_params(SRC)["hover_z"] == 0.06
    new, problems = apply_params(SRC, {"hover_z": 0.05, "durations": [0.9, 0.7]})
    assert not problems
    assert read_params(new) == {"hover_z": 0.05, "durations": [0.9, 0.7]}
    assert new.endswith('def run(s):\n    return "done"\n') and new.startswith("import math\n")


def test_apply_params_rejects_unknown_and_non_numeric():
    new, problems = apply_params(SRC, {"nope": 1, "hover_z": "high", "durations": [1]})
    assert len(problems) == 3
    assert read_params(new) == read_params(SRC), "nothing applied"


def test_missing_params_is_an_error():
    with pytest.raises(ValueError):
        apply_params("def run(s):\n    return 'done'\n", {"a": 1})


def test_notes_dedupe_and_cap(tmp_path):
    path = tmp_path / "notes.md"
    notes.add_lessons(["Close the gripper slowly.", "close the gripper slowly!", "Hover 6 cm up"], path)
    assert notes.load_notes(path).count("- ") == 2
    many = [f"lesson number {i}" for i in range(60)]
    kept = notes.add_lessons(many, path, keep=40)
    assert len(kept) == 40 and kept[-1].endswith("lesson number 59")
    assert notes.load_notes(path).splitlines()[0].startswith("- ")
