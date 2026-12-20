"""Opt-in T3 probe. Run .venv-macos/bin/python -I -B macos/tests/vault_probe.py."""
import fcntl
import os
from pathlib import Path
import plistlib
import secrets
import subprocess
import tempfile
import uuid

MAC = Path(__file__).resolve().parents[1]
SESSION = MAC / "Swift/Sources/LiveSession"


def command(*args, folder, data=None, timeout=30):
    result = subprocess.run(args, cwd=folder, input=data, capture_output=True, timeout=timeout)
    if result.returncode:
        raise SystemExit(f"Vault probe failed at {Path(args[0]).name}, exit {result.returncode}")
    return result.stdout + result.stderr


def build(folder, token, version):
    app = folder / f"Probe{version}.app"
    binary = app / "Contents/MacOS/VaultProbe"
    binary.parent.mkdir(parents=True)
    info = dict(CFBundleIdentifier=f"io.github.xuandyy.LinkDownloader.acceptance.{token}",
                CFBundleVersion=str(version), CFBundleExecutable=binary.name, CFBundlePackageType="APPL")
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
    command("swiftc", "-parse-as-library", SESSION / "CredentialVault.swift", SESSION / "VaultFile.swift",
            MAC / "tests/VaultProbe.swift", "-o", binary, folder=folder, timeout=90)
    command("codesign", "--force", "--sign", "-", "--timestamp=none", app, folder=folder)
    command("codesign", "--verify", "--deep", "--strict", app, folder=folder)
    signature = command("codesign", "-dv", "--verbose=4", app, folder=folder)
    if b"Signature=adhoc" not in signature:
        raise SystemExit("Unexpected signing identity")
    digest = next(row for row in signature.splitlines() if row.startswith(b"CDHash="))
    return binary, digest


def probe(folder):
    token = str(uuid.uuid4()).upper()
    directory = folder / token
    file = directory / "sessions.vault"
    one, original = build(folder, token, 1)
    two, replacement = build(folder, token, 2)
    if original == replacement:
        raise SystemExit("Expected a rebuilt application")
    phrase = secrets.token_hex(24)
    sample = secrets.token_hex(24)

    def run(binary, action, password=phrase):
        command(binary, action, folder=folder, data=f"{password}\n{sample}\n".encode(), timeout=10)
        print(f"v{1 if binary == one else 2} {action} passed")

    def unchanged(expected):
        if file.read_bytes() != expected:
            raise SystemExit("Unexpected change to encrypted file")

    run(one, "create")
    good = file.read_bytes()
    if phrase.encode() in good or sample.encode() in good:
        raise SystemExit("Unexpected cleartext")
    run(one, "read")
    run(two, "read")
    run(two, "reject", secrets.token_hex(24))
    unchanged(good)
    damaged = good[:-1] + bytes([good[-1] ^ 1])
    file.write_bytes(damaged)
    run(two, "reject")
    unchanged(damaged)
    file.write_bytes(good)
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run(two, "contended")
    finally:
        os.close(fd)
    unchanged(good)
    run(two, "update")
    sample = sample[::-1]
    run(one, "read")
    run(two, "clear")
    run(one, "erased")
    if any(directory.iterdir()):
        raise SystemExit("Unexpected residual files")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="vault-probe-") as root:
        probe(Path(root))
    print("Temporary apps and fixtures removed")
