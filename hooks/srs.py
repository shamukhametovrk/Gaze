"""Render the SRS and both indexes from the same CSV during a MkDocs build."""
import csv
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs" / "requirements"
TYPES = {"FR": "Функциональные требования", "DR": "Данные",
         "IR": "Внешние интерфейсы", "QR": "Качество"}
STATUSES = ("Анализ", "Реализовано", "Частично", "Не реализовано", "Требует проверки")
FIELDS = ("ID", "Наименование", "Описание", "Источник", "Критерии приёмки",
          "Статус реализации", "Связанные тесты", "Обоснование", "Код", "Раздел")


def references(value):
    if value == "Нет":
        return value
    links = []
    for entry in value.split("; "):
        path, _, name = entry.partition("::")
        source = ROOT / path
        if not source.is_file() or (name and name not in source.read_text(encoding="utf-8")):
            raise ValueError(f"Ссылка SRS не найдена: {entry}")
        links.append(f"[`{name or path}`](https://github.com/shamukhametovrk/Gaze/blob/main/{path})")
    return ", ".join(links)


def render():
    cases = {}
    groups = defaultdict(list)
    for path in sorted((DOCS / "use_cases").glob("*.md")):
        text = path.read_text(encoding="utf-8")
        group = text.splitlines()[0].removeprefix("# ")
        for key, title, anchor in re.findall(r"^## (UC-W?\d+) — (.+?) \{#([^}]+)\}$", text, re.M):
            if key in cases or anchor != key.lower():
                raise ValueError(f"Некорректный ID сценария: {key}")
            cases[key] = (f"[{key}](use_cases/{path.name}#{anchor})", title)
            groups[group].append(key)

    sections = defaultdict(list)
    reverse = defaultdict(list)
    index = defaultdict(list)
    seen = set()
    with (DOCS / "srs.csv").open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        if tuple(next(reader)) != FIELDS:
            raise ValueError("Неверные столбцы SRS")
        for number, row in enumerate(reader, 2):
            if reader.line_num != number or len(row) != len(FIELDS) or not all(v.strip() for v in row):
                raise ValueError(f"Неверная строка SRS {number}")
            key, title, description, sources, criteria, status, tests, _note, code, section = row
            if key in seen or not re.fullmatch(r"[FDIQ]R-\d{3}", key) or status not in STATUSES:
                raise ValueError(f"Проверьте ID и статус SRS в строке {number}")
            seen.add(key)
            link = f"[{key}](srs.md#{key.lower()})"
            ids = sources.split()
            if len(set(ids)) != len(ids) or not set(ids) <= cases.keys():
                raise ValueError(f"Проверьте источники {key}: {sources}")
            for case in ids:
                reverse[case].append(link)
            links = ", ".join(cases[case][0] for case in ids)
            index[key[:2]].append(f"| {link} | {title} | {status} | {links} |")
            sections[section].append(
                f"#### {key} — {title} {{#{key.lower()}}}\n\n"
                f"**Описание**\n\n{description}\n\n"
                f"**Критерии приёмки**\n\n{criteria[0].upper() + criteria[1:]}\n\n"
                f"| Поле | Значение |\n|---|---|\n"
                f"| Источник | {links} |\n"
                f"| Статус реализации | **{status}** |\n"
                f"| Код | {references(code)} |\n"
                f"| Связанные тесты | {references(tests)} |"
            )

    pages = {name: (DOCS / name).read_text(encoding="utf-8")
             for name in ("srs.md", "registry.md", "scenarios.md")}
    markers = re.findall(r"<!-- srs ([\d.]+) -->", pages["srs.md"])
    if sorted(markers) != sorted(sections):
        raise ValueError("Разделы SRS в CSV и Markdown расходятся")
    for section, cards in sections.items():
        pages["srs.md"] = pages["srs.md"].replace(f"<!-- srs {section} -->", "\n\n".join(cards))

    tables = []
    for prefix, label in TYPES.items():
        tables.append(f"## {prefix} · {label}\n\n| ID | Наименование | Статус | Сценарии |\n"
                      "|---|---|---|---|\n" + "\n".join(index[prefix]))
    pages["registry.md"] = pages["registry.md"].replace("<!-- registry -->", "\n\n".join(tables))

    tables = []
    for group, keys in groups.items():
        rows = [f"| {cases[k][0]} | {cases[k][1]} | {', '.join(reverse[k])} |" for k in keys]
        tables.append(f"## {group}\n\n| ID | Действие | Требования |\n|---|---|---|\n" + "\n".join(rows))
    pages["scenarios.md"] = pages["scenarios.md"].replace("<!-- scenarios -->", "\n\n".join(tables))
    return pages


def on_files(files, **kwargs):
    for name, markdown in render().items():
        files.get_file_from_path(f"requirements/{name}").content_string = markdown
    return files
