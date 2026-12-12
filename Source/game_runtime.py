"""Read-only game diagnostics and explicit actions on the selected installation."""

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess


GAME_EXE = Path("bin/x64/Cyberpunk2077.exe")
CET_DIR = Path("bin/x64/plugins/cyber_engine_tweaks")
CET_PLUGIN = Path("bin/x64/plugins/cyber_engine_tweaks.asi")
CET_LOADER = Path("bin/x64/version.dll")
REDMOD_EXE = Path("tools/redmod/bin/redMod.exe")
CET_RELEASES = "https://github.com/maximegmd/CyberEngineTweaks/releases"
CET_HELP = "https://wiki.redmodding.org/cyber-engine-tweaks/getting-started/installing/troubleshooting"


@dataclass(frozen=True)
class CetRelease:
    version: str
    url: str
    archive_sha256: str
    plugin_sha256: str
    loader_sha256: str


# Release metadata from the upstream project. Keep the previously tested release
# pinned for this game patch even when a newer incompatible game patch ships.
CET_RELEASES_BY_GAME = {
    "2.51": CetRelease(
        "1.39.0",
        "https://github.com/maximegmd/CyberEngineTweaks/releases/download/v1.39.0/cet_1_39_0.zip",
        "8b7e7b6c2524c17eb4feddfe7a5af48f76fd153b1a7a2fe7a0aca77cf74e2445",
        "a74c9bc2a06200427ffcfd124a33261ef0b7b51ad7bde6913f231986b7e564a2",
        "67565dd7f899c0e4ee3903b1cc8078ff20ca80b8100497c6ac813392e431d443",
    )
}


def cet_release_for_game(root):
    return CET_RELEASES_BY_GAME.get(game_version(Path(root) / GAME_EXE)) if root else None


def cet_matches_release(root, release):
    try:
        for path, expected in ((CET_PLUGIN, release.plugin_sha256), (CET_LOADER, release.loader_sha256)):
            with (Path(root) / path).open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                    return False
        return True
    except OSError:
        return False


def game_version(executable):
    if os.name != "nt":
        return ""
    version = ctypes.WinDLL("version", use_last_error=True)
    version.GetFileVersionInfoSizeW.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD))
    version.GetFileVersionInfoW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID)
    version.VerQueryValueW.argtypes = (wintypes.LPCVOID, wintypes.LPCWSTR,
                                      ctypes.POINTER(wintypes.LPVOID), ctypes.POINTER(wintypes.UINT))
    size = version.GetFileVersionInfoSizeW(os.fspath(executable), None)
    if not size:
        return ""
    data = ctypes.create_string_buffer(size)
    if not version.GetFileVersionInfoW(os.fspath(executable), 0, size, data):
        return ""
    pointer, length = wintypes.LPVOID(), wintypes.UINT()
    if version.VerQueryValueW(data, r"\VarFileInfo\Translation", ctypes.byref(pointer), ctypes.byref(length)):
        languages = ctypes.cast(pointer, ctypes.POINTER(wintypes.WORD))
        translations = [f"{languages[i]:04x}{languages[i+1]:04x}" for i in range(0, length.value // 2 - 1, 2)]
    else:
        translations = ["040904b0", "040904e4"]
    for translation in translations:
        path = rf"\StringFileInfo\{translation}\ProductVersion"
        if version.VerQueryValueW(data, path, ctypes.byref(pointer), ctypes.byref(length)) and length.value:
            return ctypes.wstring_at(pointer).strip()
    return ""


def cet_binding(root):
    path = Path(root) / CET_DIR / "bindings.json"
    try:
        with path.open(encoding="utf-8-sig") as stream:
            bindings = json.load(stream)
        cet = bindings.get("cet", {})
        overlay = cet.get("overlay_key", cet.get("overlay"))
        return overlay if overlay else None
    except (OSError, ValueError, AttributeError):
        return None


def inspect_cet(root, launched_at=None):
    return "\n".join(message for _, message in cet_checks(root, launched_at))


def cet_checks(root, launched_at=None):
    root = Path(root)
    release = cet_release_for_game(root)
    if (release and (root / CET_PLUGIN).is_file() and (root / CET_LOADER).is_file()
            and not cet_matches_release(root, release)):
        yield "warn", (f"Обнаружена другая сборка CET. Для этой версии игры проверен CET {release.version}. "
                       "Установить его можно из настроек.")
    yield cet_status(root, launched_at)


def cet_status(root, launched_at=None):
    root = Path(root)
    if not (root / CET_PLUGIN).is_file() or not (root / CET_LOADER).is_file():
        if (root / CET_DIR).is_dir() or (root / CET_PLUGIN).exists():
            return "warn", "CET установлен частично. Проверьте cyber_engine_tweaks.asi и version.dll в bin/x64."
        return "info", "CET отсутствует. Установите совместимый релиз, если выбранному моду нужен CET."
    log = root / CET_DIR / "cyber_engine_tweaks.log"
    try:
        modified = log.stat().st_mtime
        with log.open("rb") as stream:
            stream.seek(max(0, log.stat().st_size - 65536))
            text = stream.read().decode("utf-8", errors="replace")
    except OSError:
        return "info", "Файлы CET на месте. Журнала запуска пока нет. Запустите игру и обновите диагностику."
    if launched_at and modified < launched_at:
        return "warn", "После последнего запуска игры CET не обновил журнал. Проверьте совместимость CET с версией игры."
    start = text.rfind("Cyber Engine Tweaks is starting")
    current = text[start:] if start >= 0 else text
    versions = re.findall(r"CET version\s+(v?[\d.]+)", current, re.I)
    title = "CET " + versions[-1] if versions else "CET"
    if re.search(r"unsupported game version|unknown game version|does not support|not supported", current, re.I):
        return "error", title + " сообщил о несовместимости. Установите релиз для вашей версии Cyberpunk."
    if "OnTick hook complete" not in current and "D3D12 hook complete" not in current:
        return "warn", title + " записал журнал. Инициализация пока не подтверждена."
    stamp = datetime.fromtimestamp(modified).strftime("%d.%m.%Y %H:%M")
    if cet_binding(root):
        return "info", f"По журналу от {stamp} запускался {title}. Привязка оверлея сохранена."
    return "warn", f"По журналу от {stamp} запускался {title}. При следующем запуске CET назначьте клавишу оверлея."


def reset_cet_binding(root):
    path = Path(root) / CET_DIR / "bindings.json"
    if not path.is_file():
        return None
    backup = path.with_name(f"bindings.cybermod-{datetime.now():%Y%m%d-%H%M%S-%f}.json")
    path.rename(backup)
    return backup


def has_redmod_packages(root):
    folder = Path(root) / "mods"
    return folder.is_dir() and any(folder.glob("*/info.json"))


def deploy_redmod(root):
    root = Path(root)
    executable = root / REDMOD_EXE
    if not executable.is_file():
        raise RuntimeError("Найден REDmod-пакет. Сначала установите официальный бесплатный DLC REDmod.")
    result = subprocess.run([os.fspath(executable), "deploy", f"-root={root}"], cwd=root,
                            capture_output=True, text=True, errors="replace", timeout=300,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        tail = (result.stderr or result.stdout).strip().splitlines()[-4:]
        raise RuntimeError(f"REDmod завершился с кодом {result.returncode}: {' '.join(tail)}")
