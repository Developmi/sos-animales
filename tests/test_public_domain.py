"""The public domain is sosanimales.app; the old launch hosts must not come back."""

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN = ("sosanimales.developmi.com", "media-sosanimales")
HISTORY = {"CHANGELOG.md", "tests/test_public_domain.py"}


def test_tracked_files_do_not_mention_the_old_launch_hosts() -> None:
    files = (
        subprocess.run(
            ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True
        )
        .stdout.decode()
        .split("\0")
    )
    offenders = []
    for name in filter(None, files):
        if name in HISTORY or not (ROOT / name).is_file():
            continue
        text = (ROOT / name).read_bytes().decode("utf-8", errors="ignore")
        offenders += [f"{name}: {word}" for word in FORBIDDEN if word in text]
    assert offenders == []


OLD_MAIL_DOMAIN = "@" + "developmi.com"
MAIL_EXCEPTIONS = (
    "CHANGELOG.md",
    "vex/",
    "Dockerfile",
    "proxy/Dockerfile",
    "tests/shared/test_email.py",
)


def test_contact_addresses_use_the_public_domain() -> None:
    files = (
        subprocess.run(
            ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True
        )
        .stdout.decode()
        .split("\0")
    )
    offenders = []
    for name in filter(None, files):
        if name.startswith(MAIL_EXCEPTIONS) or not (ROOT / name).is_file():
            continue
        text = (ROOT / name).read_bytes().decode("utf-8", errors="ignore")
        if OLD_MAIL_DOMAIN in text:
            offenders.append(name)
    assert offenders == []
