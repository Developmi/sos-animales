"""Visible texts use neutral Colombian Spanish: no voseo, no Rioplatense words."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "app"
SUFFIXES = {".html", ".txt", ".py", ".js"}
# Voseo verb forms, the pronoun vos and Rioplatense words. "sos" is only a verb in lowercase.
VOSEO = re.compile(
    r"\b(vos|sos|buscás|podés|tenés|querés|sabés|hacés|decís|ponés|venís|"
    r"hacé|mirá|ingresá|completá|revisá|elegí|escribí|agregá|subí|seleccioná|probá|"
    r"fijate|andá|pasá|esperá|intentá|dejá|cargá|confirmá|verificá|registrá|publicá|"
    r"enviá|mandá|usá|tené|apretá|tocá|bajá|descargá|compartí|copiá|pegá|guardá|editá|"
    r"borrá|eliminá|contanos|decime|ayudanos|escribinos|sumate|unite|"
    r"tenes|queres|podes|acá|che|pibe|laburo)\b"
)


def test_no_voseo_in_visible_texts() -> None:
    found = []
    for path in ROOT.rglob("*"):
        if path.suffix not in SUFFIXES or "static/vendor" in path.as_posix():
            continue
        for number, line in enumerate(path.read_text().splitlines(), 1):
            if line.lstrip().startswith(("#", "//")):
                continue
            for match in VOSEO.finditer(line):
                if match.group() == "sos" and "sos-" in line[match.start() :][:5]:
                    continue  # css/file names such as sos-animales.css
                found.append(f"{path.relative_to(ROOT)}:{number}: {match.group()}")
    assert not found, "\n".join(found)
