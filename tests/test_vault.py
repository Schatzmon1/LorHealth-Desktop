import hashlib
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from health.db.connection import TARGET_VERSION, open_db
from health.domain.timeutil import parse_local
from health.services import maintenance, vault
from health.services import nutrition as ns


@pytest.fixture
def key(tmp_path):
    return vault.load_or_create_key(tmp_path / "identity.key")


def seeded(tmp_path, name="live.db"):
    con = open_db(tmp_path / name)
    food = ns.upsert_food(con, "Oatmeal, cooked", source_code="FDC:173944",
                          nutrients={"energy_kcal": {"amt": 71, "unit": "kcal",
                                                     "basis": "db"}})
    ns.log_meal(con, parse_local("2026-11-13 08:15"), "UTC",
                [{"food_id": food, "quantity": 100, "unit": "g"}],
                subtype="breakfast")
    ns.log_meal(con, parse_local("2026-11-13 12:40"), "UTC",
                [{"food_id": food, "quantity": 200, "unit": "g"}], subtype="lunch")
    return con, food, tmp_path / name


# -- crypto -----------------------------------------------------------------
def test_seal_round_trip_is_byte_identical(key):
    data = os.urandom(5000)
    blob = vault.seal(data, key)
    assert blob[:4] == b"PHV1"
    assert len(blob) > len(data)
    assert vault.unseal(blob, key) == data


def test_each_seal_uses_a_fresh_ephemeral_key(key):
    a = vault.seal(b"same plaintext", key)
    b = vault.seal(b"same plaintext", key)
    assert a[36:68] != b[36:68]          # different ephemeral public keys
    assert a[68:80] != b[68:80]          # different nonces
    assert a[80:] != b[80:]              # therefore different ciphertext


def test_tampered_ciphertext_fails_authentication(key):
    blob = bytearray(vault.seal(b"health records", key))
    blob[-1] ^= 0x01
    with pytest.raises(ValueError, match="authentication"):
        vault.unseal(bytes(blob), key)


def test_swapped_recipient_header_is_rejected(key, tmp_path):
    other = vault.load_or_create_key(tmp_path / "other.key")
    blob = bytearray(vault.seal(b"secret", key))
    blob[4:36] = vault.public_bytes(other)
    with pytest.raises(ValueError, match="different identity"):
        vault.unseal(bytes(blob), key)


def test_wrong_identity_cannot_open(key, tmp_path):
    other = vault.load_or_create_key(tmp_path / "other.key")
    blob = vault.seal(b"secret", key)
    with pytest.raises(ValueError):
        vault.unseal(blob, other)


def test_truncated_file_is_rejected(key):
    blob = vault.seal(b"secret", key)[:40]
    with pytest.raises(ValueError, match="truncated"):
        vault.unseal(blob, key)


POSIX_MODES = pytest.mark.skipif(
    os.name == "nt", reason="Windows has no Unix permission bits; the key is "
    "protected by the user profile's ACL instead")


@POSIX_MODES
def test_identity_is_created_0600(tmp_path):
    p = tmp_path / "id.key"
    k = vault.load_or_create_key(p)
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
    assert len(p.read_bytes()) == 32
    assert vault.load_or_create_key(p).private_bytes_raw() == k.private_bytes_raw()


@POSIX_MODES
def test_loose_permissions_are_tightened(tmp_path):
    p = tmp_path / "id.key"
    vault.load_or_create_key(p)
    os.chmod(p, 0o644)
    vault.load_or_create_key(p)
    assert stat.S_IMODE(p.stat().st_mode) == 0o600


def test_fingerprint_is_stable_and_short(key, tmp_path):
    a = vault.fingerprint(key)
    b = vault.fingerprint(vault.load_or_create_key(tmp_path / "identity.key"))
    assert a == b and len(a) == 19 and a.count("-") == 3


