from scripts.prepare_session_env import KEYS, stage


def test_session_keys_are_private_distinct_and_stable(tmp_path):
    source, first, second = [tmp_path / name for name in ("source", "first", "second")]
    source.write_bytes(b"OTHER=value")
    stage(source, first)
    assert source.read_bytes() == b"OTHER=value"
    assert first.stat().st_mode & 0o777 == 0o600
    values = dict(line.split("=", 1) for line in first.read_text().splitlines() if line)
    assert len({values[k] for k in KEYS}) == 2
    assert all(len(values[k]) == 64 for k in KEYS)
    stage(first, second)
    assert second.read_bytes() == first.read_bytes()


def test_preserve_existing_key_for_runtime_validation(tmp_path):
    source = tmp_path / "source"
    source.write_text(f"export {KEYS[0]}=already-set\n")
    stage(source, tmp_path / "new")
    data = (tmp_path / "new").read_text()
    assert data.startswith(source.read_text()) and data.count(KEYS[0]) == 1
