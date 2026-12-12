"""Read-only diagnostics for one Cyberpunk installation and its mod files."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
import hashlib
import os
from pathlib import Path
import re
import struct

import game_runtime


# Известные фреймворки (загрузчики), которые требуют другие моды CP2077.
# mod_id подтверждены через v2 GraphQL (поиск по точному имени), detect —
# файл/папка в установленной игре.
KNOWN_FRAMEWORKS = [
    {"key": "cet", "name": "Cyber Engine Tweaks", "mod_id": 107,
     "match": ["cyber engine tweaks", "cet"],
     "detect": ["bin/x64/plugins/cyber_engine_tweaks.asi"]},
    {"key": "red4ext", "name": "RED4ext", "mod_id": 2380,
     "match": ["red4ext"], "detect": ["red4ext/RED4ext.dll"]},
    {"key": "redscript", "name": "redscript", "mod_id": 1511,
     "match": ["redscript"],
     "detect": ["red4ext/plugins/redscript.dll", "engine/tools/scc.exe"]},
    {"key": "archivexl", "name": "ArchiveXL", "mod_id": 4198,
     "match": ["archivexl"], "detect": ["red4ext/plugins/ArchiveXL.dll"]},
    {"key": "tweakxl", "name": "TweakXL", "mod_id": 4197,
     "match": ["tweakxl"], "detect": ["red4ext/plugins/TweakXL.dll"]},
    {"key": "codeware", "name": "Codeware", "mod_id": 7780,
     "match": ["codeware"], "detect": ["red4ext/plugins/Codeware.dll"]},
    {"key": "inputloader", "name": "Input Loader", "mod_id": 4575,
     "match": ["input loader", "inputloader"],
     "detect": ["red4ext/plugins/InputLoader.dll"]},
    {"key": "modsettings", "name": "Mod Settings", "mod_id": 4885,
     "match": ["mod settings"], "detect": ["red4ext/plugins/ModSettings.dll"]},
    {"key": "nativesettings", "name": "Native Settings UI", "mod_id": 3518,
     "match": ["native settings ui", "nativesettings"],
     "detect": ["bin/x64/plugins/cyber_engine_tweaks/mods/nativeSettings/init.lua",
                "red4ext/plugins/NativeSettings.dll"]},
]


def detect_frameworks(game_dir):
    """Какие загрузчики уже стоят в игре: {key: bool} (+ 'redmod').
    Файлы бывают и на верхнем уровне red4ext/plugins (red4ext/RED4ext.dll),
    и в подпапке (red4ext/plugins/ArchiveXL/ArchiveXL.dll) — проверяем оба."""
    res = {}
    for fw in KNOWN_FRAMEWORKS:
        ok = bool(game_dir)
        if ok:
            for p in fw["detect"]:
                if os.path.isfile(os.path.join(game_dir, *p.split("/"))):
                    break
                head, tail = p.rsplit("/", 1)
                if os.path.isfile(os.path.join(game_dir, *head.split("/"),
                                               tail.rsplit(".", 1)[0], tail)):
                    break
            else:
                ok = False
        res[fw["key"]] = ok
    if res.get("cet"):
        res["cet"] = os.path.isfile(os.path.join(game_dir, game_runtime.CET_LOADER))
    res["redmod"] = bool(game_dir) and (Path(game_dir) / game_runtime.REDMOD_EXE).is_file()
    return res


def path_key(path):
    return os.path.normcase(os.path.realpath(path))


def is_child(root, path):
    root, path = path_key(root), path_key(path)
    try:
        return path != root and os.path.commonpath((root, path)) == root
    except ValueError:
        return False


def file_hash(path, cancel=None):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(128 * 1024), b""):
            if cancel and cancel.is_set():
                return None
            digest.update(chunk)
    return digest.hexdigest()


def entry_in_game(entry, game_dir):
    if not game_dir:
        return False
    if entry.get("game_dir"):
        return path_key(entry["game_dir"]) == path_key(game_dir)
    paths = entry.get("files", [])
    return bool(paths) and all(is_child(game_dir, path) for path in paths)


@dataclass(frozen=True)
class Finding:
    level: str
    title: str
    detail: str


@dataclass
class Report:
    version: str
    directory: str
    tracked: int
    findings: list[Finding]
    external_files: int


def archive_keys(path, remaining):
    """Read only the RDAR v12 index. Never decompress game resources."""
    with path.open("rb") as stream:
        length = os.fstat(stream.fileno()).st_size
        header = stream.read(20)
        if len(header) != 20:
            raise ValueError("Неполный заголовок")
        magic, version, offset, size = struct.unpack("<4sIQI", header)
        if magic != b"RDAR" or version != 12:
            raise ValueError("Неизвестный формат архива")
        if offset < 40 or size < 28 or offset + size > length:
            raise ValueError("Таблица файлов выходит за границы архива")
        stream.seek(offset)
        table, _, _, count, segments, dependencies = struct.unpack("<IIQIII", stream.read(28))
        if table != 8 or 28 + 56 * count + 16 * segments + 8 * dependencies > size:
            raise ValueError("Повреждена таблица файлов")
        if count > remaining:
            raise ValueError("Достигнут предел проверки ресурсов за один проход")
        # NameHash64 identifies a resource across archives, regardless of archive name.
        records = stream.read(count * 56)
        if len(records) != count * 56:
            raise ValueError("Неполный индекс архива")
        return {item[0] for item in struct.iter_unpack("<Q48x", records)}


def _archive_findings(root, archives, owners, cancel):
    # Group hashes shared by the same set of archives. Avoid quadratic output
    # when dozens of packages override one common resource.
    first_seen = {}
    shared = {}
    remaining = 1_000_000
    checked = 0
    for path in archives:
        if cancel and cancel.is_set():
            return
        try:
            keys = archive_keys(path, remaining)
        except (OSError, ValueError, struct.error) as error:
            yield Finding("warn", f"Архив пропущен · {path.name}",
                          f"{error}. Проверьте исходный архив. Путь — {path.relative_to(root)}")
            continue
        remaining -= len(keys)
        checked += 1
        for key in keys:
            first = first_seen.setdefault(key, path)
            if first != path:
                shared.setdefault(key, [first]).append(path)

    def describe(path):
        name = ", ".join(owners.get(path_key(path), [])) or "вне CyberMod"
        return f"{path.relative_to(root)} ({name})"

    overlaps = defaultdict(int)
    for paths in shared.values():
        overlaps[tuple(paths)] += 1
    for paths, count in overlaps.items():
        yield Finding("warn", f"Пересечение архивов · общих ресурсов {count}",
                      "\n".join(map(describe, paths)) +
                      "\nПроверьте приоритет и патчи совместимости у авторов. "
                      "Совпадение может быть намеренным.")
    if checked:
        yield Finding("info", f"Прочитано архивов · {checked}",
                      f"Уникальных ресурсов — {len(first_seen):,}. Сопоставлены идентификаторы из таблиц .archive.")


def _loaded_scripts(root, launched_at):
    """A dated, explicit CET load message is evidence for that run only."""
    log = root / game_runtime.CET_DIR / "scripting.log"
    loaded = {}
    try:
        with log.open("rb") as stream:
            stream.seek(max(0, os.fstat(stream.fileno()).st_size - 512 * 1024))
            lines = stream.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return loaded
    for line in lines:
        match = re.match(r"^\[(.{19}) UTC([+-]\d\d:\d\d)\] \[\d+\] Mod (.+?) loaded! \('(.+)'\)$", line)
        if not match:
            continue
        try:
            stamp = datetime.fromisoformat(match[1] + match[2])
            if launched_at and stamp.timestamp() + 1 < launched_at:
                continue
            # Log text is untrusted. Compare names lexically, never open its paths.
            loaded[os.path.normcase(os.path.normpath(match[4]))] = stamp
        except ValueError:
            continue
    return loaded


def _dependency_findings(entries, available, loaders, root):
    frameworks = {fw["mod_id"]: fw["key"] for fw in KNOWN_FRAMEWORKS}

    def satisfied(option):
        mid = option["mod_id"]
        fid = option.get("file_id")
        if mid in frameworks and not loaders.get(frameworks[mid]):
            return False
        if not fid:
            return mid in available or mid in frameworks
        if mid == 107 and option.get("version"):
            release = game_runtime.cet_release_for_game(root)
            if release and str(option["version"]).lstrip("vV") == release.version:
                return game_runtime.cet_matches_release(root, release)
        return fid in available.get(mid, ())

    for entry in entries:
        for requirement in entry.get("requirements") or []:
            name = requirement.get("name") or "требование Nexus"
            title = f"{entry.get('name', 'Мод')} → {name}"
            if requirement.get("kind") == "dlc" and "phantom liberty" in name.casefold():
                if not (root / "archive/pc/ep1").is_dir():
                    yield Finding("warn", title, "Папка дополнения не найдена. Проверьте установку DLC.")
                continue
            options = requirement.get("alternatives")
            if not options:
                yield Finding("info", title, "Проверьте это требование вручную на странице автора.")
            elif not any(satisfied(option) for option in options):
                exact = any(option.get("file_id") for option in options)
                detail = "Не найден подходящий файл зависимости" if exact else "Зависимость не обнаружена"
                yield Finding("warn", title, detail + ". Сверьте версию на Nexus и установите совместимый вариант.")


def _tracked_files(root, entries, version, owners, available, cancel):
    for entry in entries:
        name = str(entry.get("name") or "Мод без названия")
        files = entry.get("files", [])
        hashes = entry.get("file_hashes") or {}
        checked = 0
        complete = bool(files)
        if not files:
            yield Finding("error", name, "В записи нет файлов. Установите мод заново.")
        previous = entry.get("game_version")
        if previous and version and previous != version:
            yield Finding("warn", name, f"Мод добавлен для игры {previous}. Проверьте поддержку версии {version} у автора.")
        for filename in files:
            if cancel and cancel.is_set():
                return
            if not is_child(root, filename):
                complete = False
                yield Finding("error", name, "Путь выходит за пределы выбранной игры. Проверьте запись мода.")
                continue
            path = Path(filename)
            key = path_key(path)
            relative = os.path.relpath(path, root)
            owners[key].append(name)
            if not path.is_file():
                complete = False
                yield Finding("error", f"Нет файла · {name}", f"{relative}\nПереустановите мод в выбранную папку игры.")
                continue
            expected = hashes.get(key)
            if expected:
                try:
                    if file_hash(path, cancel) != expected:
                        yield Finding("warn", f"Файл изменён · {name}",
                                      f"{relative}\nСверьте с оригиналом. Изменение настроек модом тоже меняет контрольную сумму.")
                    else:
                        checked += 1
                except OSError as error:
                    yield Finding("warn", f"Не удалось прочитать · {name}", f"{relative}\n{error}")
        if complete:
            if entry.get("mod_id"):
                available[entry["mod_id"]].add(entry.get("file_id"))
            detail = f"Файлов в игре — {len(files)}. Совпало по SHA-256 — {checked}."
            if entry.get("requirements") is None:
                detail += " Требования Nexus не сохранены."
            yield Finding("info", name, detail)
    for key, names in owners.items():
        if len(names) > 1:
            yield Finding("error", "Общий файл · " + " и ".join(names),
                          f"{os.path.relpath(key, root)}\nПроверьте, какой мод должен владеть файлом, перед обновлением или удалением.")


def _components(root, loaders, owners, launched_at, findings, cancel):
    """Identify loadable paths including installations outside this manager."""
    archives = []
    external = defaultdict(list)
    needs = defaultdict(set)
    plugins = defaultdict(list)
    loaded = _loaded_scripts(root, launched_at)
    cet = root / game_runtime.CET_DIR / "mods"

    def record(path, kind, loader=None):
        if not is_child(root, path):
            return
        label = ", ".join(owners.get(path_key(path), []))
        if not label:
            external[kind].append(os.fspath(path.relative_to(root)))
        if loader and not loaders[loader]:
            needs[loader].add(label or path.name)

    for folder in cet.glob("*"):
        if cancel and cancel.is_set():
            return [], 0
        if not folder.is_dir() or not is_child(root, folder):
            continue
        init = folder / "init.lua"
        if not init.is_file():
            findings.append(Finding("warn", f"CET · {folder.name}",
                                    "Нет init.lua. CET пропускает эту папку. Проверьте вложенность архива или назначение папки."))
            continue
        record(init, "CET", "cet")
        stamp = loaded.get(os.path.normcase(str(folder)))
        if stamp and stamp.timestamp() + 1 >= init.stat().st_mtime:
            findings.append(Finding("info", f"CET загружал {folder.name}", stamp.strftime("По scripting.log от %d.%m.%Y в %H:%M.")))
    for folder, mask, kind, loader in (
        ("archive/pc/mod", "*.archive", "Архивы", None),
        ("archive/pc/mod", "*.xl", "ArchiveXL", "archivexl"),
        ("r6/scripts", "**/*.reds", "redscript", "redscript"),
        ("r6/tweaks", "**/*.yaml", "TweakXL", "tweakxl"),
        ("r6/tweaks", "**/*.yml", "TweakXL", "tweakxl"),
        ("red4ext/plugins", "**/*.dll", "RED4ext", "red4ext"),
        ("mods", "*/info.json", "REDmod", "redmod"),
    ):
        for path in (root / folder).glob(mask):
            if cancel and cancel.is_set():
                return [], 0
            if not path.is_file() or not is_child(root, path):
                continue
            record(path, kind, loader)
            if kind == "Архивы":
                archives.append(path)
            elif kind == "REDmod":
                archives.extend(f for f in (path.parent / "archives").glob("*.archive")
                                if f.is_file() and is_child(root, f))
            elif kind == "RED4ext":
                plugins[path.name.casefold()].append(str(path.relative_to(root)))
    for name, paths in plugins.items():
        if len(paths) > 1:
            findings.append(Finding("warn", f"Одноимённые DLL · {name}", "\n".join(paths) +
                                    "\nПроверьте, нужны ли обе копии плагина."))
    titles = {fw["key"]: fw["name"] for fw in KNOWN_FRAMEWORKS}
    titles["redmod"] = "REDmod"
    for key, names in needs.items():
        findings.append(Finding("error", f"Отсутствует {titles[key]}",
                                "Компоненты, которым нужен загрузчик — " + ", ".join(sorted(names)) +
                                ". Проверьте соответствующий загрузчик в настройках."))
    for kind, paths in external.items():
        findings.append(Finding("info", f"Вне учёта CyberMod · {kind} · {len(paths)}", "\n".join(sorted(paths))))
    return sorted(archives), sum(map(len, external.values()))


def scan(directory, manifest, launched_at=None, cancel=None):
    root = Path(directory).resolve()
    if not (root / game_runtime.GAME_EXE).is_file():
        raise ValueError("В выбранной папке отсутствует bin/x64/Cyberpunk2077.exe.")
    version = game_runtime.game_version(root / game_runtime.GAME_EXE)
    entries = [e for e in manifest if entry_in_game(e, root)]
    loaders = detect_frameworks(root)
    findings = []
    owners = defaultdict(list)
    available = defaultdict(set)
    findings.extend(_tracked_files(root, entries, version, owners, available, cancel))
    if cancel and cancel.is_set():
        return None
    findings.extend(_dependency_findings(entries, available, loaders, root))
    archives, external_files = _components(root, loaders, owners, launched_at, findings, cancel)
    findings.extend(_archive_findings(root, archives, owners, cancel))
    if cancel and cancel.is_set():
        return None
    for status, cet in game_runtime.cet_checks(root, launched_at):
        findings.append(Finding(status, "Cyber Engine Tweaks", cet))
    present = [fw["name"] for fw in KNOWN_FRAMEWORKS if loaders[fw["key"]]]
    if loaders["redmod"]:
        present.append("REDmod")
    findings.append(Finding("info", "Файлы загрузчиков", ", ".join(present) or "Загрузчики не обнаружены."))
    findings.sort(key=lambda finding: ("error", "warn", "info").index(finding.level))
    return Report(version, str(root), len(entries), findings, external_files)