# -- destination honesty ----------------------------------------------------
def test_same_disk_is_reported_as_not_off_machine(tmp_path):
    con, _, db = seeded(tmp_path)
    dest = tmp_path / "copies"
    dest.mkdir()
    report = vault.destination_report(dest, db)
    assert report["same_device"] is True
    assert report["verdict"] == "same_disk"
    assert "not an off-machine one" in report["note"]


@pytest.mark.skipif(not sys.platform.startswith("linux"),
                    reason="mounts a tmpfs with sudo; Linux only")
def test_different_filesystem_verdict(tmp_path):
    mount = Path("/tmp/offsite-test")
    mount.mkdir(exist_ok=True)
    ok = subprocess.run(["sudo", "-n", "mount", "-t", "tmpfs", "-o", "size=32m",
                         "tmpfs", str(mount)], capture_output=True).returncode == 0
    if not ok:
        pytest.skip("cannot mount a tmpfs here")
    try:
        con, _, db = seeded(tmp_path)
        report = vault.destination_report(mount, db)
        assert report["same_device"] is False
        assert report["verdict"] == "different_filesystem"
        assert report["writable"] is True
    finally:
        subprocess.run(["sudo", "-n", "umount", str(mount)], capture_output=True)


@POSIX_MODES
@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0,
                    reason="root ignores directory permissions")
def test_unwritable_destination_is_reported(tmp_path):
    ro = tmp_path / "ro"
    ro.mkdir()
    os.chmod(ro, 0o500)
    try:
        report = vault.destination_report(ro, tmp_path)
        assert report["writable"] is False
    finally:
        os.chmod(ro, 0o700)


# -- copy -------------------------------------------------------------------
def test_copy_writes_only_ciphertext(tmp_path, key):
    con, _, db = seeded(tmp_path)
    dest = tmp_path / "offsite"
    r = vault.copy_offsite(con, dest, key=key)
    assert r["written"] is True and r["ok"] is True
    files = sorted(p.name for p in dest.iterdir())
    assert any(f.endswith(".phv") for f in files)
    assert not any(f.endswith(".db") for f in files), files
    blob = Path(r["path"]).read_bytes()
    assert b"SQLite format 3" not in blob
    assert b"Oatmeal" not in blob          # names do not leak in the clear
    assert b"health_event" not in blob


def test_copy_is_verified_from_the_destination(tmp_path, key):
    con, _, db = seeded(tmp_path)
    dest = tmp_path / "offsite"
    r = vault.copy_offsite(con, dest, key=key)
    assert r["integrity"] == "ok"
    assert r["fk_violations"] == 0
    assert r["events"] == 2
    assert r["user_version"] == TARGET_VERSION
    # independent check straight from the file on the destination
    again = vault.verify_vault(r["path"], key, expect_sha=r["sha256"])
    assert again["ok"] is True and again["events"] == 2


def test_no_plaintext_snapshot_is_left_behind(tmp_path, key):
    # the system temp dir, not a hard-coded /tmp: on Windows "/tmp" is C:\tmp,
    # which would make this test pass without looking anywhere real
    tmp = Path(tempfile.gettempdir())

    def scratch():
        return set(tmp.glob("phv-export-*")) | set(tmp.glob("phv-verify-*"))

    before = scratch()
    con, _, db = seeded(tmp_path)
    dest = tmp_path / "offsite"
    vault.copy_offsite(con, dest, key=key)
    leftovers = scratch() - before
    assert leftovers == set(), leftovers


def test_config_and_key_live_in_the_data_folder(tmp_path, monkeypatch):
    from health import paths
    monkeypatch.setattr(paths, "data_dir", lambda: tmp_path / "data")
    monkeypatch.setattr(vault, "legacy_config_dir", lambda: tmp_path / "nowhere")
    assert vault.config_dir() == tmp_path / "data" / "vault"
    vault.save_config({"offsite_path": "X:/copies"})
    assert vault.load_config() == {"offsite_path": "X:/copies"}
    assert vault.identity_path().parent == tmp_path / "data" / "vault"


