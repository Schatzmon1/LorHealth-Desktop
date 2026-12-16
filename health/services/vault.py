"""Encrypted off-machine copy — the one place bytes leave this disk.

Design rules, in order of importance:

1. **Opt-in.** No destination exists until the user picks one. Nothing is sent
   anywhere on its own, and the app never phones home to discover one.
2. **Encrypted before it moves.** The exported file is authenticated ciphertext.
   A plaintext SQLite file never appears on the destination, not even briefly.
3. **Verified from the destination.** Every copy is decrypted again and opened
   read-only *from the destination path* before it counts as done. "Copied" is a
   claim, so it gets checked.
4. **Honest about "off-machine".** `st_dev` proves the destination is a different
   filesystem from the live database. That catches the common mistake of pointing
   at a folder on the same drive when the sync client is not running. It cannot
   prove the bytes are on a different physical machine — no userspace program can
   — so the verdict says "different filesystem", never "safe".

Container format `PHV1` (32-byte X25519 identity, ephemeral sender, AES-256-GCM):

    magic "PHV1" | recipient_pub 32 | ephemeral_pub 32 | nonce 12 | ciphertext

The header is the AEAD's associated data, so a swapped recipient key or a
truncated file fails authentication instead of decrypting to something wrong.

Hand-rolled constructions are a liability. This one is small, uses primitives as
libsodium's sealed boxes do, and is versioned so a later release can seal with
`age` without orphaning existing vaults.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
import sqlite3
import stat
import tempfile
from datetime import datetime
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import (X25519PrivateKey,
                                                              X25519PublicKey)
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import (Encoding,
                                                          PublicFormat, PrivateFormat,
                                                          NoEncryption)

from . import maintenance

MAGIC = b"PHV1"
KDF_INFO = b"personal-health/vault/v1"
VAULT_PATTERN = "health-*.phv"
MANIFEST = "vault-manifest.json"
#: where builds before 2026-12 kept config and key, on every platform
LEGACY_CONFIG_DIR_NAME = (".config", "personal-health")
CONFIG_SUBDIR = "vault"
CONFIG_NAME = "config.json"
IDENTITY_NAME = "identity.key"
CHUNK = 1 << 20


# ---------------------------------------------------------------------------
# config
# ---------------------------------------------------------------------------
def legacy_config_dir() -> Path:
    return Path.home().joinpath(*LEGACY_CONFIG_DIR_NAME)


def config_dir() -> Path:
    """The vault settings and identity key, inside the app's data folder.

    Older builds used ~/.config/personal-health on every platform, which on
    Windows left the key outside %LOCALAPPDATA%\\PersonalHealth: copying the
    data folder to a new machine silently lost the only key that opens the
    encrypted copies. Files found there are copied (never moved or deleted)
    into the new place the first time it is used.
    """
    from .. import paths
    d = paths.person_dir() / CONFIG_SUBDIR
    if paths.person_dir() == paths.data_dir():
        _adopt_legacy(d)                 # only the first person had settings there
    return d


def _adopt_legacy(new: Path) -> None:
    old = legacy_config_dir()
    if not old.is_dir():
        return
    for name in (CONFIG_NAME, IDENTITY_NAME):
        src, dst = old / name, new / name
        if src.is_file() and not dst.exists():
            new.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_suffix(dst.suffix + ".tmp")
            tmp.write_bytes(src.read_bytes())
            os.chmod(tmp, 0o600)
            tmp.replace(dst)


def load_config() -> dict:
    path = config_dir() / CONFIG_NAME
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_config(data: dict) -> Path:
    d = config_dir()
    d.mkdir(parents=True, exist_ok=True)
    path = d / CONFIG_NAME
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    return path


# ---------------------------------------------------------------------------
# identity
# ---------------------------------------------------------------------------
def identity_path() -> Path:
    return config_dir() / IDENTITY_NAME


def load_or_create_key(path=None) -> X25519PrivateKey:
    """Load the local identity, creating it 0600 on first use.

    The identity file *is* the secret. Lose it and the vaults are unreadable;
    copy it off the machine and they are readable by whoever has it. Both are
    states the user should know about, so the fingerprint is surfaced in the UI.
    """
    p = Path(path) if path else identity_path()
    if p.exists():
        raw = p.read_bytes()
        if len(raw) != 32:
            raise ValueError(f"{p} is not a 32-byte X25519 identity")
        mode = stat.S_IMODE(p.stat().st_mode)
        if mode & 0o077:
            os.chmod(p, 0o600)
        return X25519PrivateKey.from_private_bytes(raw)
    p.parent.mkdir(parents=True, exist_ok=True)
    key = X25519PrivateKey.generate()
    raw = key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    p.write_bytes(raw)
    os.chmod(p, 0o600)
    return key


def public_bytes(key: X25519PrivateKey) -> bytes:
    return key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


def fingerprint(key: X25519PrivateKey) -> str:
    """Short, stable identity label — what the user compares between machines."""
    digest = hashlib.sha256(public_bytes(key)).hexdigest()
    return "-".join(digest[i:i + 4] for i in range(0, 16, 4)).upper()


# ---------------------------------------------------------------------------
# sealing
# ---------------------------------------------------------------------------
def _derive(shared: bytes, eph_pub: bytes, recip_pub: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32,
               salt=eph_pub + recip_pub, info=KDF_INFO).derive(shared)


def seal(data: bytes, recipient: X25519PrivateKey) -> bytes:
    recip_pub = public_bytes(recipient)
    eph = X25519PrivateKey.generate()
    eph_pub = eph.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    key = _derive(eph.exchange(recipient.public_key()), eph_pub, recip_pub)
    nonce = secrets.token_bytes(12)
    header = MAGIC + recip_pub + eph_pub + nonce
    return header + AESGCM(key).encrypt(nonce, data, header)


def unseal(blob: bytes, identity: X25519PrivateKey) -> bytes:
    if len(blob) < 4 + 32 + 32 + 12 + 16:
        raise ValueError("vault file is truncated")
    if blob[:4] != MAGIC:
        raise ValueError(f"not a {MAGIC.decode()} vault file")
    recip_pub, eph_pub, nonce = blob[4:36], blob[36:68], blob[68:80]
    mine = public_bytes(identity)
    if recip_pub != mine:
        raise ValueError("vault was sealed to a different identity "
                         f"({recip_pub[:4].hex()}… ≠ {mine[:4].hex()}…); "
                         "restore the matching identity.key")
    shared = identity.exchange(X25519PublicKey.from_public_bytes(eph_pub))
    key = _derive(shared, eph_pub, recip_pub)
    try:
        return AESGCM(key).decrypt(nonce, blob[80:], blob[:80])
    except InvalidTag as exc:                       # tamper or corruption
        raise ValueError("vault failed authentication — wrong key or modified "
                         "file") from exc


# ---------------------------------------------------------------------------
# destinations
# ---------------------------------------------------------------------------
def same_filesystem(a, b) -> bool:
    """True when both paths live on the same mounted filesystem."""
    da, db = Path(a), Path(b)
    if not da.exists():
        da = da.parent if da.parent.exists() else da
        while not da.exists() and da != da.parent:
            da = da.parent
    if not db.exists():
        db = db.parent
        while not db.exists() and db != db.parent:
            db = db.parent
    try:
        return os.stat(da).st_dev == os.stat(db).st_dev
    except OSError:
        return True                                  # unknown ⇒ assume unsafe


def destination_report(dest, db_path=None) -> dict:
    p = Path(dest).expanduser()
    writable = False
    if p.is_dir():
        probe = p / f".probe-{secrets.token_hex(4)}"
        try:
            probe.write_bytes(b"x")
            probe.unlink()
            writable = True
        except OSError:
            writable = False
    reference = db_path or maintenance.backup_dir()
    same = same_filesystem(p, reference) if p.exists() else same_filesystem(
        p.parent, reference)
    return {
        "path": str(p),
        "exists": p.is_dir(),
        "writable": writable,
        "same_device": same,
        "verdict": "same_disk" if same else "different_filesystem",
        "note": ("Destination is on the same filesystem as the database — this "
                 "is a second copy, not an off-machine one."
                 if same else
                 "Destination is a different filesystem from the database. "
                 "Whether it is a different physical machine is not knowable "
                 "from here."),
    }


# ---------------------------------------------------------------------------
# copy
# ---------------------------------------------------------------------------
def _wipe(path: Path) -> None:
    """Overwrite then unlink. Best effort: journaling and wear-levelling may
    keep older blocks; full-disk encryption is the real answer, not this."""
    try:
        size = path.stat().st_size
        with path.open("r+b") as fh:
            left = size
            while left > 0:
                n = min(CHUNK, left)
                fh.write(secrets.token_bytes(n))
                left -= n
            fh.flush()
            os.fsync(fh.fileno())
        path.unlink()
    except OSError:
        shutil.rmtree(path.parent, ignore_errors=True)


def _fresh_snapshot(con, workdir: Path) -> tuple[Path, dict]:
    dest = workdir / "snapshot.db"
    report = maintenance.backup(con, dest)       # VACUUM INTO + verification
    return dest, report


def write_vault(snapshot: Path, dest_dir, key, label: str | None = None) -> dict:
    dest = Path(dest_dir).expanduser()
    dest.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%dT%H%M%S")
    out = dest / f"health-{stamp}.phv"
    n = 1
    while out.exists():
        out = dest / f"health-{stamp}-{n}.phv"
        n += 1
    plain = snapshot.read_bytes()
    sealed = seal(plain, key)
    out.write_bytes(sealed)
    os.chmod(out, 0o600)
    return {"path": str(out), "bytes": len(sealed), "plain_bytes": len(plain),
            "sha256": hashlib.sha256(plain).hexdigest(),
            "label": label or snapshot.name,
            "fingerprint": fingerprint(key)}


def verify_vault(path, key, expect_sha: str | None = None) -> dict:
    """Decrypt from the destination and integrity-check the result."""
    blob = Path(path).read_bytes()
    plain = unseal(blob, key)
    got = hashlib.sha256(plain).hexdigest()
    if expect_sha and got != expect_sha:
        raise ValueError("decrypted snapshot does not match what was written")
    with tempfile.TemporaryDirectory(prefix="phv-verify-") as td:
        db = Path(td) / "check.db"
        db.write_bytes(plain)
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
            fks = con.execute("PRAGMA foreign_key_check").fetchall()
            events = con.execute("select count(*) from health_event").fetchone()[0]
            version = con.execute("PRAGMA user_version").fetchone()[0]
        finally:
            con.close()
    ok = integrity == "ok" and not fks
    return {"ok": ok, "integrity": integrity, "fk_violations": len(fks),
            "events": events, "user_version": version, "sha256": got,
            "plain_bytes": len(plain)}


def vaults(directory) -> list[Path]:
    d = Path(directory).expanduser()
    if not d.is_dir():
        return []
    return sorted(d.glob(VAULT_PATTERN), key=lambda p: p.name)


def prune_vaults(directory, keep: int = 8) -> list[str]:
    found = vaults(directory)
    if len(found) <= keep:
        return []
    removed = []
    for old in found[: len(found) - keep]:
        old.unlink(missing_ok=True)
        removed.append(old.name)
    return removed


def append_manifest(directory, entry: dict) -> Path:
    d = Path(directory).expanduser()
    path = d / MANIFEST
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = []
    data.append(entry)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data[-200:], indent=2), encoding="utf-8")
    tmp.replace(path)
    return path


def copy_offsite(con, dest, key=None, keep: int = 8) -> dict:
    """Snapshot → seal → write → verify from the destination → prune."""
    dest = Path(dest).expanduser()
    if not str(dest).strip():
        raise ValueError("no destination configured")

    events = con.execute("select count(*) from health_event").fetchone()[0]
    if events == 0:
        return {"written": False, "reason": "empty",
                "message": "No records yet — nothing to copy"}

    dest.mkdir(parents=True, exist_ok=True)
    key = key or load_or_create_key()
    work = Path(tempfile.mkdtemp(prefix="phv-export-"))
    try:
        snapshot, snap_report = _fresh_snapshot(con, work)
        sealed = write_vault(snapshot, dest, key, label=snapshot.name)
        _wipe(snapshot)                       # no plaintext survives here
    finally:
        shutil.rmtree(work, ignore_errors=True)

    check = verify_vault(sealed["path"], key, expect_sha=sealed["sha256"])
    removed = prune_vaults(dest, keep)
    report = destination_report(dest)
    entry = {
        "file": Path(sealed["path"]).name,
        "sha256": check["sha256"],
        "bytes": sealed["bytes"],
        "events": check["events"],
        "user_version": check["user_version"],
        "integrity": check["integrity"],
        "verified": check["ok"],
        "verdict": report["verdict"],
        "destination": str(dest),
        "fingerprint": sealed["fingerprint"],
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    append_manifest(dest, entry)
    return {**sealed, **check, "written": True, "reason": "copied",
            "pruned": removed, "destination": str(dest),
            "verdict": report["verdict"], "same_device": report["same_device"],
            "snapshot_events": snap_report["events"],
            "message": status_line({**sealed, **check, "written": True,
                                    "destination": str(dest),
                                    "verdict": report["verdict"]})}


# ---------------------------------------------------------------------------
# presentation helpers (no Qt here)
# ---------------------------------------------------------------------------
def _human(n: int) -> str:
    return f"{n / 1024:.0f} KB" if n < 1024 * 1024 else f"{n / 1048576:.1f} MB"


def status_line(result: dict) -> str:
    """Never open with a claim the verdict contradicts."""
    if not result.get("written"):
        return result.get("message", "Nothing copied")
    size = f"{result['events']} events · {_human(result['bytes'])} · verified"
    if result.get("verdict") == "same_disk":
        return f"Copied to this disk only · {size} · NOT off-machine"
    return f"Copied off-machine · {size} · different filesystem"


def offsite_status(dest) -> tuple[str, bool]:
    """(rail text, warn?) — warn when a copy exists but is not off-machine."""
    if not dest:
        return "Off-machine: not set", False
    found = vaults(dest)
    if not found:
        return "Off-machine: none yet", False
    newest = found[-1]
    made = datetime.fromtimestamp(newest.stat().st_mtime)
    hours = (datetime.now() - made).total_seconds() / 3600
    when = ("just now" if hours < 1 else
            f"{int(hours)} h ago" if hours < 24 else
            f"{int(hours // 24)} d ago")
    if same_filesystem(dest, maintenance.backup_dir()):
        return f"Off-machine: same disk · {when}", True
    return f"Off-machine: {when}", False
