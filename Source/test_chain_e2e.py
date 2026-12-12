# -*- coding: utf-8 -*-
"""E2E-тест цепочки установки CyberMod: кнопка → страницы → клики (симуляция
nxm) → скачивание с локального HTTP-сервера → установка → манифест.

Запуск:  python test_chain_e2e.py
Откроет настоящее окно tkinter на ~20 секунд и симулирует весь процесс.
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse
from zipfile import ZipFile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import main as m  # noqa: E402

TMP = tempfile.mkdtemp(prefix="cybermod_e2e_")
GAME_DIR = os.path.join(TMP, "game")
os.makedirs(GAME_DIR, exist_ok=True)

# --- подменяем пути конфига/манифеста, чтобы не трогать реальные -----------
m.CONFIG_DIR = TMP
m.CONFIG_PATH = os.path.join(TMP, "config.json")
m.MANIFEST_PATH = os.path.join(TMP, "installed.json")
m.LOG_TXT = os.path.join(TMP, "log.txt")

# --- фейковый «Nexus»: payload.zip + ловушка nxm ---------------------------
PORT = {"v": 0}
OPENED = []          # «открытые» страницы (webbrowser.open)
CLICKED = []         # симуляция кликов на сайте

def make_zip(name, files):
    p = os.path.join(TMP, name)
    with ZipFile(p, "w") as z:
        for path, content in files.items():
            z.writestr(path, content)
    return p

# CET-подобный: правильная структура внутри архива
Z_CET = make_zip("cet.zip", {
    "bin/x64/plugins/cyber_engine_tweaks/core/scripts.lua": "cet core",
    "bin/x64/plugins/cyber_engine_tweaks.asi": "test plugin",
    "bin/x64/version.dll": "proxy",
})
# обычный мод: файл «россыпью»
Z_MOD = make_zip("mod.zip", {
    "CoolGun.archive": "archive data",
    "CoolGun/tweaks.toml": "tweak",
})
Z_PREMIUM = make_zip("premium.zip", {
    "PremiumGun.archive": "premium archive data",
})
Z_SELECTED = make_zip("selected.zip", {"SelectedGameMod.archive": "selected mod content"})
Z_DEPENDENCY = make_zip("dependency.zip", {"r6/scripts/Dependency.reds": "dependency content"})
Z_BASE_DEPENDENCY = make_zip("base.zip", {"archive/pc/mod/BaseDependency.archive": "base requirement"})
Z_MANUAL = make_zip("manual.zip", {"archive/pc/mod/ManualMod.archive": "manual content"})

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body=b"ok"):
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        p = urlparse(self.path).path
        if p == "/ping":
            return self._send(200, b"pong")
        if p.startswith("/nxm"):        # «сайт» передал ссылку в программу
            return self._send(200)
        if p == "/cet.zip":
            data = open(Z_CET, "rb").read()
        elif p == "/mod.zip":
            data = open(Z_MOD, "rb").read()
        elif p == "/premium.zip":
            data = open(Z_PREMIUM, "rb").read()
        elif p == "/selected.zip":
            data = open(Z_SELECTED, "rb").read()
        elif p == "/dependency.zip":
            data = open(Z_DEPENDENCY, "rb").read()
        elif p == "/base.zip":
            data = open(Z_BASE_DEPENDENCY, "rb").read()
        else:
            return self._send(404, b"no")
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

srv = HTTPServer(("127.0.0.1", 0), Handler)
PORT["v"] = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()

# --- фейковый API: без сети, ссылка на локальный сервер --------------------
class FakeAPI(m.NexusAPI):
    @staticmethod
    def validate(entry):          # «ключи» всегда валидны, без сети
        entry["valid"] = True
        entry["user_id"] = "1"
        entry["user_name"] = "tester"
        return entry

    def categories(self):
        return {}

    def mod_files(self, mod_id):
        return {"files": [{"file_id": 111 + mod_id % 7, "category_id": 1,
                           "uploaded_timestamp": 5,
                           "file_name": "payload.zip", "size": 4096}]}

    def mod_requirements(self, mod_id):
        return {
            1200: [{"mod_id": 1199, "name": "Base Dependency"}],
            1201: [{"mod_id": 1200, "name": "Selected Dependency"}],
            1202: [{"mod_id": 1200, "name": "Selected Dependency"}],
        }.get(mod_id, [])

    def file_requirements(self, file_id):
        return []

    def download_link(self, mod_id, file_id, nxm=None, entry=None):
        if entry is None and nxm is None:
            raise RuntimeError("HTTP 403: premium only")   # как у бесплатных
        name = {107: "cet", 999: "premium", 1199: "base", 1200: "dependency", 1201: "selected"}.get(mod_id, "mod")
        return "http://127.0.0.1:%d/%s.zip" % (PORT["v"], name)

m.ISOLATED_PROFILE = True
os.makedirs(os.path.join(GAME_DIR, "bin", "x64"), exist_ok=True)
open(os.path.join(GAME_DIR, "bin", "x64", m.GAME_EXE), "wb").close()
m.open_nexus_page = lambda url, *a, **k: OPENED.append(url)   # без реального браузера
m.messagebox.showinfo = lambda *a, **k: None

install = m.install_extracted


def install_in_fixture(src, target, *args, **kwargs):
    if os.path.realpath(target) != os.path.realpath(GAME_DIR):
        raise AssertionError("Установка за пределами временной папки")
    return install(src, target, *args, **kwargs)


m.install_extracted = install_in_fixture

failures = []

def check(name, cond, info=""):
    print(("OK  " if cond else "FAIL") + " " + name + (" | " + info if info else ""))
    if not cond:
        failures.append(name)

# --- запускаем настоящее приложение ---------------------------------------
root = m.Tk()
# Инициализация GUI не должна искать настоящую игру, менять ассоциацию
# nxm или запрашивать каталог с тестовыми настройками.
with patch.object(m.App, "_bg_boot"), patch.object(m.App, "refresh_all"):
    app = m.App(root)
# фейковый бесплатный ключ (как у юзера после вставки в «Ключи API…»)
app.cfg["api_keys"] = [{"key": "FAKEKEY123", "valid": True, "user_id": "1",
                        "user_name": "tester", "is_premium": False}]
app.api = FakeAPI(app.cfg["api_keys"])
app.cfg["game_dir"] = GAME_DIR
app.cfg["one_click"] = True

PLAN = [
    {"mod_id": 107, "name": "Cyber Engine Tweaks", "main": True, "kind": "загрузчик"},
    {"mod_id": 2380, "name": "RED4ext", "main": True, "kind": "загрузчик"},
]
app.cfg["nxm_token"] = "test-profile-token"
listener = m.start_nxm_listener(0, app.nxm_q.append, app.cfg["nxm_token"])
assert listener
app.cfg["nxm_port"] = listener.server_port
m.save_config(app.cfg)
app._begin_install(app._run_chain_ui, PLAN, "✅ готово")

# накачка UI-очереди + симуляция кликов пользователя на «сайте»
end = time.time() + 60
simulated = set()
while app.active_install and time.time() < end:
    root.update()
    time.sleep(0.05)
    # как только программа «открыла» страницы — пользователь кликает по ним
    for url in OPENED:
        if url not in simulated:
            simulated.add(url)
            CLICKED.append(url)
            mid = int(url.split("mods/")[1].split("?")[0])
            fid = int(url.split("file_id=")[1].split("&")[0])
            # nxm-ссылка прилетает в приложение (как от nxm:// обработчика)
            link = "nxm://cyberpunk2077/mods/%s/files/%s?key=K&expires=9&user_id=1" % (mid, fid)
            check("Возврат через обработчик nxm", m.forward_nxm_url(link, retries=1))
            if mid == 2380:
                check("Следующая страница открылась после установки CET", bool(m.load_manifest()))
    # клики с разбросом по времени — как живой юзер
    if len(OPENED) > len(CLICKED) - 2:
        time.sleep(0.3)

# --- проверки free-пути (до премиум-блока!) --------------------------------
check("Очередь закончилась", not app.active_install)
check("страниц открыты", len(OPENED) == 2, str(OPENED))
check("клики симулированы", len(CLICKED) == 2)
man1 = json.load(open(m.MANIFEST_PATH, encoding="utf-8")) \
    if os.path.isfile(m.MANIFEST_PATH) else []
names = sorted(e["name"] for e in man1)
check("манифест: 2 записи", len(man1) == 2, str(names))
check("манифест: имена", names == ["Cyber Engine Tweaks", "RED4ext"], str(names))
check("манифест: mod_id", {e["mod_id"] for e in man1} == {107, 2380})

# --- премиум-путь: ноль страниц, всё ставится само -------------------------
app.cfg["api_keys"][0]["is_premium"] = True
OPENED.clear()
PLAN2 = [{"mod_id": 999, "name": "PremiumMod", "main": True, "kind": "мод"}]
t2 = threading.Thread(target=lambda: app._run_chain_ui(PLAN2, "ok2"), daemon=True)
t2.start()
end2 = time.time() + 30
while t2.is_alive() and time.time() < end2:
    root.update()
    time.sleep(0.05)
t2.join(timeout=5)
check("premium: браузер не открывался", len(OPENED) == 0, str(OPENED))
man = json.load(open(m.MANIFEST_PATH, encoding="utf-8")) \
    if os.path.isfile(m.MANIFEST_PATH) else []
check("premium: мод в манифесте", any(e["name"] == "PremiumMod" for e in man),
      str([e["name"] for e in man]))
check("premium: файл в игре",
      any(p.endswith("PremiumGun.archive") for e in man if e["name"] == "PremiumMod"
          for p in e["files"]))

# A transfer failure must leave only the failed item eligible for retry.
app.cfg["api_keys"][0]["is_premium"] = False
OPENED.clear()
retry_plan = [{"mod_id": 2380, "name": "RED4ext", "kind": "загрузчик"}]
link = "nxm://cyberpunk2077/mods/2380/files/111?key=K&expires=9&user_id=1"


def finish_with_callback():
    end = time.monotonic() + 15
    while app.active_install and time.monotonic() < end:
        root.update()
        if OPENED and app.waiting_for:
            OPENED.clear()
            m.forward_nxm_url(link, retries=1)
        time.sleep(0.02)
    check("Завершена попытка установки", not app.active_install)


with patch.object(app, "_grab_and_install", side_effect=m.InstallError("test download interrupted")):
    app._begin_install(app._run_chain_ui, retry_plan, "ok")
    finish_with_callback()
check("Ошибка доступна для повтора", app.retry_plan == retry_plan)
app.retry_btn.invoke()
finish_with_callback()
check("Повтор той же ссылки успешен", not app.retry_plan and "✅" in app._chain_tree.set("2380", "state"))

# The primary item reaches the manifest through the catalog and the free browser route.
OPENED.clear()
app.cfg["one_click"] = True
app._selected_row = lambda: {"id": 1201, "name": "Selected Mod"}
app._install_selected()
confirmed = []
end = time.monotonic() + 15
while app.active_install and time.monotonic() < end:
    root.update()
    if OPENED and app.waiting_for:
        url = OPENED.pop(0)
        mid = int(url.split("mods/")[1].split("?")[0])
        fid = int(url.split("file_id=")[1].split("&")[0])
        confirmed.append(mid)
        m.forward_nxm_url(f"nxm://cyberpunk2077/mods/{mid}/files/{fid}?key=K&user_id=1", retries=1)
    time.sleep(0.02)
check("Каталог запросил вложенную зависимость, зависимость и сам мод", confirmed == [1199, 1200, 1201], str(confirmed))
check("Выбранный мод отмечен отдельно от зависимости", "✅" in app._chain_tree.set("1201", "state"))
check("Файл выбранного мода реально установлен", os.path.isfile(
    os.path.join(GAME_DIR, "archive", "pc", "mod", "SelectedGameMod.archive")))
check("Файл зависимости реально установлен", os.path.isfile(
    os.path.join(GAME_DIR, "r6", "scripts", "Dependency.reds")))
def recorded_dependencies(mid):
    entry = next(e for e in m.load_manifest() if e.get("mod_id") == mid)
    return [option["mod_id"] for req in entry.get("requirements") or [] for option in req.get("alternatives", [])]

check("Требования установленных модов сохранены по уровням",
      recorded_dependencies(1201) == [1200] and recorded_dependencies(1200) == [1199])

# Offline manual installation and Nexus-linked import use the archive picked in the tab.
OPENED.clear()
app._open_manual_install()
check("Открывается отдельная вкладка ручной установки", app.nb.select() == str(app.manual_tab))
with patch.object(m.filedialog, "askopenfilename", return_value=Z_MANUAL), patch.object(
    app.api, "mod_requirements", side_effect=AssertionError("Offline archive accessed Nexus"),
):
    app._choose_manual_archive()
    app._start_manual_install()
    end = time.monotonic() + 10
    while app.active_install and time.monotonic() < end:
        root.update()
        time.sleep(0.02)
check("Ручной архив установлен без Nexus", not app.retry_plan and "✅" in app._chain_tree.set("local", "state"))
check("Локальный файл попал в игру", os.path.isfile(
    os.path.join(GAME_DIR, "archive", "pc", "mod", "ManualMod.archive")))

with patch.object(m.filedialog, "askopenfilename", return_value=Z_MANUAL), patch.object(
    app.api, "mod_requirements", wraps=app.api.mod_requirements,
) as requirements_call:
    app._choose_manual_archive()
    app.manual_nexus_link.set("https://www.nexusmods.com/cyberpunk2077/mods/1202?tab=files&file_id=997")
    app._start_manual_install()
    end = time.monotonic() + 10
    while app.active_install and time.monotonic() < end:
        root.update()
        time.sleep(0.02)
    check("Связанный архив запросил требования указанного мода", requirements_call.call_args_list[0].args == (1202,))
check("Связанный архив использует уже установленные зависимости", not OPENED and not app.retry_plan)
check("Требование уже установленной зависимости сохранено", recorded_dependencies(1202) == [1200])
check("Связанный архив сохранил точный ID файла", any(
    e.get("mod_id") == 1202 and e.get("file_id") == 997 and any(path.endswith("ManualMod.archive") for path in e["files"])
    for e in m.load_manifest()))
check("Локальная запись связалась с Nexus без дублирования", sum(e.get("local_id") == "archive:manual"
      for e in m.load_manifest()) == 1)

# A failed prerequisite skips only dependent items, preserving the retry group.
app.cfg["api_keys"][0]["is_premium"] = True
calls = []

def interrupted_dependency(mod_id, *args, **kwargs):
    calls.append(mod_id)
    if mod_id == 1610:
        raise m.InstallError("Fixture transfer failed")
    return 1

blocked_plan = [
    {"mod_id": 1610, "name": "Базовый мод"},
    {"mod_id": 1611, "name": "Зависимый мод", "requires": (1610,)},
    {"mod_id": 1612, "name": "Независимый мод"},
]
with patch.object(app, "_grab_and_install", side_effect=interrupted_dependency):
    app._begin_install(app._run_chain_ui, blocked_plan, "ok")
    end = time.monotonic() + 10
    while app.active_install and time.monotonic() < end:
        root.update()
        time.sleep(0.02)
check("Сбой пропустил только зависимую ветку", calls == [1610, 1612], str(calls))
check("Повтор содержит базовый и зависимый моды", [item["mod_id"] for item in app.retry_plan] == [1610, 1611])

app.cfg["nxm_token"] = "foreign-profile"
m.save_config(app.cfg)
check("Обработчик отклоняет чужой профиль", not m.instance_alive())
listener.shutdown()
listener.server_close()
root.destroy()

# файлы реально в папке игры
cet_ok = os.path.isfile(os.path.join(GAME_DIR, "bin", "x64", "version.dll")) and \
         os.path.isdir(os.path.join(GAME_DIR, "bin", "x64", "plugins", "cyber_engine_tweaks"))
mod_ok = os.path.isfile(os.path.join(GAME_DIR, "archive", "pc", "mod", "CoolGun.archive")) and \
         os.path.isfile(os.path.join(GAME_DIR, "r6", "tweaks", "tweaks.toml"))
check("CET файлы в игре", cet_ok)
check("мод файлы в игре", mod_ok)

det = m.detect_frameworks(GAME_DIR)
check("CET детектится как установленный", det["cet"] is True)
plan_after = m.loaders_plan(det, set())
check("CET выпал из плана загрузчиков", all(p["mod_id"] != 107 for p in plan_after))

# повторный прогон: установленное не должно перекачиваться (файлы resolv-атся,
# но ставится только то, что в плане — здесь план задан вручную)
check("врем. папки подчищены",
      not [d for d in os.listdir(TMP) if d.startswith("cybermod_")])

archive_dir = Path(GAME_DIR) / "archive" / "pc" / "mod"
shared = archive_dir / "shared.archive"
shared.write_bytes(b"original")
first_pkg, second_pkg = Path(TMP) / "first", Path(TMP) / "second"
first_pkg.mkdir()
second_pkg.mkdir()
(first_pkg / "shared.archive").write_bytes(b"first")
(second_pkg / "shared.archive").write_bytes(b"second")
install_in_fixture(first_pkg, GAME_DIR, "First", record={"name": "First", "mod_id": 12345})
(first_pkg / "shared.archive").write_bytes(b"updated")
install_in_fixture(first_pkg, GAME_DIR, "First", record={"name": "First", "mod_id": 12345})
check("обновление того же мода допустимо", shared.read_bytes() == b"updated")
(second_pkg / "add-before-conflict.archive").write_bytes(b"second")
try:
    install_in_fixture(second_pkg, GAME_DIR, "Second", record={"name": "Second", "mod_id": 54321})
except m.InstallError:
    check("конфликт проверен до записи", shared.read_bytes() == b"updated" and
          not (archive_dir / "add-before-conflict.archive").exists())
else:
    check("конфликт проверен до записи", False)
first_entry = next(e for e in m.load_manifest() if e["name"] == "First")
shared.write_bytes(b"external edit")
try:
    m.uninstall_entry(first_entry, GAME_DIR, save=True)
except m.InstallError:
    check("внешние изменения не удалены", shared.read_bytes() == b"external edit" and
          any(e["name"] == "First" for e in m.load_manifest()))
else:
    check("внешние изменения не удалены", False)
shared.write_bytes(b"updated")
m.uninstall_entry(first_entry, GAME_DIR, save=True)
check("при удалении восстановлен исходный файл", shared.read_bytes() == b"original" and
      all(e["name"] != "First" for e in m.load_manifest()))
with patch.object(m, "save_manifest", side_effect=OSError("test: manifest could not be saved")):
    try:
        install_in_fixture(second_pkg, GAME_DIR, "Second", record={"name": "Second", "mod_id": 54321})
    except OSError:
        check("сбой записи манифеста откатил установку", shared.read_bytes() == b"original" and
              not (archive_dir / "add-before-conflict.archive").exists())
    else:
        check("сбой записи манифеста откатил установку", False)

legacy = str(archive_dir / "shared.archive")
m.save_manifest(m.load_manifest() + [{"name": "Legacy A", "files": [legacy]},
                                     {"name": "Legacy B", "files": [legacy]}])
legacy_entry = next(e for e in m.load_manifest() if e["name"] == "Legacy A")
m.uninstall_entry(legacy_entry, GAME_DIR, save=True)
check("старая общая запись сохранила файл второго мода", shared.exists() and
      any(e["name"] == "Legacy B" for e in m.load_manifest()))

shutil.rmtree(TMP, ignore_errors=True)
print("=" * 50)
if failures:
    print("E2E FAIL:", failures)
    sys.exit(1)
print("E2E OK — цепочка работает от кнопки до файлов в игре")
