import gc
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import main as m


def catalog_row(mod_id, name):
    return m.mod_row_v2({"modId": mod_id, "name": name, "summary": "Тестовое описание"})


class CatalogTests(unittest.TestCase):
    def setUp(self):
        # Release cycles from the previous Tk interpreter on its owning thread
        # before a background worker can trigger Python's garbage collector.
        gc.collect()
        profile = tempfile.TemporaryDirectory()
        self.addCleanup(profile.cleanup)
        base = Path(profile.name)
        paths = patch.multiple(m, CONFIG_DIR=str(base), CONFIG_PATH=str(base / "config.json"),
                               MANIFEST_PATH=str(base / "installed.json"), LOG_TXT=str(base / "log.txt"),
                               ISOLATED_PROFILE=True)
        paths.start()
        self.addCleanup(paths.stop)
        listener = patch.object(m.App, "_bg_boot")
        listener.start()
        self.addCleanup(listener.stop)
        self.root = m.Tk()
        self.root.withdraw()
        self.addCleanup(self.destroy_root)

    def destroy_root(self):
        # Timers can belong to a child (cover or skyline). Let its destroy()
        # unregister the callback exactly once, even during a pending resize.
        for job in self.root.tk.splitlist(self.root.tk.call("after", "info")):
            self.root.tk.call("after", "cancel", job)
        self.root.destroy()
        del self.root
        gc.collect()

    def pump_until(self, predicate):
        deadline = time.monotonic() + 3
        while not predicate() and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.005)
        self.assertTrue(predicate())

    def offline_app(self):
        m.save_config({"setup_complete": True})
        with patch.object(m.App, "refresh_all"):
            app = m.App(self.root)
        self.root.geometry("940x620")
        self.root.deiconify()
        self.root.update()
        return app

    def test_first_run_is_centered_and_text_only_through_completion(self):
        def widgets(parent):
            for child in parent.winfo_children():
                yield child
                yield from widgets(child)

        def assert_step(heading):
            controls = list(widgets(wizard))
            self.assertIn(heading, [item.cget("text") for item in controls if isinstance(item, m.tk.Label)])
            self.assertFalse(any(isinstance(item, (m.tk.Checkbutton, m.ttk.Checkbutton)) for item in controls))

        def button(text):
            return next(item for item in widgets(wizard)
                        if isinstance(item, m.ttk.Button) and item.cget("text") == text)

        with patch.object(m.App, "refresh_all"), patch.object(m.NexusAPI, "validate", side_effect=[
            {"valid": False}, {"key": "test-only", "valid": True}
        ]):
            app = m.App(self.root)
            self.root.geometry("940x620+60+60")
            self.root.deiconify()
            self.pump_until(lambda: self.root.grab_current() is not None)
            wizard = self.root.grab_current()
            self.root.update()
            self.assertTrue(wizard.winfo_viewable())
            self.assertLess(abs(wizard.winfo_rootx() + wizard.winfo_width()/2 -
                                self.root.winfo_rootx() - self.root.winfo_width()/2), 40)
            self.assertLess(abs(wizard.winfo_rooty() + wizard.winfo_height()/2 -
                                self.root.winfo_rooty() - self.root.winfo_height()/2), 50)
            self.assertEqual(app._requirements_text([{"name": "ArchiveXL", "mod_id": 4198}]),
                             "Требования — ArchiveXL")
            assert_step("Получите ключ Nexus Mods")
            button("Ключ скопирован").invoke()
            assert_step("Вставьте ключ в CyberMod")
            entry = next(item for item in widgets(wizard) if isinstance(item, m.ttk.Entry))
            entry.insert(0, "test-only")
            button("Проверить ключ").invoke()
            self.pump_until(lambda: entry.instate(["!disabled"]))
            assert_step("Вставьте ключ в CyberMod")
            button("Проверить ключ").invoke()
            self.pump_until(lambda: not entry.winfo_exists())
            assert_step("Папка Cyberpunk 2077")
            game = Path(m.CONFIG_DIR) / "game"
            exe = game / m.game_runtime.GAME_EXE
            exe.parent.mkdir(parents=True)
            exe.touch()
            with patch.object(app, "_choose_game_dir", side_effect=lambda **_: app.cfg.update(game_dir=str(game))):
                button("Выбрать папку игры…").invoke()
            button("Завершить").invoke()
            assert_step("Настройка завершена")
            button("В каталог").invoke()
            self.assertFalse(wizard.winfo_exists())
            self.assertTrue(m.load_config()["setup_complete"])

    def test_first_run_can_skip_to_manual_install(self):
        with patch.object(m.App, "refresh_all"):
            app = m.App(self.root)
            self.root.deiconify()
            self.pump_until(lambda: self.root.grab_current() is not None)
            wizard = self.root.grab_current()
            archive = next(child for panel in wizard.winfo_children() for child in panel.winfo_children()
                           if isinstance(child, m.ttk.Button) and child.cget("text") == "У меня есть архив")
            archive.invoke()
            self.assertFalse(wizard.winfo_exists())
            self.assertEqual(app.nb.select(), str(app.manual_tab))
            self.assertTrue(m.load_config()["setup_complete"])

    def test_reader_resize_expand_and_back_preserve_catalog_position(self):
        app = self.offline_app()
        app._show_catalog("updated", [catalog_row(i, f"Mod {i}") for i in range(1, 101)], 100)
        app.desc_cache[55] = dict(name="Очень длинный заголовок " * 8, picture="demo",
                                  reqs=[dict(mod_id=i, name=f"Зависимость {i}") for i in range(1, 22)],
                                  desc="Описание\n" * 200 + "Конец")
        app._cover_cache["demo"] = Image.new("RGB", (980, 550))
        app.tree.selection_set("55")
        app.tree.see("55")
        self.root.update()
        for size in ("940x620", "1230x790", "1730x970", "940x620"):
            self.root.geometry(size)
            self.root.update()
            self.pump_until(lambda: not app.reader._resize_job)
            self.assertLessEqual(app.reader._photo.width(), app.desc_txt.winfo_width() - 30)
            self.assertTrue(app.desc_txt.winfo_ismapped())
            for action in app.mod_actions:
                self.assertTrue(action.winfo_ismapped())
                self.assertGreaterEqual(action.winfo_width(), action.winfo_reqwidth())
            app.desc_txt.yview_moveto(1)
            self.root.update()
            self.assertIsNotNone(app.desc_txt.bbox("end-2c"))
            width = app.tree.winfo_width()
            top = app.tree.yview()[0]
            app.expand_btn.invoke()
            self.root.update()
            self.pump_until(lambda: not app.reader._resize_job)
            self.assertFalse(app.filters.winfo_ismapped())
            self.assertFalse(app.tree.winfo_ismapped())
            self.assertGreater(app.desc_txt.winfo_width(), self.root.winfo_width() * .85)
            app.expand_btn.invoke()
            self.root.update()
            self.assertEqual(app.tree.selection(), ("55",))
            self.assertEqual(app.tree.yview()[0], top)
            self.assertAlmostEqual(app.tree.winfo_width(), width, delta=2)

    def test_stale_cover_translation_and_deselection(self):
        app = self.offline_app()
        app._show_catalog("updated", [catalog_row(3, "A"), catalog_row(4, "B")], 2)
        app.desc_cache[3] = dict(name="A", desc="First")
        app.desc_cache[4] = dict(name="B", desc="Second")
        with patch.object(app, "run_bg"):
            app.tree.selection_set("3")
            self.root.update()
            app._tr_translate_now()
            app.tr_lang.set("УКР")
            app._tr_lang_changed()
            app._tr_done(3, "ru", "старый ответ")
            self.assertEqual(app._tr_pending, (3, "uk"))
            app.tree.selection_set("4")
            self.root.update()
            app._tr_done(3, "uk", "запоздалый ответ")
            app._cover_ready("old", Image.new("RGB", (90, 90)))
            self.assertIsNone(app.reader._photo)
            self.assertIn("Second", app.desc_txt.get("1.0", "end"))
            app._toggle_reader()
            app._show_catalog("new", [], 0)
            self.root.update()
            app._desc_ready(4, dict(name="old", desc="Old"))
            self.assertFalse(app._expanded)
            self.assertIn("Выберите мод", app.desc_txt.get("1.0", "end"))
            self.assertTrue(all(action.instate(["disabled"]) for action in app.mod_actions))

    def test_new_scan_refreshes_inventory_and_ignores_previous_game(self):
        app = self.offline_app()
        game = Path(m.CONFIG_DIR) / "game"
        exe = game / m.game_runtime.GAME_EXE
        exe.parent.mkdir(parents=True)
        exe.touch()
        tracked = game / "demo.txt"
        tracked.touch()
        m.save_manifest([dict(name="Demo", files=[str(tracked)], game_dir=str(game), mod_id=42)])
        app._select_game_dir(str(game))
        self.pump_until(lambda: app._present_counts == [1])
        tracked.unlink()
        app._show_diagnostics()
        self.pump_until(lambda: app._scan_report and app._present_counts == [0])
        self.assertIn("Нет файла · Demo", app.scan_text.get("1.0", "end"))
        self.assertNotIn(42, app._catalog_installed_ids)
        self.assertIn("missing", app.inst_tree.item("0", "tags"))
        previous = app._scan_report
        other = Path(m.CONFIG_DIR) / "other"
        (other / m.game_runtime.GAME_EXE).parent.mkdir(parents=True)
        (other / m.game_runtime.GAME_EXE).touch()
        app._start_scan()
        pending = app._scan_cancel
        app._select_game_dir(str(other))
        self.assertTrue(pending.is_set())
        self.pump_until(lambda: app._scan_report is not None)
        app._scan_finished(pending, previous)
        self.assertEqual(app._scan_report.tracked, 0)
        self.assertNotIn("Нет файла · Demo", app.scan_text.get("1.0", "end"))

    def test_public_catalog_renders_while_key_validation_is_waiting(self):
        m.save_config({"setup_complete": True, "api_keys": [{"key": "test-only"}]})
        entered = threading.Event()
        release = threading.Event()

        def slow_validation(entry):
            entered.set()
            release.wait(4)
            return {**entry, "valid": True}

        with patch.object(m.NexusAPI, "validate", side_effect=slow_validation), patch.object(
            m.NexusAPI, "catalog_v2", return_value=(1, [catalog_row(17, "Catalog result")])
        ):
            app = m.App(self.root)
            try:
                self.pump_until(lambda: entered.is_set() and app.tree.exists("17"))
                self.assertFalse(app.cfg["api_keys"][0]["valid"])
                self.assertTrue(app.desc_txt.winfo_exists())
            finally:
                release.set()
            self.pump_until(lambda: app.cfg["api_keys"][0]["valid"])

    def test_fresh_cache_renders_on_start_without_network_or_key(self):
        m.save_config({"setup_complete": True})
        m.save_catalog_cache({"updated": {"saved_at": time.time(), "offset": 0, "total": 1,
                                          "rows": [catalog_row(22, "Cached result")]}})
        with patch.object(m.NexusAPI, "catalog_v2") as network:
            app = m.App(self.root)
            self.root.update()
            self.assertEqual(app.tree.get_children(), ("22",))
            network.assert_not_called()

    def test_manual_install_button_is_visible_at_the_minimum_window_size(self):
        m.save_config({"setup_complete": True})
        with patch.object(m.App, "refresh_all"):
            app = m.App(self.root)
            width, height = self.root.minsize()
            self.root.geometry(f"{width}x{height}")
            app._open_manual_install()
            self.root.deiconify()
            self.root.update()

            def children(widget):
                for child in widget.winfo_children():
                    yield child
                    yield from children(child)

            button = next(widget for widget in children(app.manual_tab)
                          if isinstance(widget, m.ttk.Button) and widget.cget("text") == "Установить")
            self.assertTrue(button.winfo_ismapped())
            self.assertGreaterEqual(button.winfo_height(), button.winfo_reqheight())

    def test_slow_search_cannot_replace_newer_filter_results(self):
        m.save_config({"setup_complete": True})
        entered = threading.Event()
        release = threading.Event()

        def slow_search(_terms, *, offset):
            entered.set()
            release.wait(4)
            return 1, [catalog_row(31, "Late search result")]

        def get_page(kind, offset=0):
            mod_id = 40 if kind == "new" else 39
            return 1, [catalog_row(mod_id, kind)]

        with patch.object(m.NexusAPI, "catalog_v2", side_effect=get_page), patch.object(
            m.NexusAPI, "search_v2", side_effect=slow_search
        ):
            app = m.App(self.root)
            self.pump_until(lambda: app.tree.exists("39"))
            with patch.object(app, "_search_result", wraps=app._search_result) as delivered:
                app._start_search("slow search")
                try:
                    self.pump_until(entered.is_set)
                    app._fetch_catalog("new")
                    self.pump_until(lambda: app.tree.exists("40"))
                finally:
                    release.set()
                self.pump_until(lambda: delivered.call_count == 1)
                self.assertEqual(app.tree.get_children(), ("40",))

    def test_scrolling_appends_catalog_pages_without_moving_or_duplicating_rows(self):
        m.save_config({"setup_complete": True})
        self.root.deiconify()
        page_entered = threading.Event()
        release = threading.Event()
        offsets = []

        def get_page(_kind, offset=0):
            offsets.append(offset)
            if offset == 50:
                page_entered.set()
                release.wait(4)
            return 110, [catalog_row(i + 1, f"Mod {i + 1}") for i in range(offset, min(offset + 50, 110))]

        with patch.object(m.NexusAPI, "catalog_v2", side_effect=get_page), patch.object(m.App, "_on_select_mod"):
            app = m.App(self.root)
            self.pump_until(lambda: app.tree.exists("50"))
            app.tree.selection_set("45")
            app.tree.yview_moveto(1)
            try:
                self.pump_until(page_entered.is_set)
                top_index = round(app.tree.yview()[0] * 50)
                app.tree.yview_moveto(0)
                self.root.update()
                app.tree.yview_moveto(1)
                self.root.update()
                self.assertEqual(offsets, [0, 50])
            finally:
                release.set()
            self.pump_until(lambda: app.tree.exists("100"))
            self.assertEqual(round(app.tree.yview()[0] * 100), top_index)
            self.assertEqual(app.tree.selection(), ("45",))
            app.tree.yview_moveto(1)
            self.pump_until(lambda: app.tree.exists("110"))
            app.tree.yview_moveto(1)
            self.root.update()
            self.assertEqual(offsets, [0, 50, 100])
            self.assertEqual(len(app.tree.get_children()), 110)
            self.assertTrue(app.btn_more.instate(["disabled"]))

    def test_failed_page_waits_for_retry_and_keeps_existing_rows(self):
        m.save_config({"setup_complete": True})
        self.root.deiconify()
        offsets = []

        def get_page(_kind, offset=0):
            offsets.append(offset)
            if offsets == [0, 50]:
                raise RuntimeError("Simulated network failure")
            return 60, [catalog_row(i + 1, f"Mod {i + 1}") for i in range(offset, min(offset + 50, 60))]

        with patch.object(m.NexusAPI, "catalog_v2", side_effect=get_page):
            app = m.App(self.root)
            self.pump_until(lambda: app.tree.exists("50"))
            app.tree.yview_moveto(1)
            self.pump_until(lambda: app._catalog_page_retry)
            self.root.update()
            self.assertEqual(offsets, [0, 50])
            self.assertEqual(len(app.tree.get_children()), 50)
            app.btn_more.invoke()
            self.pump_until(lambda: app.tree.exists("60"))
            self.assertEqual(offsets, [0, 50, 50])

    def test_scrolling_appends_more_results_for_the_same_search(self):
        m.save_config({"setup_complete": True})
        self.root.deiconify()
        first = [catalog_row(i, f"Search mod {i}") for i in range(101, 151)]
        second = [catalog_row(i, f"Search mod {i}") for i in range(150, 161)]

        def search_page(terms, *, offset):
            self.assertEqual(terms, "night city")
            return (61, first if offset == 0 else second)

        with patch.object(m.NexusAPI, "catalog_v2", return_value=(0, [])), patch.object(
            m.NexusAPI, "search_v2", side_effect=search_page
        ) as search:
            app = m.App(self.root)
            self.root.update()
            self.pump_until(lambda: not app._catalog_pending)
            app._start_search("night city")
            self.pump_until(lambda: app.tree.exists("150"))
            app.tree.yview_moveto(1)
            self.pump_until(lambda: app.tree.exists("160"))
            self.assertEqual([c.kwargs["offset"] for c in search.call_args_list], [0, 50])
            self.assertEqual(len(app.tree.get_children()), 60)


if __name__ == "__main__":
    unittest.main()
