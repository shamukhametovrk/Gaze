"""Check the two directions of the developer documentation registers."""
import re
from pathlib import Path

from hooks.srs import render


ROOT = Path(__file__).resolve().parents[1] / "docs" / "requirements"


def definitions(paths, pages):
    entries = {}
    for path in paths:
        text = pages[path.name] if path.name in pages else path.read_text(encoding="utf-8")
        for line in text.splitlines():
            match = re.match(r"^#+ ((?:UC-W?|[FDIQ]R-)\d+) — (.+?) \{#([^}]+)\}$", line)
            if not match:
                assert not re.match(r"^(?:#+ |\*\*)(?:UC-W?|[FDIQ]R-)\d+ — ", line), line
                continue
            code, title, anchor = match.groups()
            assert anchor == code.lower()
            assert code not in entries, code
            entries[code] = (title, f"{path.relative_to(ROOT).as_posix()}#{anchor}")
    return entries


def register(text, primary, related):
    seen = set()
    edges = set()
    for line in text.splitlines():
        if not line.startswith("| ["):
            continue
        _, link, title, *status, refs, _ = [cell.strip() for cell in line.split("|")]
        code, url = re.fullmatch(r"\[([^]]+)\]\(([^)]+)\)", link).groups()
        assert code not in seen, code
        seen.add(code)
        assert primary[code] == (title, url)
        for ref in refs.split(", "):
            key, target = re.fullmatch(r"\[([^]]+)\]\(([^)]+)\)", ref).groups()
            assert related[key][1] == target
            assert (code, key) not in edges
            edges.add((code, key))
    assert seen == set(primary)
    return edges


def test_developer_registers_match_spec_and_each_other():
    pages = render()
    requirements = definitions([ROOT / "srs.md"], pages)
    scenarios = definitions((ROOT / "use_cases").glob("*.md"), pages)
    expected = {f"FR-{i:03}" for i in range(1, 116) if i not in (7, 11, 75)}
    assert "FR-011" not in requirements
    for prefix, total in (("DR", 16), ("IR", 14), ("QR", 6)):
        expected.update(f"{prefix}-{i:03}" for i in range(1, total + 1))
    expected.remove("DR-015")
    assert "DR-015" not in requirements
    assert expected <= requirements.keys()
    for field in ("Источник", "Статус реализации", "Связанные тесты", "Код"):
        assert pages["srs.md"].count(f"| {field} |") == len(requirements)
    for field in ("Описание", "Критерии приёмки"):
        assert pages["srs.md"].count(f"**{field}**") == len(requirements)
    forward = register(pages["registry.md"], requirements, scenarios)
    reverse = register(pages["scenarios.md"], scenarios, requirements)
    assert forward == {(req, uc) for uc, req in reverse}