def test_legacy_key_is_copied_not_moved(tmp_path, monkeypatch):
    from health import paths
    old = tmp_path / "legacy"
    old_key = vault.load_or_create_key(old / vault.IDENTITY_NAME)
    (old / vault.CONFIG_NAME).write_text('{"offsite_path": "E:/usb"}', encoding="utf-8")
    monkeypatch.setattr(paths, "data_dir", lambda: tmp_path / "data")
    monkeypatch.setattr(vault, "legacy_config_dir", lambda: old)

    adopted = vault.load_or_create_key()
    assert vault.fingerprint(adopted) == vault.fingerprint(old_key)
    assert vault.load_config()["offsite_path"] == "E:/usb"
    assert (old / vault.IDENTITY_NAME).exists()          # the original stays put

    # a key already in the new place is never overwritten by the legacy one
    (old / vault.IDENTITY_NAME).write_bytes(os.urandom(32))
    assert vault.fingerprint(vault.load_or_create_key()) == vault.fingerprint(old_key)


def test_manifest_records_each_copy(tmp_path, key):
    con, _, db = seeded(tmp_path)
    dest = tmp_path / "offsite"
    vault.copy_offsite(con, dest, key=key)
    con2 = con
    import json
    entries = json.loads((dest / vault.MANIFEST).read_text())
    assert len(entries) == 1
    assert entries[0]["verified"] is True
    assert len(entries[0]["sha256"]) == 64
    assert entries[0]["fingerprint"] == vault.fingerprint(key)


def test_prune_bounds_offsite_directory(tmp_path, key):
    con, _, db = seeded(tmp_path)
    dest = tmp_path / "offsite"
    for _ in range(5):
        vault.copy_offsite(con, dest, key=key, keep=2)
    assert len(vault.vaults(dest)) == 2


def test_empty_database_copies_nothing(tmp_path, key):
    con = open_db(tmp_path / "empty.db")
    dest = tmp_path / "offsite"
    r = vault.copy_offsite(con, dest, key=key)
    assert r["written"] is False and r["reason"] == "empty"
    assert not dest.exists()


def test_missing_destination_is_an_error(tmp_path, key):
    con, _, db = seeded(tmp_path)
    with pytest.raises(ValueError):
        vault.copy_offsite(con, "   ", key=key)


# -- restore drill ----------------------------------------------------------
def test_restore_from_the_vault_yields_a_working_database(tmp_path, key):
    con, _, db = seeded(tmp_path)
    dest = tmp_path / "offsite"
    r = vault.copy_offsite(con, dest, key=key)

    # disaster: the live database is gone
    con.close()
    recovered = tmp_path / "restored.db"
    plain = vault.unseal(Path(r["path"]).read_bytes(), key)
    recovered.write_bytes(plain)
    assert hashlib.sha256(plain).hexdigest() == r["sha256"]

    back = open_db(recovered)
    try:
        meals = back.execute("select count(*) from health_event where "
                             "event_type='meal'").fetchone()[0]
        names = [row[0] for row in back.execute(
            "select food_name_snapshot from meal_item")]
        assert meals == 2
        assert "Oatmeal, cooked" in names
    finally:
        back.close()


def test_status_line_never_claims_off_machine_for_same_disk(tmp_path, key):
    con, _, db = seeded(tmp_path)
    dest = tmp_path / "copies"
    r = vault.copy_offsite(con, dest, key=key)
    line = vault.status_line(r)
    assert "verified" in line
    assert "NOT off-machine" in line
    assert not line.startswith("Copied off-machine")


def test_offsite_status_before_and_after(tmp_path, key):
    assert vault.offsite_status(None)[0] == "Off-machine: not set"
    assert vault.offsite_status(tmp_path / "empty")[0] == "Off-machine: none yet"
    con, _, db = seeded(tmp_path)
    dest = tmp_path / "copies"
    vault.copy_offsite(con, dest, key=key)
    text, warn = vault.offsite_status(dest)
    assert "just now" in text
    assert warn is True                     # same filesystem, so warn
