import os
from pathlib import Path
import struct
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, patch

import game_runtime as game
import main as m
import mod_health as health


def make_archive(*keys):
    records = b"".join(struct.pack("<Q48x", key) for key in keys)
    size = 28 + len(records)
    return (struct.pack("<4sIQI20x", b"RDAR", 12, 40, size) +
            struct.pack("<IIQIII", 8, size - 8, 0, len(keys), 0, 0) + records)


class HealthTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "game"
        self.src = Path(temp.name) / "unpacked"
        self.src.mkdir()
        self.write(game.GAME_EXE)

    def write(self, filename, data=b"test"):
        path = self.root / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def entry(self, name, *files, **extra):
        return dict(name=name, game_dir=str(self.root), files=list(map(str, files)), **extra)

    def results(self, *entries, launch=None):
        return [item.title for item in health.scan(self.root, entries, launch).findings]

    def test_missing_game_and_cancelled_scan(self):
        with self.assertRaises(ValueError):
            health.scan(self.src, [])
        cancel = threading.Event()
        cancel.set()
        self.assertIsNone(health.scan(self.root, [], cancel=cancel))

    def test_game_scope_missing_modified_and_shared_files(self):
        path = self.write("r6/scripts/main.reds")
        a = self.entry("A", path, self.root / "missing", game_version="2.30",
                       file_hashes={health.path_key(path): health.file_hash(path)})
        b = self.entry("B", path)
        path.write_bytes(b"new")
        original = path.stat().st_mtime_ns
        other = dict(b, game_dir=str(self.src))
        with patch.object(game, "game_version", return_value="2.51"):
            result = health.scan(self.root, [a, b, other])
        self.assertEqual(result.tracked, 2)
        issues = {(item.level, item.title) for item in result.findings}
        self.assertIn(("error", "Общий файл · A и B"), issues)
        self.assertIn(("error", "Нет файла · A"), issues)
        self.assertIn(("warn", "Файл изменён · A"), issues)
        self.assertIn(("warn", "A"), issues)
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), (b"new", original))

    def test_legacy_paths_and_invalid_path_in_game_record(self):
        inside = self.write("r6/scripts/valid.reds")
        outside = self.src / "outside"
        outside.touch()
        legacy = {"files": [str(inside)], "name": "Legacy"}
        wrong = self.entry("Wrong", outside)
        result = health.scan(self.root, [legacy, wrong, {"files": [str(outside)]}])
        self.assertEqual(result.tracked, 2)
        self.assertTrue(any(f.title == "Wrong" and f.level == "error" for f in result.findings))

    def test_exact_alternatives_and_incomplete_dependencies(self):
        req = {"name": "Base", "alternatives": [{"mod_id": 10, "file_id": 6}, {"mod_id": 11, "file_id": 7}]}
        main = self.entry("Main", self.write("main"), requirements=[req])
        path = self.write("base")
        base = self.entry("Patch", path, mod_id=11, file_id=7)
        self.assertNotIn("Main → Base", self.results(main, base))
        self.assertIn("Main → Base", self.results(main, dict(base, file_id=8)))
        path.unlink()
        self.assertIn("Main → Base", self.results(main, base))

    def test_archives_group_shared_resources_even_across_redmod(self):
        a = self.write("archive/pc/mod/a.archive", make_archive(1, 2, 7))
        self.write("archive/pc/mod/b.archive", make_archive(1, 2, 3))
        self.write("mods/Other/info.json", b"{}")
        self.write("mods/Other/archives/c.archive", make_archive(1, 2, 4))
        self.write("archive/pc/mod/d.archive", make_archive(5))
        report = health.scan(self.root, [self.entry("Tracked", a)])
        overlaps = [f for f in report.findings if "Пересечение" in f.title]
        self.assertEqual(len(overlaps), 1)
        self.assertEqual(overlaps[0].level, "warn")
        self.assertIn("ресурсов 2", overlaps[0].title)
        for label in ("Tracked", "a.archive", "b.archive", "c.archive"):
            self.assertIn(label, overlaps[0].detail)
        self.assertNotIn("d.archive", overlaps[0].detail)

    def test_partial_unknown_or_huge_index_is_skipped(self):
        path = self.write("archive/pc/mod/partial.archive", make_archive(1, 2))
        with self.assertRaises(ValueError):
            health.archive_keys(path, 1)
        for data in (b"", b"?DAR" + make_archive()[4:], make_archive(1)[:-1],
                     make_archive()[:56] + struct.pack("<III", 0xffffffff, 0, 0)):
            path.write_bytes(data)
            self.assertIn("Архив пропущен · partial.archive", self.results())

    def test_redmod_nested_framework_and_duplicate_dll(self):
        self.write("mods/Other/info.json", b"{}")
        self.write("red4ext/plugins/ArchiveXL/ArchiveXL.dll")
        self.assertTrue(health.detect_frameworks(self.root)["archivexl"])
        self.write("red4ext/plugins/ArchiveXL.dll")
        self.assertIn("Одноимённые DLL · archivexl.dll", self.results())
        self.assertIn("Отсутствует REDmod", self.results())
        self.write(game.REDMOD_EXE)
        self.assertTrue(health.detect_frameworks(self.root)["redmod"])
        self.assertNotIn("Отсутствует REDmod", self.results())

    def test_cet_load_is_dated_and_invalid_after_change_or_new_launch(self):
        init = self.write(game.CET_DIR / "mods/Test/init.lua")
        self.write(game.CET_DIR / "mods/Empty/README")
        self.write(game.CET_PLUGIN)
        self.assertIn("Отсутствует Cyber Engine Tweaks", self.results())
        self.write(game.CET_LOADER)
        now = int(time.time())
        stamp = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        line = f"[{stamp} UTC+00:00] [42] Mod Test loaded! ('{init.parent}')\n"
        self.write(game.CET_DIR / "scripting.log", line.encode())
        titles = self.results()
        self.assertIn("CET · Empty", titles)
        self.assertIn("Вне учёта CyberMod · CET · 1", titles)
        self.assertIn("CET загружал Test", titles)
        self.assertNotIn("CET загружал Test", self.results(launch=now + 5))
        os.utime(init, (now + 5, now + 5))
        self.assertNotIn("CET загружал Test", self.results())

    def test_different_cet_build_does_not_mask_launch_or_failure(self):
        self.write(game.CET_PLUGIN)
        self.write(game.CET_LOADER)
        self.write(game.CET_DIR / "bindings.json", b'{"cet":{"overlay_key":1}}')
        log = self.write(game.CET_DIR / "cyber_engine_tweaks.log", b"OnTick hook complete")
        with patch.object(game, "game_version", return_value="2.51"):
            result = game.inspect_cet(self.root)
            self.assertIn("другая сборка", result)
            self.assertIn("Привязка оверлея сохранена", result)
            log.write_bytes(b"Cyber Engine Tweaks is starting\nunsupported game version")
            self.assertIn("error", dict(game.cet_checks(self.root)))

    def test_duplicate_destinations_abort_before_first_write(self):
        (self.src / "a").write_bytes(b"A")
        (self.src / "b").write_bytes(b"B")
        with self.assertRaisesRegex(m.InstallError, "один путь"):
            m._install_mod_files(self.src, self.root, [("a", "result"), ("b", "result")], None)
        self.assertFalse((self.root / "result").exists())

    def test_reject_unmanaged_overwrite_leaves_all_files_intact(self):
        target = self.write("archive/pc/mod/old.archive", b"original")
        (self.src / "old.archive").write_bytes(b"different")
        (self.src / "other.archive").write_bytes(b"new")
        confirm = Mock(return_value=False)
        with self.assertRaises(m.InstallAborted):
            m.install_extracted(self.src, self.root, "Demo", confirm_replacements=confirm)
        confirm.assert_called_once_with([os.path.relpath(target, self.root)])
        self.assertEqual(target.read_bytes(), b"original")
        self.assertFalse((target.parent / "other.archive").exists())

    def test_single_init_lua_uses_package_name(self):
        (self.src / "init.lua").write_bytes(b"test")
        m.install_extracted(self.src, self.root, "MyMod")
        self.assertTrue((self.root / game.CET_DIR / "mods/MyMod/init.lua").is_file())


if __name__ == "__main__":
    unittest.main()
