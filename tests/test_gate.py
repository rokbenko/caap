from caap import gate


def test_gate_requires_an_exact_validated_text(tmp_path, monkeypatch):
    monkeypatch.setenv("CAAP_RUNS_DIR", str(tmp_path))
    src = "PARAMS = {}\ndef run(s):\n    return 'done'\n"
    assert not gate.is_validated(src)
    gate.mark_validated(src, success=9, total=10, source="test")
    assert gate.is_validated(src)
    assert gate.is_validated(src.replace("\n", "\r\n")), "line endings must not matter"
    assert not gate.is_validated(src + "# edited\n")


def test_gate_rejects_a_failing_policy(tmp_path, monkeypatch):
    monkeypatch.setenv("CAAP_RUNS_DIR", str(tmp_path))
    gate.mark_validated("x = 1\n", success=5, total=10)
    assert not gate.is_validated("x = 1\n")
