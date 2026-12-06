import json
import os
import stat

import pytest

import auth


def test_create_lookup_revoke_and_only_hashes_on_disk(tmp_path):
    path = tmp_path / "keys.json"
    ks = auth.KeyStore(path)
    key = ks.create("anna")
    assert ks.lookup(key) == auth.KeyRecord("anna", ks.lookup(key).key_id)
    assert key not in path.read_text()  # plaintext is never stored
    assert auth.hash_key(key) in path.read_text()
    if os.name != "nt":
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert ks.lookup("wrong") is None and ks.lookup(None) is None and ks.lookup("") is None
    ks.revoke("anna")
    assert ks.lookup(key) is None


def test_one_key_per_user_and_name_check(tmp_path):
    ks = auth.KeyStore(tmp_path / "k.json")
    ks.create("anna")
    with pytest.raises(auth.KeyStoreError):
        ks.create("anna")
    with pytest.raises(auth.KeyStoreError):
        ks.create("bad name\n")
    with pytest.raises(auth.KeyStoreError):
        ks.revoke("nobody")


def test_server_picks_up_changes_without_restart(tmp_path):
    path = tmp_path / "k.json"
    reader = auth.KeyStore(path)
    assert not reader.has_keys()
    key = auth.KeyStore(path).create("anna")  # written by another process (scripts/keys.py)
    assert reader.lookup(key).user == "anna"


def test_legacy_key_is_a_fallback_and_not_written(tmp_path):
    ks = auth.KeyStore(tmp_path / "none.json", legacy_key="old-shared-key")
    assert ks.has_keys()
    assert ks.lookup("old-shared-key").user == "legacy"
    assert not (tmp_path / "none.json").exists()


def test_invalid_file_stops_the_start_but_a_broken_edit_keeps_the_last_state(tmp_path):
    path = tmp_path / "k.json"
    path.write_text("not json")
    with pytest.raises(auth.KeyStoreError):
        auth.KeyStore(path)
    path.write_text(json.dumps({"keys": []}))
    ks = auth.KeyStore(path)
    key = ks.create("anna")
    path.write_text("{broken")
    assert ks.lookup(key).user == "anna"


def test_clean_for_logs():
    assert "\n" not in auth.clean("a\nb")
    assert len(auth.clean("x" * 500)) <= 60
