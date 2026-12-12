# -*- coding: utf-8 -*-
"""CyberMod Desktop — каталог Nexus и установщик модов Cyberpunk 2077."""

from city_header import CityHeader, welcome_badge
from neon_theme import (AMBER, ASSETS, BG, BODY_FONT, BORDER, CYAN, DISPLAY_FONT, FIELD, GREEN,
                        MONO_FONT, MUTED, OFF, PANEL, PANEL2, PINK, RED, SELECT, TEXT, YELLOW,
                        add_backdrop, dark_caption, style_controls, surface)

import contextlib
import hashlib
import argparse
import ctypes
import json
import hmac
import os
import re
import secrets
from collections import OrderedDict, deque
from http.client import IncompleteRead, RemoteDisconnected
from queue import Queue, Empty
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import xml.etree.ElementTree as ET
import tkinter as tk
import tkinter.font as tkfont
from http.server import BaseHTTPRequestHandler, HTTPServer
from tkinter import (BooleanVar, Label, Listbox, LabelFrame, Radiobutton,
                     Tk, Toplevel, messagebox, filedialog, scrolledtext, simpledialog, ttk)
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlencode, urlparse
from urllib.request import Request, urlopen
from zipfile import BadZipFile, ZipFile

# ----------------------------------------------------------------------------
# Константы
# ----------------------------------------------------------------------------
import game_runtime
import mod_health
from mod_health import (KNOWN_FRAMEWORKS, detect_frameworks, entry_in_game, file_hash as _mod_file_hash,
                        is_child as _is_child, path_key as _path_key)
from mod_description import MAX_MARKUP, preview_description
from mod_page import ModReader, fetch_cover
from mod_requirements import build_dependency_plan, fetch_file_level_requirements, fetch_nexus_requirements, is_optional

APP_NAME = "CyberMod Desktop"
APP_VERSION = "3.4.1"
GAME_DOMAIN = "cyberpunk2077"
GAME_ID = 1091500
GAME_EXE = "Cyberpunk2077.exe"
STEAM_APPID = 1091500
GOG_APP_ID = 1423049311

API_BASE = "https://api.nexusmods.com/v1/"
SITE_BASE = "https://www.nexusmods.com/"
API_KEYS_URL = "https://www.nexusmods.com/settings/api-keys"
V2_GRAPHQL = "https://api.nexusmods.com/v2/graphql"
GAME_ID_V2 = "3333"   # id Cyberpunk 2077 на новой платформе (v2 GraphQL)
# Cloudflare блокирует не-браузерные User-Agent — ходим как браузер
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

CONFIG_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), APP_NAME)
ISOLATED_PROFILE = False
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
MANIFEST_PATH = os.path.join(CONFIG_DIR, "installed.json")
LOG_TXT = os.path.join(CONFIG_DIR, "log.txt")

CET_DIR = "bin/x64/plugins/cyber_engine_tweaks/mods"
KNOWN_TOP_DIRS = {"archive", "bin", "red4ext", "r6", "engine", "mods"}
SKIP_TOP_DIRS = {"__MACOSX", "fomod"}

SEVENZIP_CANDIDATES = [
    r"C:\Program Files\7-Zip\7z.exe",
    r"C:\Program Files (x86)\7-Zip\7z.exe",
]

GREEN_D = "#398c7d"

COLS = ("name", "author", "version", "endorse", "downloads", "updated", "category")

CATALOG_LISTS = {
    "updated": ("Обновлённые", "games/{d}/mods/latest_updated.json"),
    "new": ("Новые", "games/{d}/mods/latest_added.json"),
    "hot": ("Популярные", "games/{d}/mods/trending.json"),
    "top": ("Топ рейтинга", "games/{d}/mods/endorsements.json"),
}


class InstallError(Exception):
    pass


class InstallAborted(InstallError):
    pass


class NeedsFOMOD(InstallError):
    pass


class NoKeyError(Exception):
    pass


# ----------------------------------------------------------------------------
# Конфиг / манифест / журнал
# ----------------------------------------------------------------------------
def load_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        cfg = {}
    if not isinstance(cfg, dict):
        cfg = {}
    # миграция старого одиночного ключа
    if cfg.get("api_key") and not cfg.get("api_keys"):
        cfg["api_keys"] = [{"key": cfg.pop("api_key")}]
    cfg.setdefault("api_keys", [])
    cfg.setdefault("game_dir", None)
    cfg.setdefault("nxm_port", None)
    cfg.setdefault("nxm_token", None)
    cfg.setdefault("one_click", False)
    cfg.setdefault("translate_lang", "РУС")
    cfg.setdefault("cat_names", {})
    for k in cfg["api_keys"]:
        k.setdefault("valid", False)
        k.setdefault("user_name", "")
        k.setdefault("user_id", None)
        k.setdefault("is_premium", False)
        k.setdefault("error", "")
        k.setdefault("requests", 0)
    return cfg


_config_lock = threading.Lock()


def save_config(cfg):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with _config_lock:
        tmp = CONFIG_PATH + ".%s.tmp" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        os.replace(tmp, CONFIG_PATH)


def load_manifest(*, strict=False):
    try:
        with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
            entries = json.load(f)
        if not isinstance(entries, list) or any(
            not isinstance(entry, dict) or not isinstance(entry.get("files", []), list) or
            any(not isinstance(path, str) for path in entry.get("files", [])) for entry in entries
        ):
            raise ValueError("Некорректные записи об установленных модах")
        return entries
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as error:
        if strict:
            raise InstallError("Не удалось прочитать список установленных модов: %s" % error) from error
        return []


def save_manifest(entries):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    tmp = MANIFEST_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(entries, f, ensure_ascii=False, indent=2)
    os.replace(tmp, MANIFEST_PATH)


def manifest_add(entry, entries=None):
    entries = load_manifest() if entries is None else entries
    entries = [e for e in entries if e.get("name") != entry["name"]]
    entries.append(entry)
    save_manifest(entries)
    return entries


def log(msg):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(LOG_TXT, "a", encoding="utf-8") as f:
            f.write(time.strftime("[%Y-%m-%d %H:%M:%S] ") + redact_links(msg) + "\n")
    except Exception:
        pass


def redact_links(value):
    return re.sub(r"((?:https?|nxm)://[^\s?'\"<>]+)\?[^\s'\"<>]+", r"\1?[скрыто]", str(value))


# ----------------------------------------------------------------------------
# HTTP-утилиты
# ----------------------------------------------------------------------------
def http_get_json(url, headers=None, timeout=30):
    req = Request(url, headers=headers or {"User-Agent": _ua()})
    try:
        with urlopen(req, timeout=timeout) as r:
            data = r.read()
    except HTTPError as ex:
        try:
            body = ex.read().decode("utf-8", "replace")[:300]
        except Exception:
            body = ""
        raise RuntimeError("HTTP %s: %s %s" % (ex.code, ex.reason, body)) from None
    except URLError as ex:
        raise RuntimeError("нет связи: %s" % ex.reason) from None
    return json.loads(data.decode("utf-8", "replace"))


def http_get_raw(url, dest, headers=None, timeout=60, progress=None):
    url = quote(url, safe=":/?&=%+@;,$!'()*~-._|")
    req = Request(url, headers=headers or {"User-Agent": _ua()})
    partial = os.fspath(dest) + ".part"
    try:
        for attempt in range(3):
            try:
                with urlopen(req, timeout=timeout) as r:
                    if r.headers.get_content_type() == "text/html":
                        raise InstallError("Сервер вернул страницу вместо архива. Запроси новую ссылку Nexus.")
                    total = int(r.headers.get("Content-Length") or 0)
                    done = 0
                    with open(partial, "wb") as f:
                        while chunk := r.read(262144):
                            f.write(chunk)
                            done += len(chunk)
                            if progress:
                                progress(done, total)
                    if done == 0 or (total and done != total):
                        raise IncompleteRead(b"", max(total - done, 0))
                os.replace(partial, dest)
                return dest
            except HTTPError as ex:
                if ex.code not in (408, 500, 502, 503, 504) or attempt == 2:
                    raise
            except (URLError, TimeoutError, ConnectionError, IncompleteRead, RemoteDisconnected):
                if attempt == 2:
                    raise InstallError("Загрузка трижды прервалась. Проверь соединение и повтори установку.") from None
            time.sleep(0.5 * 2 ** attempt)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.remove(partial)


def open_nexus_page(url):
    try:
        os.startfile(url)
    except OSError as error:
        raise InstallError("Не удалось открыть браузер по умолчанию.") from error


def _ua():
    return BROWSER_UA  # иначе Cloudflare отдаёт 403


# ----------------------------------------------------------------------------
# Nexus API: несколько ключей + ротация
# ----------------------------------------------------------------------------
class NexusAPI:
    """Клиент API v1 с ротацией нескольких ключей.

    Лимит Nexus — ~2500 запросов/сутки на каждый аккаунт, поэтому ключи
    перебираются по кругу: каждому своя доля. Ключ с 429 уходит в кулдаун.
    """

    def __init__(self, key_entries):
        self.keys = key_entries          # список dict'ов из конфига (мутируем)
        self._idx = 0

    # --- helpers -----------------------------------------------------------
    @staticmethod
    def _headers(key):
        return {"APIKEY": key, "Accept": "application/json", "User-Agent": _ua()}

    def valid_keys(self):
        return [k for k in self.keys
                if k.get("valid") and not (k.get("cooldown", 0) > time.time())]

    def premium_key(self):
        for k in self.keys:
            if k.get("valid") and k.get("is_premium"):
                return k
        return None

    def any_premium(self):
        return self.premium_key() is not None

    # --- запросы -----------------------------------------------------------
    def get(self, path, params=None, entry=None, *, timeout=30):
        ks = [entry] if entry is not None else self.valid_keys()
        if not ks:
            raise NoKeyError("нет валидного API-ключа (🔑 Ключи API… → добавить)")
        last = None
        for _ in range(len(ks) + 1):
            e = ks[self._idx % len(ks)]
            self._idx += 1
            if e.get("cooldown", 0) > time.time():
                continue
            url = API_BASE + path
            if params:
                url += "?" + urlencode(params)
            try:
                e["requests"] = e.get("requests", 0) + 1
                return http_get_json(url, self._headers(e["key"]), timeout=timeout)
            except RuntimeError as ex:
                s = str(ex)
                if s.startswith("HTTP 429") or s.startswith("HTTP 5"):
                    e["cooldown"] = time.time() + 15  # лимит — пробуем следующий
                    last = ex
                    continue
                raise
        raise last or NoKeyError("все ключи в кулдауне, подожди ~15 сек")

    @staticmethod
    def validate(entry):
        """Проверяет один ключ, обновляет entry (user_name/premium/valid)."""
        try:
            d = http_get_json(API_BASE + "users/validate.json",
                              {"APIKEY": entry["key"], "Accept": "application/json",
                               "User-Agent": _ua()}, timeout=8)
            entry["valid"] = True
            entry["error"] = ""
            entry["user_name"] = d.get("name", "?")
            entry["user_id"] = d.get("user_id")
            entry["is_premium"] = bool(d.get("is_premium"))
            entry["checked_at"] = time.strftime("%Y-%m-%d %H:%M")
            return entry
        except Exception as ex:
            entry["valid"] = False
            entry["error"] = str(ex)[:200]
            entry["user_name"] = ""
            entry["is_premium"] = False
            return entry

    # --- предметные методы -------------------------------------------------
    V2_SORT = {"updated": "updatedAt", "new": "createdAt",
               "hot": "downloads", "top": "endorsements"}
    V2_PAGE = 50

    def catalog_v2(self, kind, offset=0, count=None):
        """Большой каталог через v2 GraphQL (27k+ модов, даже без ключа)."""
        count = count or self.V2_PAGE
        field = self.V2_SORT.get(kind, "updatedAt")
        d = self.graphql(
            'query { mods(filter: { gameDomainName: [{value: "cyberpunk2077", op: EQUALS}] }, '
            'sort: [{ %s: { direction: DESC } }], offset: %d, count: %d) { '
            'totalCount nodes { modId name author version endorsements downloads '
            'updatedAt createdAt category summary } } }' % (field, offset, count), timeout=8)
        m = d.get("mods") or {}
        rows = [r for r in (mod_row_v2(n) for n in (m.get("nodes") or [])) if r]
        return int(m.get("totalCount") or 0), rows

    def search_v2(self, terms, count=None, *, offset=0):
        """Поиск по названию и описанию одной операцией Nexus v2."""
        words = re.findall(r"\w+", terms.casefold())
        if not words:
            return 0, []
        count = count or self.V2_PAGE
        wildcard = json.dumps("*" + "*".join(words) + "*")
        regex = json.dumps(".*" + ".*".join(words) + ".*")
        d = self.graphql(
            'query { mods(filter: { gameDomainName: [{value: "cyberpunk2077", op: EQUALS}], '
            'filter: [{op: OR, name: [{value: %s, op: WILDCARD}], '
            'description: [{value: %s, op: MATCHES}]}] }, '
            'sort: [{ relevance: { direction: DESC } }, { endorsements: { direction: DESC } }], '
            'offset: %d, count: %d) { totalCount nodes { modId name author version endorsements downloads updatedAt '
            'createdAt category summary } } }' % (wildcard, regex, offset, count), timeout=8)
        mods = d.get("mods") or {}
        rows = [r for r in (mod_row_v2(n) for n in (mods.get("nodes") or [])) if r]
        phrase = " ".join(words)

        def title_match(row):
            title_words = re.findall(r"\w+", row["name"].casefold())
            title = " ".join(title_words)
            return title != phrase, phrase not in title, not all(word in title_words for word in words)

        return int(mods.get("totalCount") or 0), sorted(rows, key=title_match)

    def catalog(self, kind):
        tmpl = CATALOG_LISTS[kind][1]
        return self.get(tmpl.format(d=GAME_DOMAIN), timeout=8)

    def categories(self):
        d = self.get("games/%s/categories.json" % GAME_DOMAIN, timeout=8)
        if isinstance(d, dict):
            d = d.get("categories", [])
        return {c.get("category_id"): c.get("name", "?") for c in d if isinstance(c, dict)}

    def mod_details(self, mod_id, *, timeout=30):
        return self.get("games/%s/mods/%s.json" % (GAME_DOMAIN, mod_id), timeout=timeout)

    def mod_files(self, mod_id):
        return self.get("games/%s/mods/%s/files.json" % (GAME_DOMAIN, mod_id))

    def graphql(self, query, *, timeout=30):
        """Запрос к v2 GraphQL (метаданные модов, работает даже без ключа)."""
        body = json.dumps({"query": query}).encode()
        req = Request(V2_GRAPHQL, data=body,
                      headers={"Content-Type": "application/json", "User-Agent": _ua()})
        try:
            with urlopen(req, timeout=timeout) as r:
                d = json.loads(r.read().decode("utf-8", "replace"))
        except HTTPError as ex:
            raise RuntimeError("HTTP %s (graphql)" % ex.code) from None
        if d.get("errors") and not d.get("data"):
            msgs = "; ".join(e.get("message", "?") for e in d["errors"])
            raise RuntimeError(msgs[:200])
        return d.get("data") or {}

    def mod_requirements(self, mod_id):
        return fetch_nexus_requirements(lambda query: self.graphql(query, timeout=8), mod_id, GAME_ID_V2)

    def file_requirements(self, file_id):
        keys = self.valid_keys()
        if not keys or getattr(self, "_v3_unavailable", False):
            return None

        def get_json(path):
            return http_get_json("https://api.nexusmods.com/v3/" + path, self._headers(keys[0]["key"]), timeout=6)

        try:
            return fetch_file_level_requirements(get_json, file_id, GAME_ID_V2, GAME_DOMAIN)
        except (RuntimeError, ValueError, TimeoutError) as error:
            if str(error).startswith(("HTTP 401", "HTTP 403")):
                self._v3_unavailable = True
            log(f"Требования файла {file_id}: {redact_links(error)}. Использую требования страницы мода.")
            return None

    def download_link(self, mod_id, file_id, nxm=None, entry=None):
        """Ссылка на скачивание. nxm — dict из nxm:// (для бесплатных аккаунтов)."""
        params = {}
        if nxm:
            params = {"user_id": nxm.get("user_id", ""), "key": nxm.get("key", ""),
                      "expires": nxm.get("expires", "")}
        d = self.get("games/%s/mods/%s/files/%s/download_link.json"
                     % (GAME_DOMAIN, mod_id, file_id), params=params or None,
                     entry=entry)
        # Nexus отвечает списком серверов [{"name":..., "URI": "https://..."}]
        if isinstance(d, list) and d:
            d = d[0]
        if isinstance(d, dict):
            uri = d.get("URI") or d.get("uri") or d.get("url")
            if uri:
                return uri
        raise RuntimeError("ответ без ссылки: %s" % str(d)[:120])


def mod_row(d):
    """Единый вид строки каталога для всех списков API."""
    upd = d.get("updated_timestamp") or d.get("uploaded_timestamp") or 0
    return {
        "id": d.get("mod_id"),
        "name": (d.get("name") or "без названия").strip(),
        "author": d.get("author") or d.get("uploader") or "—",
        "version": str(d.get("version") or "—"),
        "endorse": d.get("endorsement_count", d.get("endorsements", 0)) or 0,
        "downloads": d.get("download_count", d.get("downloads", 0)) or 0,
        "updated": upd,
        "category": d.get("category_id"),
        "summary": strip_html(d.get("summary") or ""),
    }


def fmt_num(n):
    try:
        return f"{int(n):,}".replace(",", " ")
    except Exception:
        return str(n)


def fmt_time(ts):
    try:
        return time.strftime("%Y-%m-%d", time.localtime(int(ts)))
    except Exception:
        return "—"


def iso_ts(s):
    """ISO-дата v2 API ('2026-10-26T01:28:58Z') → epoch."""
    try:
        import datetime
        return datetime.datetime.fromisoformat(
            (s or "").replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0


def mod_row_v2(n):
    """Строка каталога из узла v2 GraphQL (категория — готовая строка)."""
    try:
        mid = int(n.get("modId"))
    except (TypeError, ValueError):
        return None
    return {
        "id": mid,
        "name": (n.get("name") or "без названия").strip(),
        "author": n.get("author") or "—",
        "version": str(n.get("version") or "—"),
        "endorse": n.get("endorsements") or 0,
        "downloads": n.get("downloads") or 0,
        "updated": iso_ts(n.get("updatedAt") or n.get("createdAt")),
        "category": None,
        "cat_str": n.get("category") or None,
        "summary": strip_html(n.get("summary") or ""),
    }


CATALOG_CACHE_TTL = 120


def load_catalog_cache():
    try:
        with open(os.path.join(CONFIG_DIR, "catalog_cache.json"), encoding="utf-8") as file:
            cache = json.load(file)
        return {
            kind: page for kind, page in cache.items()
            if kind in CATALOG_LISTS and isinstance(page, dict)
            and isinstance(page.get("saved_at"), (int, float))
            and isinstance(page.get("offset"), int)
            and isinstance(page.get("total"), int)
            and isinstance(page.get("rows"), list)
            and all(isinstance(row, dict) and isinstance(row.get("id"), int) for row in page["rows"])
        }
    except (OSError, ValueError, AttributeError):
        return {}


def save_catalog_cache(cache):
    path = os.path.join(CONFIG_DIR, "catalog_cache.json")
    partial = path + ".tmp"
    try:
        with open(partial, "w", encoding="utf-8") as file:
            json.dump(cache, file, ensure_ascii=False, separators=(",", ":"))
        os.replace(partial, path)
    except OSError:
        with contextlib.suppress(OSError):
            os.remove(partial)


# ----------------------------------------------------------------------------
# Текстовые утилиты
# ----------------------------------------------------------------------------
_TAG_BREAK = re.compile(r"</?(br|p|div|li|h[1-6]|tr|table|blockquote|ul|ol)\b[^>]*>",
                        re.I)
_TAG_ANY = re.compile(r"<[^>]+>")
_ENT = {"&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"', "&#39;": "'",
        "&nbsp;": " ", "&laquo;": "«", "&raquo;": "»", "&mdash;": "—",
        "&ndash;": "–", "&hellip;": "…"}


def strip_html(html):
    s = _TAG_BREAK.sub("\n", html or "")
    s = _TAG_ANY.sub("", s)
    s = re.sub(r"\[/?[a-zA-Z][^\]]*\]", "", s)   # BBCode тоже вычищаем
    for k, v in _ENT.items():
        s = s.replace(k, v)
    s = re.sub(r"&#(\d+);", lambda m: chr(int(m.group(1))) if int(m.group(1)) < 65536 else "",
               s)
    s = re.sub(r"\n\s*\n\s*\n+", "\n\n", s)
    return s.strip()


# ----------------------------------------------------------------------------
# BBCode (описания Nexus) → HTML для полноценного рендера
# ----------------------------------------------------------------------------
_SIZE_PX = {"1": 11, "2": 12, "3": 14, "4": 16, "5": 20, "6": 26, "7": 32}


def bbcode_to_html(bb):
    """Описание Nexus → HTML. v2 присылает HTML (пропускаем как есть,
    вычистив script/style/комментарии), а BBCode-теги ([b], [img], [color]…)
    конвертируем. Незнакомые остатки вычищаются."""
    s = (bb or "")
    # BBCode-медиа → HTML (до разборки HTML, чтобы URL не попортить)
    s = re.sub(r"\[img\](https?://[^\]\s]+)\[/img\]", r'<img src="\1">', s,
               flags=re.I | re.S)
    s = re.sub(r"\[img\](https?://[^\]\s]+)\[/?img\]", r'<img src="\1">', s,
               flags=re.I)
    s = re.sub(r"\[youtube\]([A-Za-z0-9_\-]{6,20})\[/youtube\]",
               r'<a href="https://youtu.be/\1">'
               r'<img src="https://img.youtube.com/vi/\1/hqdefault.jpg"></a>',
               s, flags=re.I)
    s = re.sub(r"\[url=(https?://[^\]\s]+)\](.*?)\[/url\]",
               r'<a href="\1">\2</a>', s, flags=re.I | re.S)
    s = re.sub(r"\[url\](https?://[^\]\s]+)\[/url\]",
               r'<a href="\1">\1</a>', s, flags=re.I | re.S)
    # HTML: мусор прочь
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    s = re.sub(r"<(script|style)\b[^>]*>.*?</\1\s*>", "", s, flags=re.I | re.S)

    def _pair(open_re, repl):
        nonlocal s
        prev = None
        for _ in range(4):                       # вложенные пары
            new = re.sub(open_re, repl, s, flags=re.I | re.S)
            if new == prev:
                break
            prev, s = new, new

    _pair(r"\[b\](.*?)\[/b\]", r"<b>\1</b>")
    _pair(r"\[i\](.*?)\[/i\]", r"<i>\1</i>")
    _pair(r"\[u\](.*?)\[/u\]", r"<u>\1</u>")
    _pair(r"\[s\](.*?)\[/s\]", r"<s>\1</s>")
    _pair(r"\[center\](.*?)\[/center\]", r"<center>\1</center>")
    _pair(r"\[quote(?:=[^\]]*)?\](.*?)\[/quote\]",
          r"<blockquote style='border-left:3px solid %s;margin:4px 0;"
          r"padding:2px 8px;color:%s'>\1</blockquote>" % (SELECT, MUTED))
    _pair(r"\[spoiler(?:=[^\]]*)?\](.*?)\[/spoiler\]",
          r"<blockquote style='color:%s'>\1</blockquote>" % MUTED)
    _pair(r"\[size=([1-7])\](.*?)\[/size\]",
          lambda m: "<span style='font-size:%dpx'>%s</span>"
                    % (_SIZE_PX.get(m.group(1), 14), m.group(2)))
    _pair(r"\[color=(#[0-9a-fA-F]{3,8}|[a-zA-Z]+)\](.*?)\[/color\]",
          r"<span style='color:\1'>\2</span>")
    _pair(r"\[list\](.*?)\[/list\]", r"<ul>\1</ul>")
    _pair(r"\[olist\](.*?)\[/olist\]", r"<ol>\1</ol>")
    s = re.sub(r"\[\*\]\s*", "<li>", s, flags=re.I)
    s = re.sub(r"\[(?:line|hr)\]", "<hr>", s, flags=re.I)
    # переводы строк: если это HTML — там уже есть <br>, \n это просто пробел
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    if re.search(r"<br|<p[ >]|<div|<li|</h", s, flags=re.I):
        s = re.sub(r"\s*\n\s*", " ", s)
    else:
        s = s.replace("\n", "<br>")
    # незнакомые остатки BBCode — вычистить
    s = re.sub(r"\[/?(?:[a-zA-Z][a-zA-Z0-9_-]*)(?:=[^\]]*)?\]", "", s)
    s = re.sub(r"(?:<br>\s*){3,}", "<br><br>", s)
    return s.strip()


def prepare_mod_description(info):
    raw = str(info.pop("desc_raw", "") or "")
    info["desc"], info["preview"] = preview_description(bbcode_to_html(raw[:MAX_MARKUP]), len(raw) > MAX_MARKUP)


# ----------------------------------------------------------------------------
# Перевод описаний (Google translate_a/t — без ключа, анонимно)
# ----------------------------------------------------------------------------
TR_LANGS = {"УКР": "uk", "РУС": "ru", "АНГЛ": "en"}
TRANSLATE_URL = "https://clients5.google.com/translate_a/t"


def tr_pieces(text, max_piece=700):
    """Текст → [(индекс строки, кусок)]. Строка длиннее max_piece режется
    на куски (склеятся обратно без разделителя), пустые строки сохраняются."""
    out = []
    for i, ln in enumerate((text or "").split("\n")):
        cuts = [ln[j:j + max_piece] for j in range(0, len(ln), max_piece)] or [""]
        out.extend((i, c) for c in cuts)
    return out


def parse_tr_response(data, count):
    """Ответ translate_a/t → [(перевод, исходный язык), ...] длиной count."""
    if (isinstance(data, list) and data and isinstance(data[0], str)
            and count == 1):
        data = [data]                   # одиночный ответ бывает плоским
    if not isinstance(data, list) or len(data) != count:
        raise RuntimeError("переводчик вернул не все строки (%s)" %
                           (len(data) if isinstance(data, list)
                            else type(data).__name__))
    out = []
    for seg in data:
        if isinstance(seg, list) and seg and isinstance(seg[0], str):
            out.append((seg[0], seg[1] if len(seg) > 1 and
                        isinstance(seg[1], str) else None))
        else:
            out.append(("", None))
    return out


def tr_batch(qs, target):
    """Один запрос с несколькими q= (клиент dict-chrome-ex) → [(перевод, src)]."""
    params = ([("client", "dict-chrome-ex"), ("sl", "auto"), ("tl", target)] +
              [("q", q) for q in qs])
    req = Request(TRANSLATE_URL + "?" + urlencode(params),
                  headers={"User-Agent": BROWSER_UA})
    try:
        with urlopen(req, timeout=25) as r:
            data = json.loads(r.read().decode("utf-8"))
    except (HTTPError, URLError, socket.timeout, OSError) as ex:
        raise RuntimeError("нет связи с переводчиком: %s" % ex)
    return parse_tr_response(data, len(qs))


def translate_text(text, target):
    """Перевод текста на target (код языка), переносы строк сохраняются.
    Возвращает (перевод, определённый исходный язык или None)."""
    items = tr_pieces(text)
    res, src, batch, size = [], None, [], 0

    def flush():
        nonlocal src
        for (idx, _), (tr, s) in zip(
                batch, tr_batch([c for _, c in batch], target)):
            res.append((idx, tr))
            if s and not src:
                src = s
        batch.clear()

    for it in items:
        el = len(quote(it[1], safe=""))          # длина в URL (CJK ×9)
        if batch and (size + el > 5500 or len(batch) >= 60):
            flush()
            size = 0
        batch.append(it)
        size += el
    if batch:
        flush()
    merged, last = [], None
    for idx, tr in res:
        if last == idx:
            merged[-1] += tr                     # куски одной строки — встык
        else:
            merged.append(tr)
        last = idx
    return "\n".join(merged), src


def safe_name(name, fallback="mod"):
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name or "").strip().strip(".")
    return s[:80] or fallback


# ----------------------------------------------------------------------------
# Зависимости и загрузчики (фреймворки)
# ----------------------------------------------------------------------------
def _fw_name_match(fw, low):
    for p in fw["match"]:
        if len(p) <= 3:
            if re.search(r"\b%s\b" % re.escape(p), low):
                return True
        elif p in low:
            return True
    return False


def framework_by_mod_id(mod_id):
    for fw in KNOWN_FRAMEWORKS:
        if fw["mod_id"] == mod_id:
            return fw
    return None


def framework_by_name(name):
    low = (name or "").lower()
    for fw in KNOWN_FRAMEWORKS:
        if _fw_name_match(fw, low):
            return fw
    return None


def parse_requirements_from_description(html, self_id):
    """Резерв: зависимости из HTML-описания (ссылки на моды Nexus и названия
    известных фреймворков). Нужен для свежих модов, которых ещё нет в v2."""
    out, seen = [], {int(self_id)}
    for m in re.finditer(r'<a[^>]+href="[^"]*?/mods/(\d+)[^"]*"[^>]*>(.*?)</a>',
                         html or "", re.I | re.S):
        mid = int(m.group(1))
        if mid in seen:
            continue
        seen.add(mid)
        out.append({"mod_id": mid,
                    "name": strip_html(m.group(2)) or ("mod %d" % mid),
                    "external": False})
    low = strip_html(html or "").lower()
    for fw in KNOWN_FRAMEWORKS:
        if fw["mod_id"] in seen:
            continue
        if _fw_name_match(fw, low):
            seen.add(fw["mod_id"])
            out.append({"mod_id": fw["mod_id"], "name": fw["name"],
                        "external": False})
    return out


def framework_by_key(key):
    for fw in KNOWN_FRAMEWORKS:
        if fw["key"] == key:
            return fw
    return None


def loaders_plan(detected, have_ids):
    """Базовый набор загрузчиков, которых ещё нет в игре (для 1 клика)."""
    plan = []
    for key in ("cet", "redscript", "red4ext", "archivexl", "tweakxl", "codeware"):
        fw = framework_by_key(key)
        if not fw or detected.get(key) or fw["mod_id"] in have_ids:
            continue
        plan.append({"mod_id": fw["mod_id"], "name": fw["name"], "main": True,
                     "kind": "загрузчик"})
    return plan


# ----------------------------------------------------------------------------
# Определение папки игры
# ----------------------------------------------------------------------------
def valid_game_dir(d):
    return bool(d) and os.path.isfile(os.path.join(d, "bin", "x64", GAME_EXE))


def _steam_library_roots():
    roots = []
    import winreg
    for hive, sub in [(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
                      (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam")]:
        try:
            with winreg.OpenKey(hive, sub) as k:
                roots.append(winreg.QueryValueEx(k, "InstallPath")[0])
        except OSError:
            pass
    out = list(roots)
    for r in roots:
        vdf = os.path.join(r, "steamapps", "libraryfolders.vdf")
        if os.path.isfile(vdf):
            try:
                txt = open(vdf, "r", encoding="utf-8", errors="replace").read()
                out += [m.replace("\\\\", "\\") for m in re.findall(r'"path"\s*"([^"]+)"', txt)]
            except OSError:
                pass
    return out


def find_game_dir():
    """Возвращает список найденных установок Cyberpunk 2077."""
    import winreg
    out = []
    # GOG
    try:
        for path in (r"SOFTWARE\GOG.com\Games", r"SOFTWARE\WOW6432Node\GOG.com\Games"):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as gk:
                    i = 0
                    while True:
                        try:
                            sub = winreg.EnumKey(gk, i)
                        except OSError:
                            break
                        i += 1
                        try:
                            with winreg.OpenKey(gk, sub) as sk:
                                p = winreg.QueryValueEx(sk, "path")[0]
                                gid = ""
                                try:
                                    gid = str(winreg.QueryValueEx(sk, "gameID")[0])
                                except OSError:
                                    pass
                                if str(gid) == str(GOG_APP_ID) or valid_game_dir(p):
                                    out.append(p)
                        except OSError:
                            pass
            except OSError:
                pass
    except OSError:
        pass
    # Steam
    for root in _steam_library_roots():
        out.append(os.path.join(root, "steamapps", "common", "Cyberpunk 2077"))
    # Стандартные пути
    out += [
        r"C:\Program Files (x86)\Steam\steamapps\common\Cyberpunk 2077",
        r"C:\Program Files\GOG Galaxy\Games\Cyberpunk 2077",
        r"C:\GOG Games\Cyberpunk 2077",
        os.path.join(os.environ.get("ProgramFiles(x86)") or r"C:\Program Files (x86)",
                     "Steam", "steamapps", "common", "Cyberpunk 2077"),
        os.path.join(os.environ.get("SystemDrive", "C:") + "\\", "GOG Games",
                     "Cyberpunk 2077"),
    ]
    seen, res = set(), []
    for d in out:
        d = os.path.normpath(d)
        if d not in seen and valid_game_dir(d):
            seen.add(d)
            res.append(d)
    return res


# ----------------------------------------------------------------------------
# Распаковка
# ----------------------------------------------------------------------------
def find_7z():
    bundled = os.path.join(os.path.dirname(__file__), "7zip", "7z.exe")
    if os.path.isfile(bundled):
        return bundled
    for p in SEVENZIP_CANDIDATES:
        if os.path.isfile(p):
            return p
    return shutil.which("7z") or shutil.which("7za")


def archive_dest(tmpd, url):
    """Имя временного файла архива с РЕАЛЬНЫМ расширением — Nexus отдаёт
    и .rar/.7z, а extract_archive выбирает распаковщик по расширению."""
    ext = os.path.splitext(urlparse(url).path)[1].lower()
    if ext not in (".zip", ".7z", ".rar"):
        ext = ".zip"
    return os.path.join(tmpd, "mod" + ext)


def extract_archive(src, dest_dir):
    """Распаковывает zip/7z/rar в dest_dir. Сначала пробуем zipfile; любой
    фейл (rar/7z/битый zip) — отдаём 7-Zip, он определяет формат сам."""
    src = os.path.abspath(src)
    try:
        with ZipFile(src) as z:
            for info in z.infolist():
                name = info.filename.replace("\\", "/")
                target = os.path.join(dest_dir, *name.split("/"))
                if name.startswith("/") or any(part == ".." or ":" in part for part in name.split("/")) or not _is_child(dest_dir, target):
                    raise InstallError("Архив содержит путь вне папки распаковки.")
                if info.is_dir() or name.endswith("/"):
                    os.makedirs(target, exist_ok=True)
                    continue
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with z.open(info) as fsrc, open(target, "wb") as fdst:
                    shutil.copyfileobj(fsrc, fdst)
        return dest_dir
    except BadZipFile as ex:
        log("не zip (%s) — пробую 7-Zip: %s" % (ex, os.path.basename(src)))
    sz = find_7z()
    tar = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "tar.exe")
    if sz:
        command = [sz, "x", "-y", "-bso0", "-bsp0", "-o" + dest_dir, src]
    elif os.path.isfile(tar):
        command = [tar, "-xf", src, "-C", dest_dir]
    else:
        raise InstallError("Для распаковки этого формата нужен 7-Zip. ZIP можно установить сразу.")
    rc = subprocess.run(command,
                        capture_output=True, text=True, errors="replace", timeout=300,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if rc.returncode != 0:
        raise InstallError("Не удалось распаковать архив: %s"
                           % (rc.stderr or rc.stdout or "?")[:200])
    return dest_dir


# ----------------------------------------------------------------------------
# Раскладка модов по папкам игры
# ----------------------------------------------------------------------------
_ARCHIVE_EXTS = {".archive", ".xl"}
_TWEAK_EXTS = {".tweak", ".toml", ".yaml", ".yml"}
_ASSET_EXTS = {".json", ".css", ".xml", ".png", ".jpg", ".jpeg", ".webp",
               ".mp3", ".wav", ".ogg", ".dds"}


def scan_loose(relpath, pkg):
    """Раскладывает файлы «россыпью» по назначению.

    relpath — путь внутри пакета (разделители /), pkg — имя пакета.
    Возвращает (dest_rel или None, unknown_bool).
    """
    parts = relpath.split("/")
    top = parts[0].lower() if parts else ""
    ext = os.path.splitext(relpath)[1].lower()
    base = os.path.basename(relpath)
    has_folder = len(parts) > 1

    # 1) архив уже содержит правильную структуру игры
    if top in KNOWN_TOP_DIRS:
        return relpath, False

    # 2) файлы «россыпью» — по расширению
    if ext in _ARCHIVE_EXTS:
        return "archive/pc/mod/" + base, False
    if ext == ".lua":
        return CET_DIR + "/" + pkg + "/" + relpath, False
    if ext == ".reds":
        return "r6/scripts/" + base, False
    if ext in _TWEAK_EXTS:
        return "r6/tweaks/" + base, False
    if ext == ".dll":
        return "red4ext/plugins/" + pkg + "/" + base, False
    if ext == ".ini":
        return "engine/config/platform/pc/" + base, False
    # .json/.png/… рядом с модом — ассеты CET-мода (только внутри папки,
    # root-level readme.txt и подобное считаем неизвестными)
    if has_folder and (ext in _ASSET_EXTS or ext == ".txt"):
        return CET_DIR + "/" + pkg + "/" + relpath, False
    return None, True


_mod_files_lock = threading.RLock()


def _replace_mod_file(source, destination):
    folder = os.path.dirname(destination)
    os.makedirs(folder, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".cybermod-", dir=folder)
    os.close(fd)
    try:
        shutil.copy2(source, temporary)
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


@contextlib.contextmanager
def _mod_file_changes(paths):
    """Keep the previous contents until files and the manifest are committed."""
    scratch = tempfile.mkdtemp(prefix="cybermod_recovery_")
    snapshots, changed = {}, []

    def apply(path, source):
        if source is None:
            os.remove(path)
        else:
            _replace_mod_file(source, path)
        changed.append(path)

    keep_recovery = False
    try:
        for index, path in enumerate(paths):
            if os.path.isfile(path):
                saved = os.path.join(scratch, str(index))
                shutil.copy2(path, saved)
                snapshots[path] = saved
        yield snapshots, apply
    except BaseException:
        failures = []
        for path in reversed(changed):
            try:
                if path in snapshots:
                    _replace_mod_file(snapshots[path], path)
                elif os.path.exists(path):
                    os.remove(path)
            except OSError:
                failures.append(path)
        if failures:
            keep_recovery = True
            with open(os.path.join(scratch, "recovery.json"), "w", encoding="utf-8") as file:
                json.dump({"snapshots": snapshots, "failed_paths": failures}, file, ensure_ascii=False, indent=2)
            raise InstallError("Не удалось полностью откатить операцию. Копии для восстановления: %s" % scratch)
        raise
    finally:
        if not keep_recovery:
            shutil.rmtree(scratch, ignore_errors=True)


def _owned_paths(entries):
    return {_path_key(path) for entry in entries for path in entry.get("files", [])}


def _original_mod_file(token):
    root = os.path.join(CONFIG_DIR, "original-files")
    path = os.path.join(root, token)
    if token != os.path.basename(token) or not _is_child(root, path) or not os.path.isfile(path):
        raise InstallError("Не найдена сохранённая копия исходного файла: %s" % token)
    return path


def _install_mod_files(src_root, game_dir, pairs, record, confirm_replacements=None):
    game_dir = os.path.realpath(game_dir)
    plan = {}
    for rel, dest_rel in pairs:
        src = os.path.realpath(os.path.join(src_root, rel))
        dest = os.path.realpath(os.path.join(game_dir, dest_rel))
        if not _is_child(src_root, src) or not _is_child(game_dir, dest):
            raise InstallError("Файл выходит за пределы папки архива или игры: %s" % dest_rel)
        key = _path_key(dest)
        if key in plan and _path_key(plan[key][0]) != _path_key(src) and _mod_file_hash(plan[key][0]) != _mod_file_hash(src):
            raise InstallError(f"Два файла из архива записываются в один путь {dest_rel}. Проверьте варианты установки.")
        plan[key] = (src, dest)

    with _mod_files_lock:
        entries = load_manifest(strict=True) if record is not None else []
        previous = None
        if record:
            identity = record.get("mod_id") or record.get("local_id")
            previous = next((entry for entry in entries if entry_in_game(entry, game_dir) and (
                (identity and identity == (entry.get("mod_id") or entry.get("local_id"))) or
                (record.get("local_id") and record["local_id"] == entry.get("local_id") and
                 (not record.get("mod_id") or not entry.get("mod_id"))) or
                (not identity and entry.get("name") == record["name"])
            )), None)
        other_entries = [entry for entry in entries if entry is not previous]
        if previous:
            old_id, new_id = previous.get("mod_id"), record.get("mod_id")
            if old_id and new_id and old_id != new_id:
                raise InstallError("Уже установлен другой мод с таким именем: %s" % record["name"])
            if any(not _is_child(game_dir, path) for path in previous.get("files", [])):
                raise InstallError("Этот мод числится в другой папке игры: %s" % record["name"])
        occupied = {_path_key(path): entry.get("name", "другой мод")
                    for entry in other_entries for path in entry.get("files", [])}
        already_owned = _owned_paths([previous]) if previous else set()
        hashes = dict((previous or {}).get("file_hashes", {}))
        originals = dict((previous or {}).get("originals", {}))
        replacements = []
        for key, (src, dest) in plan.items():
            if key in occupied:
                raise InstallError(f"Конфликт с «{occupied[key]}». Общий файл — {os.path.relpath(dest, game_dir)}.")
            if not os.path.isfile(src) or (os.path.lexists(dest) and not os.path.isfile(dest)):
                raise InstallError("Не удалось подготовить файл: %s" % os.path.relpath(dest, game_dir))
            if key in hashes and os.path.isfile(dest) and _mod_file_hash(dest) != hashes[key]:
                raise InstallError("Файл был изменён вне CyberMod: %s" % os.path.relpath(dest, game_dir))
            if (confirm_replacements and key not in already_owned and os.path.isfile(dest)
                    and _mod_file_hash(dest) != _mod_file_hash(src)):
                replacements.append(os.path.relpath(dest, game_dir))

        if replacements and not confirm_replacements(replacements):
            raise InstallAborted("Замена существующих файлов отменена.")

        installed = [dest for _src, dest in plan.values()]
        new_originals = []
        try:
            with _mod_file_changes(installed) as (snapshots, apply):
                for key, (src, dest) in plan.items():
                    if record is not None and key not in already_owned and dest in snapshots:
                        backup_dir = os.path.join(CONFIG_DIR, "original-files")
                        os.makedirs(backup_dir, exist_ok=True)
                        fd, backup_path = tempfile.mkstemp(prefix="original-", dir=backup_dir)
                        os.close(fd)
                        new_originals.append(backup_path)
                        shutil.copy2(snapshots[dest], backup_path)
                        originals[key] = os.path.basename(backup_path)
                    if record is not None:
                        hashes[key] = _mod_file_hash(src)
                    apply(dest, src)
                if record is not None:
                    files = {_path_key(path): path for path in (previous or {}).get("files", [])}
                    files.update({key: dest for key, (_src, dest) in plan.items()})
                    mod_id = record.get("mod_id") or (previous or {}).get("mod_id")
                    save_manifest(other_entries + [{**record, "mod_id": mod_id, "game_dir": game_dir, "files": list(files.values()),
                                                    "originals": originals, "file_hashes": hashes}])
        except BaseException:
            for backup_path in new_originals:
                try:
                    os.remove(backup_path)
                except OSError:
                    pass
            raise
    return installed


def install_extracted(src_dir, game_dir, pkg_name, selections=None,
                      dialog_unknown=None, logfn=None, *, record=None, confirm_replacements=None):
    """Устанавливает содержимое распакованного архива в папку игры.

    selections — выборы FOMOD {group_name: [option_names]} (для FOMOD-архивов).
    dialog_unknown(list) — колбэк для нераспознанных файлов (возвращает bool
    «копировать как есть»); если None, нераспознанные копируются молча.
    record — данные устанавливаемого мода для атомарного обновления манифеста.
    Возвращает {"installed": [abs пути], "unknown": [abs пути]}.
    """
    # FOMOD?
    fomod_xml = find_fomod_config(src_dir)
    if fomod_xml:
        if not selections:
            raise NeedsFOMOD("Архив содержит FOMOD-установщик — нужен выбор вариантов.")
        fomod_source, pairs = _fomod_files(src_dir, selections)
        if not pairs:
            raise InstallError("В выбранных вариантах FOMOD не найдено файлов.")
        installed = _install_mod_files(fomod_source, game_dir, pairs, record, confirm_replacements)
        if logfn:
            logfn("+ fomod  (%d файл(ов))" % len(installed))
        return {"installed": installed, "unknown": []}

    # собираем файлы
    rels = []
    for root, _dirs, files in os.walk(src_dir):
        for f in files:
            rel = os.path.relpath(os.path.join(root, f), src_dir).replace("\\", "/")
            if rel.split("/")[0].lower() in SKIP_TOP_DIRS:
                continue
            rels.append(rel)
    if not rels:
        raise InstallError("Ничего не установлено — архив пуст.")

    # REDmod: map only a package whose own info.json declares a mod name.
    redmod_roots = {}
    for rel in rels:
        if not rel.lower().endswith("info.json") or rel.split("/")[-1].lower() != "info.json":
            continue
        try:
            with open(os.path.join(src_dir, rel), encoding="utf-8-sig") as stream:
                info = json.load(stream)
        except (OSError, ValueError):
            continue
        if isinstance(info, dict) and isinstance(info.get("name"), str) and info["name"].strip():
            directory = rel.rpartition("/")[0]
            folder = directory.rpartition("/")[2] or safe_name(pkg_name)
            redmod_roots[directory] = folder
    pairs = []
    remaining = []
    for rel in rels:
        match = next((r for r in sorted(redmod_roots, key=len, reverse=True)
                      if not r or rel.startswith(r + "/")), None)
        if match is None:
            remaining.append(rel)
        else:
            inside = rel[len(match) + 1:] if match else rel
            pairs.append((rel, "mods/" + redmod_roots[match] + "/" + inside))

    # один общий корневой префикс (например CoolMod/…) — убираем, он станет
    # именем пакета внутри CET/red4ext
    pkg = safe_name(pkg_name)
    rels = remaining
    tops = {r.split("/")[0] for r in rels}
    top = tops.copy().pop() if len(tops) == 1 else None
    if top and top.lower() not in KNOWN_TOP_DIRS and "/" in rels[0]:
        pkg = safe_name(top)
        file_map = [(r, r.split("/", 1)[1]) for r in rels if "/" in r]
    else:
        file_map = [(r, r) for r in rels]

    unknown_rels = []
    for orig_rel, rel in file_map:
        dest_rel, unk = scan_loose(rel, pkg)
        if unk:
            unknown_rels.append(orig_rel)
        else:
            pairs.append((orig_rel, dest_rel))
    unknown_pairs = []
    if unknown_rels and (dialog_unknown is None or dialog_unknown(unknown_rels)):
        unknown_pairs = [(rel, rel) for rel in unknown_rels]
    if not pairs and not unknown_pairs:
        raise InstallError("Ничего не установлено — архив не похож на мод для CP2077.")
    done = _install_mod_files(src_dir, game_dir, pairs + unknown_pairs, record, confirm_replacements)
    unknown_paths = {_path_key(os.path.join(game_dir, dest)) for _src, dest in unknown_pairs}
    unknown_files = [path for path in done if _path_key(path) in unknown_paths]
    if logfn:
        logfn("+ скопировано «как есть»: %d" % len(unknown_files))
    return {"installed": done, "unknown": unknown_files}


# ----------------------------------------------------------------------------
# FOMOD
# ----------------------------------------------------------------------------
def find_fomod_config(src_dir):
    for root, dirs, files in os.walk(src_dir):
        for f in files:
            if f.lower() == "moduleconfig.xml" and "fomod" in root.lower():
                return os.path.join(root, f)
    return None


def _fomod_root(xml_path):
    """Парсит ModuleConfig.xml и срезает namespace (FOMOD-xml может его иметь)."""
    root = ET.parse(xml_path).getroot()
    for el in root.iter():
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    return root


def parse_fomod(xml_path):
    """Разбирает ModuleConfig.xml → список шагов:
    [{"name": str, "groups": [{"name": str, "type": str, "options": [...]}]}]
    """
    try:
        root = _fomod_root(xml_path)
    except ET.ParseError as ex:
        raise InstallError("Не удалось разобрать FOMOD-установщик: %s" % ex)
    steps = []
    for st in root.findall("./installSteps/installStep"):
        g = {"name": st.get("name") or st.findtext("name") or "Шаг", "groups": []}
        ofs = st.find("./optionalFileGroups")
        if ofs is not None:
            for gr in ofs.findall("group"):
                opts = []
                for op in gr.findall("./options/option"):
                    oname = op.get("name") or op.findtext("name") or "опция"
                    opts.append({"name": oname,
                                 "desc": strip_html(op.findtext("description") or ""),
                                 "default": (op.get("defaultType") == "Default")})
                g["groups"].append({
                    "name": gr.get("name") or gr.findtext("name") or "группа",
                    "type": gr.findtext("type") or "SelectExactlyOne",
                    "options": opts,
                })
        steps.append(g)
    return steps


def default_fomod_selections(steps):
    """Дефолтный выбор: Default-опция для одиночных, все — для SelectAll."""
    sel = {}
    for st in steps:
        for gr in st["groups"]:
            names = [o["name"] for o in gr["options"]]
            if gr["type"] == "SelectAll":
                sel[gr["name"]] = names
            elif gr["type"] in ("SelectExactlyOne", "SelectAtMostOne"):
                d = [o["name"] for o in gr["options"] if o.get("default")]
                sel[gr["name"]] = d[:1] or names[:1]
            else:  # SelectAny
                sel[gr["name"]] = [o["name"] for o in gr["options"] if o.get("default")]
    return sel


def _glob_to_re(pat):
    out = ""
    for ch in pat.lower():
        if ch == "*":
            out += ".*"
        elif ch == "?":
            out += "."
        else:
            out += re.escape(ch)
    return "^" + out + "$"


def _collect_fomod_files(src_root, source, destination, plan):
    """Добавляет в план файлы FOMOD-опции (файл, папка или маска)."""
    source = (source or "").replace("\\", "/").strip("/")
    destination = (destination or source).replace("\\", "/").strip("/")
    if not source:
        return
    src_base = os.path.join(src_root, *source.split("/"))
    if not _is_child(src_root, src_base):
        raise InstallError("Файл FOMOD выходит за пределы архива: %s" % source)
    has_mask = any(ch in source for ch in "*?[")
    pairs = []
    if has_mask:
        parent = os.path.dirname(src_base)
        if not os.path.isdir(parent):
            log("! маска не нашла файлов: %s" % source)
            return
        pattern = _glob_to_re(os.path.basename(source))
        matches = [m for m in os.listdir(parent) if re.match(pattern, m.lower())]
        if not matches:
            log("! маска не нашла файлов: %s" % source)
            return
        for m in matches:
            f = os.path.join(parent, m)
            if os.path.isfile(f):
                pairs.append((f, destination + "/" + m))
    elif os.path.isfile(src_base):
        pairs.append((src_base, destination + "/" + os.path.basename(src_base)))
    elif os.path.isdir(src_base):
        for r, _d, fs in os.walk(src_base):
            for fn in fs:
                f = os.path.join(r, fn)
                rel = os.path.relpath(f, src_base).replace("\\", "/")
                pairs.append((f, destination + "/" + rel))
    else:
        log("! не найдено (пропускаю): %s" % source)
        return
    plan.extend((os.path.relpath(f, src_root), dest_rel) for f, dest_rel in pairs)


def _fomod_files(src_dir, selections):
    """Выбирает файлы FOMOD до записи в папку игры."""
    xml_path = find_fomod_config(src_dir)
    root = _fomod_root(xml_path)
    src_root = os.path.dirname(os.path.dirname(xml_path)) or src_dir
    plan = []
    # обязательные файлы
    req = root.find("./requiredInstallFiles")
    if req is not None:
        for fl in req.findall("file"):
            _collect_fomod_files(src_root,
                          fl.get("source") or fl.findtext("source"),
                          fl.get("destination") or fl.findtext("destination"),
                          plan)
    # выбранные опции по шагам
    for st_el in root.findall("./installSteps/installStep"):
        ofs = st_el.find("./optionalFileGroups")
        if ofs is None:
            continue
        for gr_el in ofs.findall("group"):
            gname = gr_el.get("name") or gr_el.findtext("name") or "группа"
            chosen = selections.get(gname, [])
            for op_el in gr_el.findall("./options/option"):
                oname = op_el.get("name") or op_el.findtext("name")
                if oname not in chosen:
                    continue
                for fl in op_el.findall("./files/file"):
                    _collect_fomod_files(src_root,
                                  fl.get("source") or fl.findtext("source"),
                                  fl.get("destination") or fl.findtext("destination"),
                                  plan)
                log("+ вариант: %s" % oname)
    return src_root, plan


# ----------------------------------------------------------------------------
# nxm:// протокол
# ----------------------------------------------------------------------------
def parse_nxm_url(url):
    """nxm://cyberpunk2077/mods/1234/files/5678?key=..&expires=..&user_id=.."""
    p = urlparse(url)
    if p.scheme != "nxm" or not p.netloc:
        raise ValueError("Нужна ссылка Nexus вида nxm://.")
    m = re.fullmatch(r"/mods/(\d+)/files/(\d+)/?", p.path or "")
    if not m:
        raise ValueError("В ссылке Nexus отсутствует идентификатор мода или файла.")
    q = parse_qs(p.query or "")
    return {
        "game": p.netloc,
        "mod_id": int(m.group(1)),
        "file_id": int(m.group(2)),
        "key": (q.get("key") or [""])[0],
        "expires": (q.get("expires") or [""])[0],
        "user_id": (q.get("user_id") or [""])[0],
    }


def parse_manual_nexus_link(value):
    value = value.strip()
    if not value:
        return None, None
    if re.fullmatch(r"[1-9][0-9]{0,9}", value):
        return int(value), None
    try:
        link = urlparse(value)
        match = re.fullmatch(r"/cyberpunk2077/mods/([1-9][0-9]{0,9})/?", link.path, re.I)
        if link.scheme == "https" and link.netloc.lower() in ("nexusmods.com", "www.nexusmods.com") and match:
            file_id = parse_qs(link.query).get("file_id", [""])[0]
            return int(match[1]), int(file_id) if re.fullmatch(r"[1-9][0-9]{0,9}", file_id) else None
    except ValueError:
        pass
    raise ValueError("Вставьте ссылку на страницу мода Cyberpunk 2077 на Nexus Mods.")


def _nxm_command():
    if getattr(sys, "frozen", False):
        return '"%s" --register-nxm "%%1"' % sys.executable
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    launcher = pyw if os.path.isfile(pyw) else sys.executable
    return '"%s" "%s" --register-nxm "%%1"' % (launcher, os.path.abspath(__file__))


NXM_CLASS = r"Software\Classes\nxm"
NXM_COMMAND_KEY = NXM_CLASS + r"\shell\open\command"


def _registry_value(root, path, name=""):
    import winreg
    try:
        with winreg.OpenKey(root, path) as key:
            return winreg.QueryValueEx(key, name)[0]
    except FileNotFoundError:
        return None


def _set_nxm_registry(path, name, value):
    import winreg
    if value is None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, name)
        except FileNotFoundError:
            pass
    else:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)


def register_nxm_handler(cfg):
    import winreg
    if ISOLATED_PROFILE:
        raise InstallError("Изолированный профиль не меняет обработчик Windows.")
    current = _registry_value(winreg.HKEY_CURRENT_USER, NXM_COMMAND_KEY)
    if not _nxm_cmd_ok(current):
        cfg["previous_nxm"] = {
            "command": current,
            "name": _registry_value(winreg.HKEY_CURRENT_USER, NXM_CLASS),
            "protocol": _registry_value(winreg.HKEY_CURRENT_USER, NXM_CLASS, "URL Protocol"),
        }
        save_config(cfg)
    _set_nxm_registry(NXM_CLASS, "", "URL:CyberMod Desktop Nexus Protocol")
    _set_nxm_registry(NXM_CLASS, "URL Protocol", "")
    _set_nxm_registry(NXM_COMMAND_KEY, "", _nxm_command())


def restore_nxm_handler():
    import winreg
    if ISOLATED_PROFILE or not _nxm_cmd_ok(_registry_value(winreg.HKEY_CURRENT_USER, NXM_COMMAND_KEY)):
        return
    cfg = load_config()
    previous = cfg.get("previous_nxm") or {}
    _set_nxm_registry(NXM_COMMAND_KEY, "", previous.get("command"))
    _set_nxm_registry(NXM_CLASS, "URL Protocol", previous.get("protocol"))
    _set_nxm_registry(NXM_CLASS, "", previous.get("name"))
    cfg.pop("previous_nxm", None)
    save_config(cfg)


def _nxm_cmd_ok(cmd):
    return isinstance(cmd, str) and cmd.casefold() == _nxm_command().casefold()


def nxm_handler_registered():
    import winreg
    try:
        choice = _registry_value(winreg.HKEY_CURRENT_USER,
                                 r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\nxm\UserChoice", "ProgId")
        command = _registry_value(winreg.HKEY_CLASSES_ROOT, (choice or "nxm") + r"\shell\open\command")
        return _nxm_cmd_ok(command)
    except OSError:
        return False


def pick_free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def profile_mutex():
    """Serialize application startup for this Windows user and data directory."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    signature = hashlib.sha256(os.fsencode(_path_key(CONFIG_DIR))).hexdigest()
    handle = kernel.CreateMutexW(None, False, "Local\\CyberModDesktop-" + signature)
    error = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(error)
    return handle, error != 183


def _local_call(route, timeout):
    cfg = load_config()
    port, token = cfg.get("nxm_port"), cfg.get("nxm_token")
    if not port or not token:
        return False
    req = Request(f"http://127.0.0.1:{int(port)}{route}", headers={"X-CyberMod-Profile": token})
    with urlopen(req, timeout=timeout) as response:
        return response.status == 200 and response.read(32) == b"CyberMod Desktop"


def forward_nxm_url(url, retries=6):
    """Новый процесс пересылает nxm:// ссылку запущенному экземпляру
    (с ретраями на случай, когда тот ещё поднимается)."""
    for _ in range(retries):
        try:
            if _local_call("/nxm?url=" + quote(url, safe=""), 1):
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def instance_alive():
    """Проверка: есть ли уже запущенный CyberMod (слушатель на порту из конфига)."""
    try:
        return _local_call("/ping", 1)
    except Exception:
        return False


class _NXMHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _serve(self):
        try:
            if not hmac.compare_digest(self.headers.get("X-CyberMod-Profile", ""), self.server.profile_token):
                self.send_error(403)
                return
            path = urlparse(self.path).path
            if path == "/nxm":
                qs = parse_qs(urlparse(self.path).query)
                url = (qs.get("url") or [""])[0]
                if parse_nxm_url(url)["game"].casefold() != GAME_DOMAIN:
                    self.send_error(400)
                    return
                self.server.on_url(url)
            elif path == "/focus":
                self.server.on_url(None)
            elif path != "/ping":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"CyberMod Desktop")
        except ValueError:
            self.send_error(400)
        except Exception:
            try:
                self.send_response(500)
                self.end_headers()
            except Exception:
                pass

    do_GET = _serve
    do_POST = _serve


def start_nxm_listener(port, on_url, token):
    """Слушает 127.0.0.1:port/nxm?url=... в фоне. Возвращает сервер или None."""
    try:
        srv = HTTPServer(("127.0.0.1", port), _NXMHandler)
        srv.on_url = on_url
        srv.profile_token = token
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        return srv
    except OSError as ex:
        log("nxm listener failed: %s" % ex)
        return None


# ----------------------------------------------------------------------------
# Светящийся индикатор
# ----------------------------------------------------------------------------
class GlowDot(tk.Canvas):
    """Кружок-индикатор: ok → мигает зелёным, warn → янтарный, bad → красный."""

    COLORS = {"ok": (GREEN, GREEN_D), "warn": (AMBER, AMBER),
              "bad": (RED, RED), "off": (OFF, OFF)}

    def __init__(self, master, size=14):
        super().__init__(master, width=size, height=size, bg=master["bg"],
                         highlightthickness=0)
        self.oid = self.create_oval(2, 2, size - 2, size - 2, fill=OFF, outline="")
        self.state = "off"
        self._on = True

    def set_state(self, st):
        self.state = st if st in self.COLORS else "off"
        self._paint(True)

    def _paint(self, on):
        self.itemconfig(self.oid, fill=self.COLORS[self.state][0 if on else 1])

    def pulse(self):
        if self.state == "ok":
            self._on = not self._on
            self._paint(self._on)


# ----------------------------------------------------------------------------
# Главное окно
# ----------------------------------------------------------------------------
class App:
    def __init__(self, root, initial_nxm=None):
        self.root = root
        self.cfg = load_config()
        self.api = NexusAPI(self.cfg["api_keys"])
        self.nxm_q = deque([initial_nxm] if initial_nxm else [])
        self.ui_q = deque()
        self.waiting_for = None
        self.active_install = False
        self.external_links = deque()
        self.recent_links = deque(maxlen=64)
        self.retry_plan = []
        self._game_process = None
        self._game_launching = False
        self._last_game_launch = None
        self.rows = []                # строки каталога (dict)
        self._rows_by_id = {}
        self._visible_entries = {}
        self._present_counts = []
        self._catalog_installed_ids = set()
        self._loader_files = {}
        self._inventory_directory = None
        self._inventory_revision = 0
        self._scan_cancel = None
        self._scan_report = None
        self.desc_cache = OrderedDict()
        self.cat_names = {str(key): name for key, name in (self.cfg.get("cat_names") or {}).items()}
        self._catalog_cache = load_catalog_cache()
        self._catalog_cache_job = None
        self._catalog_scroll_job = None
        self._catalog_page_retry = False
        self._catalog_serial = 0
        self._catalog_pending = None
        self._catalog_total = None
        self._search_terms = ""
        self._checking_keys = set()
        self._loading_categories = False
        self._cur_kind = "updated"
        self._page_kind = None     # текущий список для кнопки «Ещё»
        self._page_offset = 0      # следующая страница v2 (0 = нет пагинации)
        self._desc_job = None
        self._desc_pending = set()
        self._desc_selection = None
        self._cover_cache = OrderedDict()
        self._cover_pending = set()
        self._cover_slots = threading.BoundedSemaphore(2)
        self._translated_text = None
        self.nxm_srv = None
        with open(os.path.join(os.path.dirname(__file__), "cybermod.png"), "rb") as icon:
            self._icon = tk.PhotoImage(master=self.root, data=icon.read())
        self.root.iconphoto(True, self._icon)
        self.root.title(f"{APP_NAME} {APP_VERSION} — моды для Cyberpunk 2077")
        self.root.geometry("%dx%d" % (min(1230, self.root.winfo_screenwidth()-36), min(790, self.root.winfo_screenheight()-90)))
        self.root.minsize(940, 620)
        self.root.configure(bg=BG)
        dark_caption(self.root)
        self._style()
        self._build()
        self._poll()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._bg_boot()
        self._fill_installed()
        if not self.cfg.get("setup_complete"):
            if self._setup_ready():
                self.cfg["setup_complete"] = True
                save_config(self.cfg)
            else:
                self.root.after_idle(self._first_run)
        self._update_indicators()
        self.root.after_idle(self.refresh_all)

    def _setup_ready(self):
        return valid_game_dir(self.cfg.get("game_dir")) and any(
            entry.get("valid") for entry in self.cfg["api_keys"])

    def _first_run(self):
        if not self.root.winfo_ismapped():
            self.root.after(60, self._first_run)
            return
        win = Toplevel(self.root)
        win.withdraw()
        win.title("Капри на связи · Первый запуск")
        dark_caption(win)
        win.bind("<Map>", lambda event: log("Окно первого запуска показано.")
                 if event.widget is win else None, add="+")
        win.configure(bg=BG, padx=20, pady=20)
        win.transient(self.root)
        win.resizable(False, False)
        liaison_card, liaison = surface(win, padding=(12, 10))
        liaison_card.grid(row=0, column=0, sticky="ns", padx=(0, 16))
        welcome_badge(liaison).pack(padx=8, pady=(10, 0))
        tk.Label(liaison, text="КАПРИ", bg=PANEL, fg=TEXT,
                 font=(DISPLAY_FONT, 14, "bold")).pack(pady=(1, 12))
        content = tk.Frame(win, bg=BG, width=425)
        content.grid(row=0, column=1, sticky="nsew")
        step = tk.Label(content, bg=BG, fg=CYAN, anchor="w", font=(MONO_FONT, 10))
        step.pack(fill="x")
        title = tk.Label(content, bg=BG, fg=TEXT, font=(DISPLAY_FONT, 20, "bold"),
                         anchor="w", justify="left", wraplength=423)
        title.pack(fill="x", pady=(5, 11))
        body = tk.Label(content, bg=BG, fg=TEXT, justify="left", wraplength=423, anchor="w")
        body.pack(fill="x")
        fields = tk.Frame(content, bg=BG)
        fields.pack(fill="x", pady=10)
        note = tk.Label(content, bg=BG, fg=AMBER, justify="left", wraplength=423, anchor="w")
        note.pack(fill="x")
        footer = tk.Frame(win, bg=PANEL, padx=10, pady=8, highlightbackground=BORDER, highlightthickness=1)
        footer.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(16, 0))
        later = ttk.Button(footer, text="Позже", command=win.destroy)
        later.pack(side="left")

        def open_archive_tab():
            self.cfg["setup_complete"] = True
            save_config(self.cfg)
            win.destroy()
            self._open_manual_install()

        ttk.Button(footer, text="У меня есть архив", command=open_archive_tab).pack(side="left", padx=(8, 0))
        action = ttk.Button(footer, style="Accent.TButton")
        action.pack(side="right")

        def page(number, heading, description, button, command):
            for child in fields.winfo_children():
                child.destroy()
            step.configure(text="Первый запуск  ·  %d из 3" % number)
            title.configure(text=heading)
            body.configure(text=description)
            note.configure(text="")
            action.configure(text=button, command=command, state="normal")

        def finish():
            if not self._setup_ready():
                if not any(e.get("valid") for e in self.cfg["api_keys"]):
                    enter_key()
                else:
                    note.configure(text="Выберите папку, в которой находится bin/x64/Cyberpunk2077.exe.")
                return
            self.cfg["setup_complete"] = True
            try:
                save_config(self.cfg)
            except OSError:
                self.cfg.pop("setup_complete", None)
                note.configure(text="Не удалось сохранить настройки. Попробуйте ещё раз.")
                return
            page(3, "Канал чист. Ты в сети!",
                 "Откройте каталог и выберите мод. Для бесплатного Nexus подтвердите загрузки в браузере. Ссылки должен принимать CyberMod Desktop.",
                 "В каталог", win.destroy)
            ttk.Button(fields, text="Подключить ссылки Nexus…", command=self._enable_nxm).pack(anchor="w")
            later.pack_forget()
            step.configure(text="Настройка завершена")
            self.refresh_all()

        def game():
            page(3, "Папка Cyberpunk 2077",
                 "Ключ принят. Последний узел, чум. Проверь путь к игре внизу. Если он пустой или ведёт не туда, выбери папку Cyberpunk 2077 и жми «Завершить».",
                 "Завершить", finish)
            def choose():
                self._choose_game_dir(parent=win)
                show_path()
            def show_path():
                note.configure(text=self.cfg.get("game_dir") or "Папка игры пока не выбрана.")
            ttk.Button(fields, text="Выбрать папку игры…", command=choose).pack(anchor="w")
            ttk.Button(fields, text="Найти установленную игру", command=lambda: self.run_bg(
                self._worker_detect_game, False, show_path)).pack(anchor="w", pady=(6, 0))
            show_path()

        def enter_key():
            page(2, "Вставьте ключ в CyberMod",
                 "Есть контакт. Скопируй ключ на Nexus, нажми «Вставить», затем «Проверить ключ». Дальше моя очередь.",
                 "Проверить ключ", lambda: check())
            entry = ttk.Entry(fields, show="•", width=32)
            entry.pack(side="left", fill="x", expand=True)
            entry.focus_set()

            def paste_key():
                try:
                    value = win.clipboard_get().strip()
                except tk.TclError:
                    value = ""
                if not value:
                    note.configure(text="Не удалось прочитать ключ из буфера обмена. Скопируй ключ на Nexus и нажми «Вставить» ещё раз.")
                    return
                entry.delete(0, "end")
                entry.insert(0, value)
                entry.focus_set()
                note.configure(text="")

            def paste_shortcut(event):
                # Windows uses the same virtual key for V across keyboard layouts.
                if event.keycode == 0x56:
                    paste_key()
                    return "break"

            entry.bind("<Control-KeyPress>", paste_shortcut)
            paste_button = ttk.Button(fields, text="Вставить", command=paste_key)
            paste_button.pack(side="left", padx=(8, 0))

            def checked(result):
                if not win.winfo_exists():
                    return
                action.configure(state="normal")
                entry.configure(state="normal")
                paste_button.configure(state="normal")
                if not result.get("valid"):
                    note.configure(text="Nexus не подтвердил ключ. Проверьте подключение и скопируйте ключ ещё раз.")
                    return
                keys = self.cfg["api_keys"]
                existing = next((e for e in keys if e["key"] == result["key"]), None)
                if existing is None:
                    keys.append(result)
                else:
                    existing.update(result)
                game()

            def check():
                value = entry.get().strip()
                if not value:
                    note.configure(text="Сначала вставьте персональный ключ.")
                    return
                action.configure(state="disabled")
                entry.configure(state="disabled")
                paste_button.configure(state="disabled")
                note.configure(text="Проверяем ключ…")
                def validate():
                    self.ui_request(checked, NexusAPI.validate({"key": value}))
                self.run_bg(validate)

        if any(e.get("valid") for e in self.cfg["api_keys"]):
            game()
        else:
            page(1, "Получите ключ Nexus Mods",
                 "Капри на связи. Открой страницу ключей Nexus, войди в аккаунт и нажми Ctrl+End. Под списком Integrations найди блок Personal API Key. Если ключа ещё нет, нажми Request Api Key в этом блоке. Скопируй ключ и возвращайся.",
                 "Ключ скопирован", enter_key)
            ttk.Button(fields, text="Открыть страницу ключей Nexus",
                       command=lambda: open_nexus_page(API_KEYS_URL)).pack(anchor="w")
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_reqwidth()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - win.winfo_reqheight()) // 2
        win.geometry(f"+{max(0, x)}+{max(0, y)}")
        win.deiconify()
        win.grab_set()

    def on_close(self):
        if self.active_install:
            self.status("Установка ещё идёт. Завершите её или отмените ожидание на вкладке «Установка».")
            return
        if self._scan_cancel:
            self._scan_cancel.set()
        try:
            if self.nxm_srv:
                self.nxm_srv.shutdown()
                self.nxm_srv.server_close()
        except Exception:
            pass
        self.root.destroy()

    # ------------------------------------------------------------- threading
    def run_bg(self, fn, *args):
        threading.Thread(target=self._bg_wrap, args=(fn,) + args, daemon=True).start()

    def _bg_wrap(self, fn, *args):
        try:
            fn(*args)
        except Exception:
            log(traceback.format_exc())
            self.ui_request(self.status, "❌ Ошибка: %s" % sys.exc_info()[1])

    def ui_request(self, fn, *args):
        """Запрос к GUI из фонового потока. Возвращает ответ (или None)."""
        if threading.current_thread() is threading.main_thread():
            return fn(*args)
        holder = {"done": False, "res": None}
        ev = threading.Event()

        def run():
            try:
                holder["res"] = fn(*args)
            finally:
                holder["done"] = True
                ev.set()

        self.ui_q.append(run)
        ev.wait(180)
        return holder["res"]

    def _poll(self):
        deadline = time.monotonic() + 0.008
        while self.ui_q and time.monotonic() < deadline:
            try:
                self.ui_q.popleft()()
            except Exception:
                log(traceback.format_exc())
        while self.nxm_q:
            url = self.nxm_q.popleft()
            if url is None:
                self.root.deiconify()
                self.root.lift()
                self.root.focus_force()
            else:
                self._on_nxm_url(url)
        self.root.after(30, self._poll)

    def _pulse(self):
        for d in self.dots.values():
            d.pulse()
        for d in self.dots2.values():
            d.pulse()
        self.root.after(650, self._pulse)

    # ------------------------------------------------------------------ стиль
    def _style(self):
        st = ttk.Style(self.root)
        st.theme_use("clam")
        f = tkfont.nametofont("TkDefaultFont")
        f.configure(family=BODY_FONT, size=10)
        self.root.option_add("*Font", f)
        st.configure(".", background=PANEL, foreground=TEXT, bordercolor=BORDER,
                     lightcolor=PANEL, darkcolor=BG, troughcolor=PANEL2,
                     focuscolor=CYAN, selectbackground=SELECT,
                     selectforeground=TEXT)
        st.configure("TNotebook", background=BG, borderwidth=0, padding=0, tabmargins=(0, 1, 0, 10))
        style_controls(st, self.root)
        st.configure("Horizontal.TProgressbar", background=CYAN, troughcolor=PANEL2,
                     bordercolor=BORDER, lightcolor=CYAN, darkcolor=CYAN, thickness=8)
        st.configure("Treeview", background=PANEL, fieldbackground=FIELD,
                     foreground=TEXT, rowheight=max(30, int(self.root.winfo_fpixels("0.35i"))),
                     borderwidth=0, bordercolor=PANEL, relief="flat")
        st.map("Treeview", background=[("selected", SELECT)],
               foreground=[("selected", "#bafff6")])
        st.configure("Treeview.Heading", background=PANEL2, foreground="#b6e9f6",
                     bordercolor=PANEL2, lightcolor=PANEL2, darkcolor=PANEL2, relief="flat",
                     padding=(9, 8), font=(BODY_FONT, 9, "bold"))
        st.map("Treeview.Heading", background=[("active", SELECT)])
        for orientation in ("Vertical", "Horizontal"):
            name = f"{orientation}.TScrollbar"
            st.configure(name, background="#476387", troughcolor=FIELD, bordercolor=FIELD,
                         lightcolor="#476387", darkcolor="#476387", arrowcolor=MUTED,
                         arrowsize=12, borderwidth=0)
            st.map(name, background=[("active", "#5a6690"), ("pressed", "#5b8e9f")])
        st.configure("TPanedwindow", background=BG, bordercolor=BG)
        st.configure("TCheckbutton", background=PANEL, foreground=TEXT, focuscolor=CYAN)
        st.map("TCheckbutton", foreground=[("selected", CYAN)],
               background=[("active", PANEL)])
        st.configure("TRadiobutton", background=PANEL, foreground=TEXT, focuscolor=YELLOW)
        st.map("TRadiobutton", foreground=[("selected", CYAN)],
               background=[("active", PANEL)])
        st.configure("TCombobox", fieldbackground=PANEL2, foreground=TEXT,
                     bordercolor=BORDER, arrowcolor=CYAN,
                     selectbackground=SELECT, selectforeground=TEXT)
        st.map("TCombobox", fieldbackground=[("readonly", PANEL2)])
        self.root.option_add("*TCombobox*Listbox.background", PANEL2)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", SELECT)
        self.root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")

    # ------------------------------------------------------------- интерфейс
    def _build(self):
        self.backdrop = tk.PhotoImage(master=self.root, data=(ASSETS / "neon_backdrop.png").read_bytes(), format="png")
        add_backdrop(self.root, self.backdrop)
        CityHeader(self.root, APP_VERSION).pack(fill="x", padx=18, pady=(9, 0))
        toolbar, row1 = surface(self.root, padding=(12, 6))
        toolbar.pack(fill="x", padx=18, pady=(6, 8))
        self.ind = tk.Frame(row1, bg=PANEL)
        self.ind.pack(side="left")
        self.dots, self.dot_lbl = {}, {}
        for key, text in [("keys", "Nexus"), ("premium", "Премиум"),
                          ("game", "Игра"), ("nxm", "Ссылки Nexus"), ("net", "Сеть")]:
            cell = tk.Frame(self.ind, bg=PANEL)
            cell.pack(side="left", padx=8)
            d = GlowDot(cell)
            d.pack(side="left")
            lbl = tk.Label(cell, text=text, bg=PANEL, fg=MUTED, font=(BODY_FONT, 10))
            lbl.pack(side="left", padx=(4, 0))
            self.dots[key], self.dot_lbl[key] = d, lbl

        ttk.Button(row1, text="Запустить игру", style="Launch.TButton",
                   command=self._launch_game).pack(side="right", padx=(8, 0))
        self.btn_refresh = ttk.Button(row1, text="Обновить каталог", style="Compact.TButton",
                                      command=lambda: self.refresh_all(force=True))
        self.btn_refresh.pack(side="right")

        # ── статус-бар (пакуем ДО вкладок, чтобы место гарантировано) ─────
        footer, sb = surface(self.root, padding=(13, 4))
        footer.pack(fill="x", side="bottom", padx=18, pady=(0, 8))
        self.status_var = tk.StringVar(value="Готово")
        tk.Label(sb, textvariable=self.status_var, bg=PANEL, fg=MUTED,
                 anchor="w").pack(side="left", fill="x", expand=True, pady=2)
        self.nxm_lbl = tk.Label(sb, text="", bg=PANEL, fg=CYAN)
        self.nxm_lbl.pack(side="right", padx=8)

        # ── вкладки ──────────────────────────────────────────────────────
        self.nb = ttk.Notebook(self.root)
        self.nb.pack(fill="both", expand=True, padx=18, pady=(0, 10))
        self.nb.enable_traversal()

        # Каталог: дерево слева + описание справа
        tab_cat = self._page()
        self.nb.add(tab_cat, text="Каталог", underline=0)
        self.filters, filters = surface(tab_cat, padding=(12, 8))
        self.filters.pack(fill="x", pady=(0, 10))
        filters.columnconfigure(1, weight=1, minsize=65)
        tk.Label(filters, text="Поиск", bg=PANEL, fg=MUTED,
                 font=(BODY_FONT, 9, "bold")).grid(row=0, column=0, padx=(0, 6))
        self.search_var = tk.StringVar()
        se = ttk.Entry(filters, textvariable=self.search_var, width=16)
        se.grid(row=0, column=1, sticky="ew")
        se.bind("<Return>", self._do_search)
        ttk.Button(filters, text="Найти", style="Compact.TButton",
                   command=self._do_search).grid(row=0, column=2, padx=(5, 10))

        self.cat_buttons = {}
        for column, kind in enumerate(CATALOG_LISTS, 3):
            b = ttk.Button(filters, text=CATALOG_LISTS[kind][0], style="Filter.TButton",
                           command=lambda k=kind: self._fetch_catalog(k))
            b.grid(row=0, column=column, padx=2)
            self.cat_buttons[kind] = b
        self.btn_more = ttk.Button(filters, text="Ещё", style="Compact.TButton", command=self._load_more,
                                   state="disabled")
        self.btn_more.grid(row=0, column=3 + len(CATALOG_LISTS), padx=(2, 0))

        self.catalog_pan = pan = tk.PanedWindow(tab_cat, orient="horizontal", bg=BG,
                                              borderwidth=0, sashwidth=10, sashrelief="flat",
                                              sashcursor="sb_h_double_arrow")
        pan.pack(fill="both", expand=True)
        left_card, left = surface(pan, padding=(9, 9, 9, 7))
        right_card, right = surface(pan, padding=(12, 10))
        self.catalog_list = left_card
        self._expanded = False
        pan.add(left_card, width=570, minsize=260, stretch="always")
        pan.add(right_card, width=600, minsize=360, stretch="always")

        self.tree = ttk.Treeview(left, columns=COLS, show="headings")
        headings = {"name": ("Мод", 185), "author": ("Автор", 92),
                    "version": ("Версия", 67), "endorse": ("👍", 55),
                    "downloads": ("Загрузки", 82), "updated": ("Обновлён", 80),
                    "category": ("Категория", 120)}
        for c in COLS:
            t, w = headings[c]
            self.tree.heading(c, text=t, anchor="w")
            self.tree.column(c, width=w, anchor="w", stretch=(c == "name"))
        self.sum_lbl = tk.Label(left, text="", bg=PANEL, fg=MUTED, anchor="w", font=(BODY_FONT, 9))
        self.sum_lbl.pack(side="bottom", fill="x", padx=4, pady=(6, 1))
        self.tree.configure(displaycolumns=("name", "author", "version", "downloads"))
        self.tree.column("name", minwidth=118)
        ysb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=lambda first, last: self._catalog_scrolled(ysb, first, last))
        ysb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.tag_configure("odd", background=PANEL)
        self.tree.tag_configure("even", background=FIELD)
        self.tree.tag_configure("inst", foreground=CYAN)
        self.tree.bind("<Configure>", self._fit_columns)
        self.tree.bind("<<TreeviewSelect>>", self._on_select_mod)
        self.tree.bind("<Double-1>", lambda e: self._install_selected())
        self.tree.bind("<Map>", lambda _event: self._schedule_catalog_page(), add="+")



        # The toolbar and install actions stay outside the scrolling document.
        dhead = tk.Frame(right, bg=PANEL)
        dhead.pack(fill="x", pady=(0, 8))
        self.expand_btn = ttk.Button(dhead, text="Развернуть", style="Compact.TButton",
                                     command=self._toggle_reader, state="disabled")
        self.expand_btn.pack(side="left")
        self.tr_lang = tk.StringVar(
            value=self.cfg.get("translate_lang")
            if self.cfg.get("translate_lang") in TR_LANGS else "РУС")
        self.tr_combo = ttk.Combobox(dhead, textvariable=self.tr_lang,
                                     values=list(TR_LANGS), state="readonly",
                                     width=5, font=("Segoe UI", 8))
        self.tr_combo.pack(side="right")
        self.tr_combo.bind("<<ComboboxSelected>>", self._tr_lang_changed)
        self.tr_btn = ttk.Button(dhead, text="Перевод", width=10, style="Compact.TButton", state="disabled",
                                 command=self._on_translate_click)
        self.tr_btn.pack(side="right", padx=(0, 4))
        self._tr_state = False        # False = показан оригинал
        self._tr_pending = None       # (mod_id, код_языка) в процессе перевода
        brow = tk.Frame(right, bg=PANEL)
        brow.pack(side="bottom", fill="x", pady=(9, 0))
        self.mod_actions = (
            ttk.Button(brow, text="Установить с зависимостями", style="Accent.TButton", command=self._install_chain),
            ttk.Button(brow, text="Выбрать файл…", command=lambda: self._install_selected(choose_file=True)),
            ttk.Button(brow, text="На Nexus", style="Pink.TButton", command=self._open_in_browser))
        self._action_layout = None
        self._fit_actions(brow, 0)
        brow.bind("<Configure>", lambda event: self._fit_actions(brow, event.width))
        self.reader = ModReader(right, open_nexus_page)
        self.desc_txt = self.reader.text
        self.root.bind("<Escape>", lambda _: self._collapse_reader(), add="+")
        self._reset_reader()

        self.install_tab, queue_panel = surface(self.nb, padding=(16, 12))
        self.nb.add(self.install_tab, text="Установка", underline=0)
        self.install_summary = tk.StringVar(value="Очередь пуста")
        tk.Label(queue_panel, textvariable=self.install_summary, anchor="w",
                 bg=PANEL, fg=TEXT, font=(DISPLAY_FONT, 17, "bold")).pack(fill="x", pady=(0, 10))
        self.retry_btn = ttk.Button(queue_panel, text="Повторить оставшиеся",
                                    style="Accent.TButton", command=self._retry_install, state="disabled")
        self.retry_btn.pack(side="bottom", anchor="e", pady=(8, 0))
        self.cancel_wait_btn = ttk.Button(queue_panel, text="Отменить ожидание Nexus",
                                          command=self._cancel_browser_wait, state="disabled")
        self.cancel_wait_btn.pack(side="bottom", anchor="e", pady=(6, 0))
        self.dl_bar = ttk.Progressbar(queue_panel, maximum=100)
        self.dl_bar.pack(side="bottom", fill="x", pady=(8, 0))
        self._chain_tree = ttk.Treeview(queue_panel, columns=("name", "kind", "state"), show="headings")
        self._chain_tree.tag_configure("complete", foreground=GREEN)
        self._chain_tree.tag_configure("failed", foreground=RED)
        self._chain_tree.tag_configure("running", foreground=CYAN)
        vs = ttk.Scrollbar(queue_panel, orient="vertical", command=self._chain_tree.yview)
        self._chain_tree.configure(yscrollcommand=vs.set)
        vs.pack(side="right", fill="y")
        for col, label, width in (("name", "Мод", 250), ("kind", "Тип", 120), ("state", "Состояние", 370)):
            self._chain_tree.heading(col, text=label, anchor="w")
            self._chain_tree.column(col, width=width, anchor="w")
        self._chain_tree.pack(fill="both", expand=True)
        self._build_manual_install_tab()
        # Установленное
        installed_card, tab_inst = surface(self.nb, padding=(16, 12))
        self.nb.add(installed_card, text="Установленное", underline=1)
        bb = tk.Frame(tab_inst, bg=PANEL)
        ttk.Button(bb, text="Ручная установка…", command=self._open_manual_install).pack(side="right", padx=(8, 0))
        ttk.Button(bb, text="Проверить моды", style="Accent.TButton",
                   command=self._show_diagnostics).pack(side="right", padx=(8, 0))
        bb.pack(side="bottom", fill="x", pady=(10, 0))
        self.installed_count = tk.StringVar(value="Установлено: 0")
        tk.Label(bb, textvariable=self.installed_count, bg=PANEL, fg=MUTED,
                 font=(MONO_FONT, 10)).pack(side="left")
        ttk.Button(bb, text="Удалить выбранный", style="Pink.TButton",
                   command=self._uninstall_selected).pack(side="right")
        tw = tk.Frame(tab_inst, bg=PANEL)
        tw.pack(fill="both", expand=True)
        self.inst_tree = ttk.Treeview(tw, columns=("name", "files", "date", "mid"),
                                      show="headings")
        self.inst_tree.tag_configure("alternate", background=PANEL2)
        self.inst_tree.tag_configure("missing", foreground=AMBER)
        for c, (t, w) in {"name": ("Мод", 330), "files": ("Файлы в игре", 130),
                          "date": ("Установлен", 140),
                          "mid": ("ID Nexus", 80)}.items():
            self.inst_tree.heading(c, text=t, anchor="w")
            self.inst_tree.column(c, width=w)
        iysb = ttk.Scrollbar(tw, orient="vertical", command=self.inst_tree.yview)
        self.inst_tree.configure(yscrollcommand=iysb.set)
        iysb.pack(side="right", fill="y")
        self.inst_tree.pack(side="left", fill="both", expand=True)

        self._build_diagnostics()
        settings_tab = self._page()
        self.nb.add(settings_tab, text="Настройки", underline=0)

        account_card, bar = surface(settings_tab, padding=(18, 13))
        account_card.pack(fill="x", pady=(0, 10))
        tk.Label(bar, text="Игра и подключение", fg=TEXT, bg=PANEL,
                 font=(DISPLAY_FONT, 17, "bold")).pack(anchor="w", pady=(0, 10))
        account = tk.Frame(bar, bg=PANEL)
        account.pack(fill="x")
        ttk.Button(account, text="Аккаунт Nexus…", style="Accent.TButton",
                   command=self._dialog_keys).pack(side="left")
        self.game_btn = ttk.Button(account, text="Папка игры…", command=self._choose_game_dir)
        self.game_btn.pack(side="left", padx=8)
        ttk.Button(account, text="Подключить ссылки Nexus…", command=self._enable_nxm).pack(side="left")
        ttk.Button(account, text="Вставить ссылку nxm…", command=self._paste_nxm).pack(side="left", padx=8)
        self.one_click = BooleanVar(value=bool(self.cfg.get("one_click")))
        ttk.Checkbutton(account, text="Автовыбор файла", variable=self.one_click,
                        command=self._toggle_one_click).pack(side="right")

        loaders_card, frameworks = surface(settings_tab, padding=(18, 13))
        loaders_card.pack(fill="x")
        tk.Label(frameworks, text="Загрузчики", bg=PANEL, fg=TEXT,
                 font=(DISPLAY_FONT, 17, "bold")).pack(anchor="w", pady=(0, 10))
        row2 = tk.Frame(frameworks, bg=PANEL)
        row2.pack(fill="x")
        self.dots2, self.dot_lbl2 = {}, {}
        names = (("cet", "CET"), ("redscript", "redscript"), ("red4ext", "RED4ext"),
                 ("archivexl", "ArchiveXL"), ("tweakxl", "TweakXL"), ("codeware", "Codeware"),
                 ("redmod", "REDmod"))
        for index, (key, text) in enumerate(names):
            column = index % 4
            row2.columnconfigure(column, weight=1)
            cell = tk.Frame(row2, bg=PANEL2, padx=10, pady=5)
            cell.grid(row=index // 4, column=column, sticky="ew", padx=(0, 5), pady=(0, 5))
            d = GlowDot(cell, size=10)
            d.pack(side="left")
            lbl = tk.Label(cell, text=text, bg=PANEL2, fg=MUTED, font=(BODY_FONT, 9))
            lbl.pack(side="left", padx=(5, 0))
            self.dots2[key], self.dot_lbl2[key] = d, lbl
        ttk.Button(frameworks, text="Установить загрузчики", style="Pink.TButton",
                   command=self._install_loaders).pack(anchor="w", pady=(10, 0))
        game_tools = tk.Frame(frameworks, bg=PANEL)
        game_tools.pack(fill="x", pady=(10, 0))
        ttk.Button(game_tools, text="Проверить игру и CET", command=self._show_diagnostics).pack(side="left")
        ttk.Button(game_tools, text="Сбросить клавишу CET…", command=self._reset_cet).pack(side="left", padx=6)
        ttk.Button(game_tools, text="Релизы CET", command=lambda: open_nexus_page(game_runtime.CET_RELEASES)).pack(side="left")
        ttk.Button(game_tools, text="Обновить CET", command=self._install_cet).pack(side="left", padx=6)
        ttk.Button(game_tools, text="Найти игру", command=lambda: self.run_bg(self._worker_detect_game)).pack(side="left", padx=6)

        # Журнал
        log_card, tab_log = surface(self.nb, padding=12)
        self.nb.add(log_card, text="Журнал", underline=0)
        self.log_txt = self._scroll_text(tab_log, font=(MONO_FONT, 10))
        self.log_txt.tag_configure("timestamp", foreground=CYAN)
        self.log_txt.configure(state="disabled")

    def _page(self):
        page = tk.Frame(self.nb, bg=BG)
        add_backdrop(page, self.backdrop)
        return page

    @staticmethod
    def _scroll_text(parent, **options):
        text = tk.Text(parent, bg=FIELD, fg=TEXT, insertbackground=CYAN,
                       highlightthickness=0, relief="flat", padx=14, pady=10,
                       selectbackground=SELECT, selectforeground=TEXT, **options)
        bar = ttk.Scrollbar(parent, orient="vertical", command=text.yview)
        bar.pack(side="right", fill="y")
        text.configure(yscrollcommand=bar.set)
        text.pack(side="left", fill="both", expand=True)
        return text

    # ------------------------------------------------------------- статусы
    def status(self, msg):
        self.status_var.set(redact_links(msg))

    def tlog(self, msg):
        self.log_txt.configure(state="normal")
        self.log_txt.insert("end", time.strftime("[%H:%M:%S] "), "timestamp", redact_links(msg) + "\n")
        self.log_txt.see("end")
        self.log_txt.configure(state="disabled")

    def _set_dot(self, key, state, note=""):
        self.dots[key].set_state(state)
        color = {"ok": GREEN, "warn": AMBER, "bad": RED, "off": MUTED}[state]
        self.dot_lbl[key].configure(fg=color if state != "off" else MUTED)
        if note:
            self.tlog("%s: %s" % (key, note))

    def _update_indicators(self):
        vk = [k for k in self.cfg["api_keys"] if k.get("valid")]
        if vk:
            self._set_dot("keys", "ok", note="%d шт." % len(vk))
        elif self.cfg["api_keys"]:
            self._set_dot("keys", "bad", note="ключи не приняты")
        else:
            self._set_dot("keys", "off", note="ключи не заданы")
        self._set_dot("premium", "ok" if self.api.any_premium() else "off")
        self._set_dot("game", "ok" if valid_game_dir(self.cfg.get("game_dir")) else "bad")
        reg = not ISOLATED_PROFILE and nxm_handler_registered()
        lst = self.nxm_srv is not None
        self._set_dot("nxm", "ok" if (reg and lst) else ("warn" if lst or reg else "bad"),
                      note="обработчик %s, слушатель %s" % (
                          "включён" if reg else "выключен",
                          "работает" if lst else "нет"))
        # «Сеть» выставляется после fetch каталога

    def _installed_ids(self):
        directory = self.cfg.get("game_dir")
        return {e["mod_id"] for e in load_manifest() if e.get("mod_id") and
                entry_in_game(e, directory) and e.get("files") and
                all(_is_child(directory, path) and os.path.isfile(path) for path in e["files"])}

    # ------------------------------------------------------------- фоновые
    def _bg_boot(self):
        token = secrets.token_urlsafe(32)
        self.nxm_srv = start_nxm_listener(0, self.nxm_q.append, token)
        if self.nxm_srv:
            self.cfg["nxm_port"] = self.nxm_srv.server_address[1]
            self.cfg["nxm_token"] = token
            save_config(self.cfg)

    def _enable_nxm(self):
        if not messagebox.askyesno(APP_NAME, "Открывать ссылки загрузки Nexus в CyberMod Desktop? Текущий обработчик будет сохранён для восстановления.", parent=self.root):
            return
        try:
            register_nxm_handler(self.cfg)
        except (InstallError, OSError) as error:
            self.status(str(error))
            return
        self._update_indicators()
        if nxm_handler_registered():
            self.status("Ссылки Nexus будут открываться в CyberMod Desktop.")
        else:
            messagebox.showinfo(APP_NAME, "Windows назначила приложением по умолчанию другой менеджер. Уберите это назначение в параметрах Windows или используйте «Вставить ссылку nxm…».", parent=self.root)

    def _paste_nxm(self):
        try:
            initial = self.root.clipboard_get().strip()
        except tk.TclError:
            initial = ""
        value = simpledialog.askstring(APP_NAME, "Ссылка загрузки Nexus (nxm://)",
                                       initialvalue=initial if initial.startswith("nxm://") else "",
                                       parent=self.root)
        if value:
            self._on_nxm_url(value.strip())

    def _toggle_one_click(self):
        self.cfg["one_click"] = bool(self.one_click.get())
        save_config(self.cfg)

    # ------------------------------------------------------------- обновить
    def refresh_all(self, force=False):
        if self._cur_kind == "search" and self._search_terms:
            self._start_search(self._search_terms)
        else:
            self._fetch_catalog(self._cur_kind, force=force)
        if force:
            self._fill_installed()
        for entry in self.cfg["api_keys"]:
            if id(entry) not in self._checking_keys and (force or not entry.get("valid")):
                self._checking_keys.add(id(entry))
                self.run_bg(self._worker_validate_catalog_key, entry)

    def _worker_validate_catalog_key(self, entry):
        updated = NexusAPI.validate(entry.copy())
        self.ui_request(self._finish_catalog_key, entry, updated)

    def _finish_catalog_key(self, entry, updated):
        self._checking_keys.discard(id(entry))
        if not any(item is entry for item in self.cfg["api_keys"]):
            return
        if not entry.get("valid") or updated["valid"] or updated.get("error", "").startswith(("HTTP 401", "HTTP 403")):
            for name in ("valid", "error", "user_name", "user_id", "is_premium", "checked_at"):
                if name in updated:
                    entry[name] = updated[name]
            save_config(self.cfg)
        self._update_indicators()
        if entry.get("valid") and not self._catalog_pending and not self.rows and self._cur_kind != "search":
            self._fetch_catalog(self._cur_kind)

    # ------------------------------------------------------------- каталог
    def _fetch_catalog(self, kind="updated", *, force=False):
        request = (kind, 0)
        if self._catalog_pending == request:
            return
        cached = self._catalog_cache.get(kind)
        if cached and (self._cur_kind != kind or not self.rows):
            self._show_catalog(kind, cached["rows"], cached["total"], cached["offset"])
        if cached and not force and time.time() - cached["saved_at"] < CATALOG_CACHE_TTL:
            self._catalog_serial += 1
            self._catalog_pending = None
            self._catalog_buttons_ready()
            self._schedule_catalog_page()
            self.status("Показано модов: %d. Данные из сохранённого каталога." % len(self.rows))
            return
        self._start_catalog_request(request, self._worker_catalog,
                                    "Обновляю каталог…" if cached else "Загружаю каталог…", kind, 0)

    def _load_more(self):
        kind, offset = self._page_kind, self._page_offset
        if not kind or not offset or self._catalog_pending:
            return
        self._catalog_page_retry = False
        if kind == "search":
            terms = self._search_terms
            self._start_catalog_request((kind, terms, offset), self._worker_search,
                                        "Загружаю ещё результаты…", terms, (), offset)
        else:
            self._start_catalog_request((kind, offset), self._worker_catalog,
                                        "Загружаю ещё моды…", kind, offset)

    def _catalog_near_bottom(self, last):
        return len(self.rows) * (1 - float(last)) <= 5

    def _catalog_scrolled(self, scrollbar, first, last):
        scrollbar.set(first, last)
        if self._catalog_near_bottom(last):
            self._schedule_catalog_page()
        else:
            self._catalog_page_retry = False

    def _schedule_catalog_page(self):
        if (self._page_offset and not self._catalog_pending and not self._catalog_page_retry and
                self._catalog_scroll_job is None):
            self._catalog_scroll_job = self.root.after_idle(self._load_visible_catalog_page)

    def _load_visible_catalog_page(self):
        self._catalog_scroll_job = None
        if (self.tree.winfo_ismapped() and not self._catalog_page_retry and
                self._catalog_near_bottom(self.tree.yview()[1])):
            self._load_more()

    def _start_catalog_request(self, request, worker, status, *args):
        if self._catalog_pending == request:
            return
        self._catalog_serial += 1
        self._catalog_pending = request
        self.btn_more.configure(state="disabled")
        self.status(status)
        self.run_bg(worker, self._catalog_serial, *args)

    def _catalog_buttons_ready(self):
        self.btn_more.configure(state="normal" if self._page_offset else "disabled")

    def _worker_catalog(self, serial, kind, offset):
        source = "v2"
        try:
            total, rows = self.api.catalog_v2(kind, offset=offset)
        except Exception as primary:
            if offset:
                self.ui_request(self._catalog_error, serial, primary, True)
                return
            try:
                data = self.api.catalog(kind)
                rows = [mod_row(d) for d in data if isinstance(d, dict) and d.get("mod_id")]
                total = len(rows)
                source = "v1"
            except Exception as fallback:
                self.ui_request(self._catalog_error, serial, primary if isinstance(fallback, NoKeyError) else fallback)
                return
        self.ui_request(self._catalog_result, serial, kind, offset, rows, total, source)

    def _catalog_error(self, serial, error, next_page=False):
        if serial != self._catalog_serial:
            return
        self._catalog_pending = None
        self._catalog_page_retry = next_page
        self._catalog_buttons_ready()
        self._set_dot("net", "bad")
        if next_page:
            self.status("Следующая страница Nexus недоступна. Нажмите «Ещё», чтобы повторить.")
        else:
            suffix = " Доступны ранее показанные моды." if self.rows else ""
            self.status("Каталог Nexus недоступен: %s.%s" % (error, suffix))
        log("catalog unavailable: %s" % error)

    def _catalog_result(self, serial, kind, offset, rows, total, source):
        if serial != self._catalog_serial:
            return
        self._catalog_pending = None
        next_offset = self._next_catalog_offset(offset, rows, total) if source == "v2" else 0
        self._show_catalog(kind, rows, total, next_offset, append=bool(offset))
        if not offset:
            self._catalog_cache[kind] = {"saved_at": time.time(), "rows": self.rows,
                                         "total": total, "offset": next_offset}
            if self._catalog_cache_job is not None:
                self.root.after_cancel(self._catalog_cache_job)
            self._catalog_cache_job = self.root.after_idle(self._save_catalog_cache)
        self._set_dot("net", "ok")
        self.status("Показано модов: %d из %s" % (len(self.rows), fmt_num(total)))
        if source == "v1" and not self.cat_names and not self._loading_categories:
            self._loading_categories = True
            self.run_bg(self._worker_catalog_categories)

    def _next_catalog_offset(self, offset, rows, total):
        next_offset = offset + self.api.V2_PAGE
        return next_offset if rows and next_offset < total else 0

    def _save_catalog_cache(self):
        self._catalog_cache_job = None
        save_catalog_cache(self._catalog_cache)

    def _worker_catalog_categories(self):
        try:
            names = self.api.categories()
        except Exception as error:
            log("catalog categories unavailable: %s" % error)
            names = {}
        self.ui_request(self._finish_catalog_categories, names)

    def _finish_catalog_categories(self, names):
        self._loading_categories = False
        if names:
            self.cat_names.update((str(key), name) for key, name in names.items())
            self.cfg["cat_names"] = self.cat_names
            save_config(self.cfg)
            self._fill_catalog()

    def _show_catalog(self, kind, rows, total, next_offset=0, *, append=False):
        first = len(self.rows) if append else 0
        self._catalog_page_retry = False
        merged = dict(self._rows_by_id) if append else {}
        for row in rows:
            merged.setdefault(row["id"], row)
        self._rows_by_id = merged
        self.rows = list(merged.values())
        self._page_kind = kind if next_offset else None
        self._page_offset = next_offset
        self._catalog_total = total
        self._fill_catalog(kind, start=first)
        self._catalog_buttons_ready()
        self._schedule_catalog_page()

    def _fill_catalog(self, kind=None, *, start=0):
        kind = kind or self._cur_kind
        self._cur_kind = kind
        for key, button in self.cat_buttons.items():
            button.configure(style="Active.Filter.TButton" if key == kind else "Filter.TButton")
        selected = self.tree.selection()
        if not start:
            tree_ids = self.tree.get_children()
            if tree_ids != tuple(str(row["id"]) for row in self.rows):
                self.tree.delete(*tree_ids)
        installed_ids = self._catalog_installed_ids
        for i, r in enumerate(self.rows[start:], start):
            category = r.get("category")
            cat = r.get("cat_str") or self.cat_names.get(str(category)) or (str(category) if category else "—")
            inst = r["id"] in installed_ids
            base_tag = "even" if i % 2 else "odd"
            tags = (base_tag, "inst") if inst else (base_tag,)
            iid = str(r["id"])
            name = r.get("name", "без названия")
            values = (("✅ " + name) if inst else name, r.get("author", "—"), r.get("version", "—"),
                      fmt_num(r.get("endorse", 0)), fmt_num(r.get("downloads", 0)),
                      fmt_time(r.get("updated")), cat)
            if self.tree.exists(iid):
                self.tree.item(iid, tags=tags, values=values)
            else:
                self.tree.insert("", "end", iid=iid, tags=tags, values=values)
        if selected and not self.tree.selection() and self.tree.exists(selected[0]):
            self.tree.selection_set(selected[0])
        if not start and self._desc_selection is not None and not self.tree.selection():
            self._on_select_mod()
        source = CATALOG_LISTS.get(kind, ("Поиск", ""))[0]
        shown = fmt_num(len(self.rows))
        if self._catalog_total is not None:
            shown += f" из {fmt_num(self._catalog_total)}"
        self.sum_lbl.configure(text=f"{source}   /   {shown}")

    def _do_search(self, *_):
        terms = self.search_var.get().strip()
        if terms:
            self._start_search(terms)

    def _start_search(self, terms):
        available = {row["id"]: row for page in self._catalog_cache.values() for row in page["rows"]}
        available.update(self._rows_by_id)
        self._start_catalog_request(("search", terms), self._worker_search, "Ищу «%s»…" % terms,
                                    terms, tuple(available.values()))

    def _worker_search(self, serial, terms, available, offset=0):
        rows, error = [], None
        total = None
        if terms.isdigit():
            try:
                d = self.api.graphql(
                    'query { mod(modId: "%s", gameId: "%s") { modId name author '
                    'version endorsements downloads updatedAt createdAt category '
                    'summary } }' % (terms, GAME_ID_V2), timeout=8)
                row = mod_row_v2(d.get("mod") or {})
            except Exception as primary:
                row, error = None, primary
            if not row:
                try:
                    d = self.api.mod_details(int(terms), timeout=8)
                    if d.get("mod_id"):
                        row, error = mod_row(d), None
                except NoKeyError:
                    pass
                except Exception as fallback:
                    error = error or fallback
            rows = [row] if row else [row for row in available if str(row["id"]) == terms]
        else:
            try:
                total, rows = self.api.search_v2(terms, offset=offset)
            except Exception as primary:
                if offset:
                    self.ui_request(self._catalog_error, serial, primary, True)
                    return
                error = primary
            if error:
                words = terms.casefold().split()
                for row in available:
                    text = " ".join(str(row.get(key, "")) for key in ("name", "summary", "author")).casefold()
                    if all(word in text for word in words):
                        rows.append(row)
                rows.sort(key=lambda row: row.get("endorse", 0), reverse=True)
        self.ui_request(self._search_result, serial, terms, rows, error, offset, total)

    def _search_result(self, serial, terms, rows, error, offset=0, total=None):
        if serial != self._catalog_serial:
            return
        self._catalog_pending = None
        self._search_terms = terms
        if error and not rows:
            self._catalog_error(serial, error)
            return
        if total is None:
            total = len(rows)
        self._show_catalog("search", rows, total, self._next_catalog_offset(offset, rows, total),
                           append=bool(offset))
        self._set_dot("net", "warn" if error else "ok")
        label = "Сохранённый каталог" if error else "Поиск Nexus"
        self.status("%s · «%s» · показано %d из %d" % (label, terms, len(self.rows), total))

    # ------------------------------------------------------------- описание
    def _fit_columns(self, event):
        if event.width >= 490:
            columns = ("name", "author", "version", "downloads")
        elif event.width >= 380:
            columns = ("name", "author", "downloads")
        elif event.width >= 300:
            columns = ("name", "downloads")
        else:
            columns = ("name",)
        if tuple(self.tree["displaycolumns"]) != columns:
            self.tree.configure(displaycolumns=columns)

    def _fit_actions(self, row, width):
        primary, choose, nexus = self.mod_actions
        inline = width >= sum(b.winfo_reqwidth() for b in self.mod_actions) + 16
        if self._action_layout == inline:
            return
        self._action_layout = inline
        row.columnconfigure(0, weight=1)
        row.columnconfigure(1, weight=0 if inline else 1)
        if inline:
            primary.grid(row=0, column=0, columnspan=1, sticky="ew", pady=0)
            choose.grid(row=0, column=1, sticky="ew", padx=7)
            nexus.grid(row=0, column=2, sticky="ew", padx=0)
        else:
            primary.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 5))
            choose.grid(row=1, column=0, sticky="ew", padx=(0, 3))
            nexus.grid(row=1, column=1, sticky="ew", padx=(3, 0))

    def _toggle_reader(self):
        if self._expanded:
            self._collapse_reader()
            return
        if self._desc_selection is None:
            return
        self._expanded = True
        self._reader_split = self.catalog_list.winfo_width() / max(1, self.catalog_pan.winfo_width())
        self.filters.pack_forget()
        self.catalog_pan.paneconfigure(self.catalog_list, hide=True)
        self.expand_btn.configure(text="К списку")
        self.desc_txt.focus_set()

    def _collapse_reader(self):
        if not self._expanded:
            return
        self._expanded = False
        self.filters.pack(fill="x", pady=(0, 10), before=self.catalog_pan)
        self.catalog_pan.paneconfigure(self.catalog_list, hide=False)
        self.catalog_pan.after_idle(self._restore_split)
        self.expand_btn.configure(text="Развернуть")
        if self.catalog_pan.winfo_ismapped():
            self.tree.focus_set()

    def _restore_split(self):
        if not self._expanded:
            self.catalog_pan.sash_place(0, round(self.catalog_pan.winfo_width() * self._reader_split), 0)

    def _reset_reader(self):
        self._collapse_reader()
        self.expand_btn.configure(state="disabled")
        for action in self.mod_actions:
            action.configure(state="disabled")
        self.reader.render("Выберите мод", "Здесь появятся описание, требования и ссылка на Nexus.")

    def _on_select_mod(self, _e=None):
        row = self._selected_row()
        mod_id = row["id"] if row else None
        if mod_id == self._desc_selection:
            return
        self._desc_selection = mod_id
        # сброс перевода: у нового мода показываем оригинал
        self._tr_state = False
        self._tr_pending = None
        self._translated_text = None
        self.tr_btn.configure(state="disabled", text="Перевод")
        if self._desc_job:
            self.root.after_cancel(self._desc_job)
            self._desc_job = None
        if not row:
            self._reset_reader()
            return
        self.expand_btn.configure(state="normal")
        for action in self.mod_actions:
            action.configure(state="normal")
        cache = self.desc_cache.get(mod_id)
        if cache:
            self.desc_cache.move_to_end(mod_id)
            self._fill_desc(cache)
        else:
            self.reader.render(row.get("name") or "Загрузка", "Загружаю сведения Nexus…", body=row.get("summary") or "")
            if mod_id not in self._desc_pending:
                self._desc_job = self.root.after(120, self._start_desc_request, mod_id)

    def _start_desc_request(self, mod_id):
        self._desc_job = None
        self._desc_pending.add(mod_id)
        self.run_bg(self._worker_desc, mod_id)

    def _worker_desc(self, mod_id):
        info = None
        # 1) v2 GraphQL — одним запросом всё (работает даже без ключа)
        try:
            d = self.api.graphql(
                'query { mod(modId: "%s", gameId: "%s") { name author version '
                'category summary description pictureUrl endorsements downloads updatedAt createdAt '
                'legacyModRequirementsEnabled modRequirements(skipDisabledRequirements: true) { '
                'nexusRequirements(count: 50) { totalCount nodes { modId modName notes gameId '
                'externalRequirement } } dlcRequirements { gameExpansion { name } notes } } } }'
                % (mod_id, GAME_ID_V2), timeout=8)
            m = d.get("mod") or {}
            if not m:
                raise LookupError("мод не найден в Nexus API v2")
            reqs = []
            metadata = m.get("modRequirements") or {}
            requirements = metadata.get("nexusRequirements") or {}
            nodes = requirements.get("nodes") or []
            for n in nodes:
                if is_optional(n):
                    continue
                mid = str(n.get("modId") or "").strip()
                if n.get("externalRequirement") or str(n.get("gameId")) != GAME_ID_V2:
                    reqs.append({"external": True, "name": n.get("modName") or "Внешнее требование"})
                elif mid.isdigit() and int(mid) != int(mod_id):
                    reqs.append({"mod_id": int(mid),
                                 "name": n.get("modName") or ("mod %s" % mid)})
            for dlc in metadata.get("dlcRequirements") or []:
                if not is_optional(dlc):
                    reqs.append({"external": True, "name": (dlc.get("gameExpansion") or {}).get("name") or "DLC"})
            if m.get("legacyModRequirementsEnabled") is False:
                reqs.append({"external": True, "name": "Требования выбранного файла"})
            if not requirements or (requirements.get("totalCount") or 0) > len(nodes):
                reqs.append({"external": True, "name": "Полный список на Nexus"})
            info = {
                "name": m.get("name") or "?",
                "author": m.get("author") or "—",
                "version": str(m.get("version") or "—"),
                "category": m.get("category") or "—",
                "endorse": m.get("endorsements") or 0,
                "downloads": m.get("downloads") or 0,
                "updated": fmt_time(iso_ts(m.get("updatedAt") or m.get("createdAt"))),
                "desc_raw": m.get("description") or m.get("summary") or "",
                "picture": m.get("pictureUrl"),
                "reqs": reqs,
            }
        except Exception as ex:
            log("desc v2 failed: %s" % ex)
        # 2) fallback: v1 (нужен ключ)
        if not info:
            try:
                d = self.api.mod_details(mod_id, timeout=8)
            except Exception as ex:
                self.ui_request(self._desc_ready, mod_id, {"error": str(ex)})
                return
            reqs = parse_requirements_from_description(d.get("description") or "", mod_id)
            info = {
                "name": d.get("name") or "?",
                "author": d.get("author") or "—",
                "version": str(d.get("version") or "—"),
                "category": d.get("category_name")
                            or self.cat_names.get(str(d.get("category_id"))) or "—",
                "endorse": d.get("endorsement_count", 0),
                "downloads": d.get("download_count") or d.get("total_downloads") or 0,
                "updated": fmt_time(d.get("updated_timestamp")
                                    or d.get("uploaded_timestamp")),
                "desc_raw": d.get("description") or d.get("summary") or "",
                "picture": d.get("picture_url"),
                "reqs": reqs,
            }
        try:
            prepare_mod_description(info)
        except (ValueError, AssertionError):
            info["desc"] = "Откройте полное описание на Nexus."
        self.ui_request(self._desc_ready, mod_id, info)

    def _desc_ready(self, mod_id, info):
        self._desc_pending.discard(mod_id)
        if not info.get("error"):
            self.desc_cache[mod_id] = info
            self.desc_cache.move_to_end(mod_id)
            if len(self.desc_cache) > 100:
                self.desc_cache.popitem(last=False)
        if mod_id == self._desc_selection:
            self._fill_desc(info)

    def _requirements_text(self, reqs):
        if not self.cfg.get("game_dir"):
            names = [req.get("name") or "Требование Nexus" for req in reqs]
            return "Требования — " + ", ".join(names) if names else ""
        groups = {"Нужны": [], "Обнаружены": [], "Проверить": []}
        for requirement in reqs:
            mid = requirement.get("mod_id")
            name = requirement.get("name") or f"Nexus {mid}"
            if requirement.get("external") or not mid:
                groups["Проверить"].append(name)
                continue
            framework = framework_by_mod_id(mid)
            present = (self._loader_files.get(framework["key"]) if framework
                       else mid in self._catalog_installed_ids)
            groups["Обнаружены" if present else "Нужны"].append(name)
        return "\n".join(f"{key} — {', '.join(values)}" for key, values in groups.items() if values)

    def _fill_desc(self, info):
        if info.get("error"):
            self.reader.render("Описание недоступно", redact_links(info["error"]),
                               body="Откройте страницу на Nexus или повторите выбор мода.", error=True)
            return
        self.tr_btn.configure(state="normal" if info.get("desc") and not self._tr_pending else "disabled")
        details = [str(value) for value in (info.get("author"), info.get("category")) if value and value != "—"]
        if info.get("version") and info["version"] != "—":
            details.insert(0, "v" + str(info["version"]).lstrip("vV"))
        details.append(f"{fmt_num(info.get('downloads', 0))} загрузок")
        details.append(f"{fmt_num(info.get('endorse', 0))} оценок")
        if info.get("updated") and info["updated"] != "—":
            details.append(info["updated"])
        requirements = self._requirements_text(info.get("reqs") or [])
        self.reader.render(info["name"], "   ·   ".join(details), requirements,
                           self._translated_text or info.get("desc") or "Описание отсутствует.",
                           None if self._translated_text else info.get("preview"))
        url = info.get("picture")
        if url and url in self._cover_cache:
            self._cover_cache.move_to_end(url)
            self.reader.show_cover(self._cover_cache[url])
        elif url and url not in self._cover_pending:
            self._cover_pending.add(url)
            self.run_bg(self._worker_cover, url)

    def _worker_cover(self, url):
        image = None
        try:
            with self._cover_slots:
                selected = self.desc_cache.get(self._desc_selection) or {}
                if selected.get("picture") == url:
                    image = fetch_cover(url, _ua())
        except Exception as exc:
            log(f"Обложка Nexus недоступна ({type(exc).__name__})")
        finally:
            self.ui_request(self._cover_ready, url, image)

    def _cover_ready(self, url, image):
        self._cover_pending.discard(url)
        if image is None:
            return
        self._cover_cache[url] = image
        if len(self._cover_cache) > 6:
            self._cover_cache.popitem(last=False)
        selected = self.desc_cache.get(self._desc_selection)
        if selected and selected.get("picture") == url:
            self.reader.show_cover(image)

    # ------------------------------------------------------------- перевод
    def _tr_lang_changed(self, *_):
        self.cfg["translate_lang"] = self.tr_lang.get()
        save_config(self.cfg)
        if self._tr_state or self._tr_pending:
            self._tr_translate_now()

    def _on_translate_click(self):
        if self._tr_state:
            self._tr_restore()
        else:
            self._tr_translate_now()

    def _tr_translate_now(self):
        row = self._selected_row()
        if not row:
            self.status("Выбери мод в списке — переводить нечего")
            return
        code = TR_LANGS.get(self.tr_lang.get())
        if not code:
            return
        self.tr_btn.configure(state="disabled", text="Перевожу…")
        self.status("🌐 Перевожу описание на %s…" % self.tr_lang.get())
        self._tr_pending = (row["id"], code)
        self.run_bg(self._worker_translate, row["id"], code)

    def _worker_translate(self, mod_id, code):
        info = self.desc_cache.get(mod_id) or {}
        text = (info.get("desc") or "").strip()
        if not text:
            self.ui_request(self._tr_failed, mod_id, code, "у мода пустое описание")
            return
        try:
            tr, src = translate_text(text, code)
        except Exception as ex:
            log(traceback.format_exc())
            self.ui_request(self._tr_failed, mod_id, code, str(ex))
            return
        if (src or "").lower()[:2] == code.lower():
            self.ui_request(self._tr_failed, mod_id, code,
                            "описание уже на этом языке (%s)" % (src or "?"))
            return
        self.ui_request(self._tr_done, mod_id, code, tr)

    def _tr_done(self, mod_id, code, tr):
        if self._tr_pending != (mod_id, code):
            return                        # юзер ушёл на другой мод/язык
        self._tr_pending = None
        self._tr_state = True
        self.tr_btn.configure(state="normal", text="Оригинал")
        self.status("✅ Перевод готов (%s)" % self.tr_lang.get())
        self._translated_text = tr
        self._fill_desc(self.desc_cache[mod_id])

    def _tr_failed(self, mod_id, code, msg):
        if self._tr_pending != (mod_id, code):
            return
        self._tr_pending = None
        self._tr_restore()
        self.status("Перевод не удался — %s" % msg)

    def _tr_restore(self):
        self._translated_text = None
        self._tr_state = False
        self.tr_btn.configure(text="Перевод")
        row = self._selected_row()
        info = self.desc_cache.get(row["id"]) if row else None
        if info:
            self._fill_desc(info)         # оригинал из кеша, без сети

    def _open_in_browser(self, *_):
        row = self._selected_row()
        if row:
            open_nexus_page(SITE_BASE + "%s/mods/%s" % (GAME_DOMAIN, row["id"]))

    # ------------------------------------------------------------- выбор
    def _selected_row(self):
        sel = self.tree.selection()
        return self._rows_by_id.get(int(sel[0])) if sel else None

    # ------------------------------------------------------------- ключи
    def _dialog_keys(self):
        win = Toplevel(self.root)
        win.title("Ключи API Nexus Mods")
        win.configure(bg=BG, padx=16, pady=14)
        win.geometry("710x550")
        win.minsize(680, 490)
        win.transient(self.root)
        win.grab_set()

        tk.Label(win, text="Ключи API Nexus Mods", bg=BG, fg=TEXT,
                 font=(DISPLAY_FONT, 19, "bold")).pack(anchor="w")
        tk.Label(win, text=(
            "Можно вставить сразу НЕСКОЛЬКО ключей (через Enter или запятую) —\n"
            "лимиты запросов поделятся между ними, каталог реже упирается в лимит."
        ), bg=BG, fg=MUTED, justify="left").pack(anchor="w", pady=(2, 6))

        lst = ttk.Treeview(win, columns=("key", "user", "premium", "state"),
                           show="headings", height=5)
        for c, (t, w) in {"key": ("Ключ", 150), "user": ("Аккаунт", 130),
                          "premium": ("Тип", 85), "state": ("Статус", 230)}.items():
            lst.heading(c, text=t)
            lst.column(c, width=w)
        lst.pack(fill="both", expand=True)

        def refresh_list():
            lst.delete(*lst.get_children())
            for i, e in enumerate(self.cfg["api_keys"]):
                k = e["key"]
                masked = k[:6] + "…" + k[-4:] if len(k) > 12 else k
                state = ("✅ %s" % (e.get("user_name") or "проверен")
                         if e.get("valid") else "❌ %s" % (e.get("error") or "не проверен"))
                lst.insert("", "end", iid=str(i), values=(
                    masked, e.get("user_name") or "—",
                    "премиум" if e.get("is_premium") else "бесплатный", state))

        refresh_list()

        addf = tk.Frame(win, bg=BG)
        addf.pack(fill="x", pady=6)
        tk.Label(addf, text="Новые ключи:", bg=BG, fg=TEXT).pack(side="left")
        ent = tk.Text(addf, height=3, bg=PANEL2, fg=TEXT, insertbackground=CYAN,
                      relief="flat", highlightthickness=1, highlightbackground=BORDER,
                      highlightcolor=CYAN, padx=6, pady=4)
        ent.pack(side="left", fill="x", expand=True, padx=8)

        def add_keys():
            raw = ent.get("1.0", "end")
            cands = [k.strip().strip("\"'") for k in re.split(r"[\s,;]+", raw) if k.strip()]
            have = {e["key"] for e in self.cfg["api_keys"]}
            added = 0
            for k in cands:
                # ключи Nexus — base64-подобные и кончаются на '=' — не браковать их
                if len(k) >= 32 and re.fullmatch(r"[A-Za-z0-9_\-+=]+", k) and k not in have:
                    self.cfg["api_keys"].append({"key": k})
                    have.add(k)
                    added += 1
            if not added:
                messagebox.showinfo(APP_NAME, "Новых ключей не найдено", parent=win)
                return
            save_config(self.cfg)
            self.status("Проверяю %d новых ключей…" % added)
            win.destroy()
            self.refresh_all()

        ttk.Button(addf, text="＋ Добавить и проверить", style="Accent.TButton",
                   command=add_keys).pack(side="left", pady=2)

        btnf = tk.Frame(win, bg=BG)
        btnf.pack(fill="x", pady=(6, 0))

        def del_key():
            for i in lst.selection():
                del self.cfg["api_keys"][int(i)]
            save_config(self.cfg)
            refresh_list()
            self._update_indicators()

        ttk.Button(btnf, text="Удалить выбранный", style="Pink.TButton", command=del_key).pack(side="left")
        ttk.Button(btnf, text="Открыть страницу ключей",
                   command=lambda: open_nexus_page(API_KEYS_URL)).pack(side="left", padx=6)
        ttk.Button(btnf, text="Готово", command=win.destroy).pack(side="right")
        tk.Label(win, text=(
            "Как получить ключ:\n"
            "1. Нажми «Открыть страницу ключей» (нужен бесплатный аккаунт Nexus)\n"
            "2. Нажми Ctrl+End и найди Personal API Key под списком Integrations\n"
            "   Если ключа ещё нет, нажми «Request Api Key» в этом блоке\n"
            "3. Скопируй ключ и вставь сюда (можно несколько)\n\n"
            "Премиум-ключ = скачивание и установка в 1 клик вообще без браузера.\n"
            "Бесплатный ключ: на каждый мод нужен 1 клик «MOD MANAGER DOWNLOAD» на сайте."
        ), bg=BG, fg=MUTED, justify="left").pack(anchor="w", pady=(8, 0))

    # ------------------------------------------------------------- игра
    def _choose_game_dir(self, parent=None):
        if self.active_install or self._game_launching:
            self.status("Дождитесь окончания установки или запуска игры, чтобы сменить папку.")
            return
        d = filedialog.askdirectory(parent=parent or self.root, title="Папка Cyberpunk 2077",
                                    initialdir=self.cfg.get("game_dir") or "C:\\")
        if d and valid_game_dir(d):
            self._select_game_dir(d)
        elif d:
            messagebox.showwarning(APP_NAME,
                                   "Папка игры считается валидной, если в bin/x64 лежит exe.", parent=parent or self.root)

    def _select_game_dir(self, directory):
        if self.active_install or self._game_launching:
            return
        if self.cfg.get("game_dir") != os.path.realpath(directory):
            self.retry_plan = []
            self.retry_btn.configure(state="disabled")
            self._chain_tree.delete(*self._chain_tree.get_children())
            self.install_summary.set("Очередь пуста")
        self.cfg["game_dir"] = os.path.realpath(directory)
        self._last_game_launch = None
        save_config(self.cfg)
        self._refresh_manual_game()
        self._fill_installed()
        self._update_indicators()
        self.status("Игра: %s" % directory)

    def _launch_game(self):
        d = self.cfg.get("game_dir")
        if not valid_game_dir(d):
            self.status("Укажите папку Cyberpunk в настройках.")
            return
        if self.active_install or self._game_launching or self._game_process_running():
            self.status("Дождитесь окончания установки или закройте уже запущенную игру.")
            return
        self._game_launching = True
        self._invalidate_scan()
        self.status("Готовлю запуск Cyberpunk 2077…")
        self.run_bg(self._worker_launch_game, d)

    def _game_process_running(self):
        return self._game_process is not None and self._game_process.poll() is None

    def _worker_launch_game(self, directory):
        try:
            args = [os.path.join(directory, game_runtime.GAME_EXE)]
            if game_runtime.has_redmod_packages(directory):
                self.ui_request(self.status, "Развёртываю пакеты REDmod…")
                game_runtime.deploy_redmod(directory)
                args.append("-modded")
            launched_at = time.time()
            self._game_process = subprocess.Popen(args, cwd=directory)
            self._last_game_launch = launched_at
            self.ui_request(self.status, "Cyberpunk запущен. После меню обновите диагностику CET.")
        finally:
            self._game_launching = False

    def _build_diagnostics(self):
        self.health_tab, body = surface(self.nb, padding=14)
        self.nb.add(self.health_tab, text="Диагностика", underline=0)
        top = tk.Frame(body, bg=PANEL)
        top.pack(fill="x", pady=(0, 10))
        self.scan_btn = ttk.Button(top, text="Проверить моды", style="Accent.TButton",
                                   command=self._start_scan)
        self.scan_btn.pack(side="right")
        ttk.Button(top, text="Папка игры…", command=self._choose_game_dir).pack(side="right", padx=6)
        ttk.Button(top, text="Найти игру", command=lambda: self.run_bg(self._worker_detect_game)).pack(side="right")
        self.scan_title = tk.Label(top, text="Игра и моды", bg=PANEL, fg=TEXT,
                                   font=(DISPLAY_FONT, 16, "bold"), anchor="w")
        self.scan_title.pack(side="left", fill="x", expand=True)
        self.scan_summary = tk.Label(body, bg=PANEL, fg=MUTED, anchor="w", font=(BODY_FONT, 10, "bold"))
        self.scan_summary.pack(fill="x", pady=(0, 10))
        self.scan_text = self._scroll_text(body, wrap="word", state="disabled", font=(BODY_FONT, 10))
        for tag, color in (("error", RED), ("warn", AMBER), ("info", CYAN)):
            self.scan_text.tag_configure(tag, foreground=color, spacing1=9, spacing3=3,
                                         font=(BODY_FONT, 11, "bold"))
        self.scan_text.tag_configure("path", foreground=MUTED, font=(MONO_FONT, 10))
        self.nb.bind("<<NotebookTabChanged>>", self._scan_if_needed, add="+")

    def _show_diagnostics(self):
        self.nb.select(self.health_tab)
        self._start_scan()

    def _scan_if_needed(self, _event=None):
        if self.nb.select() == str(self.health_tab) and self._scan_report is None:
            self._start_scan()

    def _invalidate_scan(self):
        if self._scan_cancel:
            self._scan_cancel.set()
        self._scan_cancel = None
        self._scan_report = None
        self.scan_btn.configure(state="normal")
        self.scan_title.configure(text="Игра и моды")
        self.scan_summary.configure(text="Запустите проверку после завершения операции.", fg=MUTED)
        self._scan_content([])

    def _scan_content(self, runs):
        self.scan_text.configure(state="normal")
        self.scan_text.delete("1.0", "end")
        if runs:
            self.scan_text.insert("end", *runs)
        self.scan_text.configure(state="disabled")
        self.scan_text.yview_moveto(0)

    def _start_scan(self):
        if self._scan_cancel:
            return
        self._invalidate_scan()
        if self.active_install or self._game_launching:
            return
        directory = self.cfg.get("game_dir")
        if not valid_game_dir(directory):
            self.scan_summary.configure(text="Нажмите «Найти игру» или выберите папку с Cyberpunk 2077.", fg=AMBER)
            return
        self._scan_cancel = threading.Event()
        self.scan_btn.configure(state="disabled")
        self.scan_summary.configure(text="Сверяю файлы, зависимости и ресурсы архивов…", fg=CYAN)
        self._scan_content([directory, "path"])
        self.run_bg(self._worker_diagnostics, directory, self._last_game_launch, self._scan_cancel)

    def _worker_diagnostics(self, directory, launch_time, cancel):
        try:
            entries = load_manifest(strict=True)
            report = mod_health.scan(directory, entries, launch_time, cancel)
        except Exception as error:
            log(traceback.format_exc())
            self.ui_request(self._scan_finished, cancel, None, str(error))
            return
        if not cancel.is_set():
            self.ui_request(self._scan_finished, cancel, report)

    def _scan_finished(self, cancel, report, error=None):
        if cancel is not self._scan_cancel:
            return
        self._scan_cancel = None
        self.scan_btn.configure(state="normal")
        if error:
            self.scan_summary.configure(text="Проверка прервана", fg=RED)
            self._scan_content([error, "error"])
            return
        self._scan_report = report
        self.scan_title.configure(text="Cyberpunk 2077   /   " + (report.version or "версия неизвестна"))
        errors = sum(item.level == "error" for item in report.findings)
        warnings = sum(item.level == "warn" for item in report.findings)
        self.scan_summary.configure(
            text=(f"Ошибок {errors}    •    Предупреждений {warnings}    •    Модов в CyberMod {report.tracked}    •    "
                  f"Файлов вне учёта {report.external_files}    •    {time.strftime('%H:%M:%S')}"),
            fg=RED if errors else AMBER if warnings else GREEN)
        runs = [report.directory + "\n", "path"]
        prefixes = {"error": "Ошибка  /  ", "warn": "Проверить  /  ", "info": ""}
        for item in report.findings:
            runs.extend((prefixes[item.level] + item.title + "\n", item.level, item.detail + "\n", ""))
        self._scan_content(runs)
        if self.nb.select() == str(self.health_tab):
            self.status("Проверка завершена. После запуска игры нажмите «Проверить моды», чтобы обновить данные из журналов.")
        self._refresh_inventory()

    def _reset_cet(self):
        directory = self.cfg.get("game_dir")
        if not valid_game_dir(directory):
            self.status("Сначала укажите папку Cyberpunk 2077.")
            return
        if self.active_install or self._game_launching or self._game_process_running():
            self.status("Закройте игру и дождитесь завершения установки.")
            return
        if not messagebox.askyesno(APP_NAME, "Закройте Cyberpunk. Сбросить все привязки CET, сохранив резервную копию?", parent=self.root):
            return
        try:
            backup = game_runtime.reset_cet_binding(directory)
        except OSError as error:
            self.status("Не удалось сохранить копию привязок CET: %s" % error)
            return
        self.status("Копия сохранена. Выберите клавишу при следующем запуске CET." if backup else "Файл привязок ещё не создан. Проверьте запуск CET в игре.")

    def _worker_detect_game(self, silent=False, callback=None):
        found = find_game_dir()
        if found:
            self.ui_request(self._select_game_dir, found[0])
        elif not silent:
            self.ui_request(self.status, "❌ Игра не найдена — укажи папку вручную")
        if callback:
            self.ui_request(callback)

    # ------------------------------------------------------------- установка
    def _choose_main_file(self, files):
        """Диалог выбора главного файла (если их несколько). Возвращает file_id."""
        mains = self._main_files(files)
        mains.sort(key=lambda f: f.get("uploaded_timestamp", 0), reverse=True)
        if len(mains) <= 1:
            return mains[0].get("file_id") if mains else None
        win = Toplevel(self.root)
        win.title("Выбери файл мода")
        win.configure(bg=BG, padx=12, pady=10)
        win.transient(self.root)
        win.grab_set()
        tk.Label(win, text="У мода несколько главных файлов.\nРекомендую самый свежий.",
                 bg=BG, fg=TEXT, justify="left").pack(anchor="w")
        var = tk.IntVar(value=mains[0].get("file_id", 0))
        for f in mains:
            size_mb = (f.get("size", 0) or 0) / 1024.0
            lbl = "%s  (v%s / %.1f MB)" % (f.get("file_name") or f.get("name", "?"),
                                           f.get("version", "?"), size_mb)
            Radiobutton(win, text=lbl, value=f.get("file_id"), variable=var,
                        bg=BG, fg=TEXT, selectcolor=PANEL2,
                        activebackground=BG, activeforeground=CYAN,
                        highlightthickness=0).pack(anchor="w", pady=1)
        res = {"fid": None}

        def ok():
            res["fid"] = var.get()
            win.destroy()

        bf = tk.Frame(win, bg=BG)
        bf.pack(pady=8)
        ttk.Button(bf, text="Выбрать", style="Accent.TButton", command=ok).pack(side="left")
        ttk.Button(bf, text="Отмена", command=win.destroy).pack(side="left", padx=6)
        win.wait_window()
        return res["fid"]

    def _dialog_fomod(self, steps):
        """Мастер выбора вариантов FOMOD. Возвращает selections или None."""
        win = Toplevel(self.root)
        win.title("Настройка мода (FOMOD)")
        win.configure(bg=BG, padx=14, pady=10)
        win.geometry("640x540")
        win.transient(self.root)
        win.grab_set()
        res = {"sel": None}

        # переменные выбора — сразу для всех шагов (сохраняются между шагами)
        var_map = {}
        for st in steps:
            for gr in st["groups"]:
                if gr["type"] in ("SelectAny", "SelectAll"):
                    var_map[gr["name"]] = {"multi": True, "vars": {
                        o["name"]: BooleanVar(value=bool(o.get("default")))
                        for o in gr["options"]}}
                else:
                    d = [o["name"] for o in gr["options"] if o.get("default")]
                    d = d[0] if d else (gr["options"][0]["name"] if gr["options"] else "")
                    var_map[gr["name"]] = {"multi": False, "var": tk.StringVar(value=d)}

        def collect():
            sel = {}
            for gname, g in var_map.items():
                if g["multi"]:
                    sel[gname] = [n for n, v in g["vars"].items() if v.get()]
                else:
                    sel[gname] = [g["var"].get()] if g["var"].get() else []
            return sel

        # навигация по шагам
        cur = {"i": 0}

        def nav(next_=True):
            if next_ and cur["i"] + 1 < len(steps):
                cur["i"] += 1
                show_step_nav(cur["i"])
            else:
                res["sel"] = collect()
                win.destroy()

        def show_step_nav(idx):
            for w in win.winfo_children():
                w.destroy()
            st = steps[idx]
            tk.Label(win, text="Шаг %d/%d: %s" % (idx + 1, len(steps), st["name"]),
                     bg=BG, fg=YELLOW, font=("Segoe UI", 11, "bold")).pack(anchor="w", pady=4)
            tk.Label(win, text="Выбери варианты установки:", bg=BG, fg=MUTED).pack(anchor="w")
            for gr in st["groups"]:
                lf = LabelFrame(win, text="%s  (%s)" % (gr["name"], gr["type"]),
                                bg=PANEL, fg=CYAN)
                lf.pack(fill="x", pady=4)
                g = var_map.get(gr["name"], {"multi": False})
                for o in gr["options"]:
                    if g.get("multi"):
                        ttk.Checkbutton(lf, text=o["name"],
                                        variable=g["vars"][o["name"]]).pack(fill="x")
                    else:
                        ttk.Radiobutton(lf, text=o["name"], value=o["name"],
                                        variable=g["var"]).pack(fill="x")
                    if o.get("desc"):
                        tk.Label(lf, text=o["desc"], bg=PANEL, fg=MUTED,
                                 wraplength=560, justify="left",
                                 font=("Segoe UI", 8)).pack(fill="x", padx=20)

            bf = tk.Frame(win, bg=BG)
            bf.pack(side="bottom", pady=6)
            ttk.Button(bf, text="Отмена",
                       command=lambda: (res.update(sel=None), win.destroy())).pack(side="left")
            last = idx + 1 >= len(steps)
            ttk.Button(bf, text="Готово" if last else "Далее", style="Accent.TButton",
                       command=lambda: nav(not last)).pack(side="left", padx=6)

        show_step_nav(0)
        win.wait_window()
        return res["sel"]

    def _dialog_unknown(self, rels):
        win = Toplevel(self.root)
        win.title("Неизвестные файлы")
        win.configure(bg=BG, padx=12, pady=10)
        win.transient(self.root)
        win.grab_set()
        tk.Label(win, text="Мод содержит %d файл(ов), назначение которых неизвестно.\n\n"
                           "Скопировать их в папку игры «как есть»?" % len(rels),
                 bg=BG, fg=TEXT, justify="left").pack(anchor="w")
        lb = Listbox(win, bg=PANEL2, fg=MUTED, height=8, relief="flat",
                     selectbackground=SELECT)
        for r in rels[:50]:
            lb.insert("end", " / ".join(r.split("/")))
        lb.pack(fill="both", expand=True, pady=6)
        res = {"copy": True}

        def choose(v):
            res["copy"] = v
            win.destroy()

        bf = tk.Frame(win, bg=BG)
        bf.pack()
        ttk.Button(bf, text="Скопировать как есть", style="Accent.TButton",
                   command=lambda: choose(True)).pack(side="left")
        ttk.Button(bf, text="Пропустить", command=lambda: choose(False)).pack(
            side="left", padx=6)
        win.wait_window()
        return res["copy"]

    def _on_nxm_url(self, url):
        try:
            nxm = parse_nxm_url(url)
        except ValueError as ex:
            log("nxm parse failed: %s" % ex)
            self.status("❌ %s" % ex)
            return
        if nxm["game"].lower() != GAME_DOMAIN:
            self.status("Поддерживаются ссылки Nexus для Cyberpunk 2077.")
            return
        pair = nxm["mod_id"], nxm["file_id"]
        if self.waiting_for and self.waiting_for[0] == pair:
            inbox = self.waiting_for[1]
            if inbox.empty():
                inbox.put_nowait(nxm)
                self.recent_links.append(url)
            return
        if url in self.recent_links:
            return
        self.recent_links.append(url)
        if self.active_install:
            self.external_links.append(nxm)
        else:
            self._begin_install(self._worker_install, *pair, nxm)

    def _begin_install(self, worker, *args):
        if self.active_install:
            self.status("Установка уже идёт. Ход работы виден на вкладке «Установка».")
            return
        if not valid_game_dir(self.cfg.get("game_dir")):
            self.status("Сначала укажите папку Cyberpunk 2077.")
            return
        if self._game_launching or self._game_process_running():
            self.status("Закройте Cyberpunk перед установкой модов.")
            return
        self.active_install = True
        self._invalidate_scan()

        def run():
            try:
                worker(*args)
            finally:
                self.ui_request(self._finish_install)

        self.run_bg(run)

    def _finish_install(self):
        self.active_install = False
        if self.external_links:
            nxm = self.external_links.popleft()
            self._begin_install(self._worker_install, nxm["mod_id"], nxm["file_id"], nxm)
        else:
            self._scan_if_needed()

    def _browser_confirmation(self, mod_id, file_id):
        inbox = Queue(maxsize=1)
        pair = mod_id, file_id
        self.ui_request(setattr, self, "waiting_for", (pair, inbox))
        self.ui_request(self.cancel_wait_btn.configure, {"state": "normal"})
        try:
            self.ui_request(self.status, "Подтверди загрузку файла на Nexus. CyberMod продолжит автоматически.")
            open_nexus_page(self._mod_page_url(*pair))
            try:
                result = inbox.get(timeout=600)
            except Empty:
                raise InstallError("Время ожидания Nexus истекло. Можно повторить этот файл.") from None
            if result is None:
                raise InstallAborted("Ожидание Nexus отменено.")
            return result
        finally:
            self.ui_request(setattr, self, "waiting_for", None)
            self.ui_request(self.cancel_wait_btn.configure, {"state": "disabled"})

    def _cancel_browser_wait(self):
        if self.waiting_for and self.waiting_for[1].empty():
            self.waiting_for[1].put_nowait(None)

    def _install_selected(self, choose_file=False):
        row = self._selected_row()
        if not row:
            self.status("Выбери мод в списке.")
            return
        if not [k for k in self.cfg["api_keys"] if k.get("valid")]:
            self.status("Сначала задай ключ API (Настройки → Аккаунт Nexus).")
            self._dialog_keys()
            return
        if not valid_game_dir(self.cfg.get("game_dir")):
            self.status("Сначала укажи папку игры (Настройки → Папка игры).")
            return
        if self.cfg.get("one_click") and not choose_file:
            self._begin_install(self._worker_chain, row["id"], row["name"])
            return
        self.status("Получаю файлы мода…")
        self._begin_install(self._worker_install, row["id"], None, None, row["name"])

    def _worker_install(self, mod_id, file_id=None, nxm=None, mod_name=None):
        """Install a selected Nexus file through the same dependency queue as the catalog."""
        if not self.api.valid_keys():
            raise NoKeyError("Подключите Nexus и повторите загрузку файла.")
        if file_id is None:
            files = self.api.mod_files(mod_id)
            if not self._main_files(files):
                raise InstallError("На Nexus нет основного файла этого мода. Для дополнительного файла используйте его ссылку Nexus или импорт архива.")
            file_id = self.ui_request(self._choose_main_file, files)
            if not file_id:
                self.ui_request(self.status, "Выбор файла отменён.")
                return
        if not mod_name:
            try:
                mod_name = self.api.mod_details(mod_id).get("name")
            except Exception as error:
                log("Nexus mod name: %s" % error)
        self._worker_chain(mod_id, mod_name, file_id, nxm)

    def _dl_progress(self, done, total):
        now = time.time()
        if now - getattr(self, "_last_dl_ui", 0) < 0.25:
            return
        self._last_dl_ui = now
        if total:
            self.ui_request(self.dl_bar.configure, {"value": min(100, 100 * done / total)})
            self.ui_request(self.status, "Скачиваю: %.1f MB / %.1f MB"
                            % (done / 1048576, total / 1048576))
        else:
            self.ui_request(self.status, "Скачиваю: %.1f MB" % (done / 1048576))

    # ------------------------------------------------- установка в 1 клик
    def _install_chain(self):
        row = self._selected_row()
        if not row:
            self.status("Выбери мод в списке.")
            return
        if not [k for k in self.cfg["api_keys"] if k.get("valid")]:
            self.status("Сначала задай ключ API (Настройки → Аккаунт Nexus).")
            self._dialog_keys()
            return
        if not valid_game_dir(self.cfg.get("game_dir")):
            self.status("Сначала укажи папку игры (Настройки → Папка игры).")
            return
        self.status("⚡ Собираю цепочку: мод + зависимости…")
        self._begin_install(self._worker_chain, row["id"], row["name"])

    def _install_loaders(self):
        """Базовый набор загрузчиков в 1 клик (уже стоящие пропускаются)."""
        if not [k for k in self.cfg["api_keys"] if k.get("valid")]:
            self.status("Сначала задай ключ API (Настройки → Аккаунт Nexus).")
            self._dialog_keys()
            return
        if not valid_game_dir(self.cfg.get("game_dir")):
            self.status("Сначала укажи папку игры (Настройки → Папка игры).")
            return
        self.status("⚡ Собираю базовый набор загрузчиков…")
        self._begin_install(self._worker_loaders)

    def _worker_loaders(self):
        detected, have_ids = self._checked_frameworks()
        plan = loaders_plan(detected, have_ids)
        if not plan:
            self.ui_request(self.status,
                            "✅ Все базовые загрузчики уже установлены")
            self.ui_request(self._fill_installed)
            return
        self._run_chain_ui(plan, "Файлы загрузчиков установлены. Установите мод и проверьте его в игре.")

    def _checked_frameworks(self):
        directory = self.cfg.get("game_dir")
        detected = detect_frameworks(directory)
        have_ids = self._installed_ids()
        release = game_runtime.cet_release_for_game(directory)
        if release:
            detected["cet"] = game_runtime.cet_matches_release(directory, release)
        for framework in KNOWN_FRAMEWORKS:
            if not detected[framework["key"]]:
                have_ids.discard(framework["mod_id"])
        return detected, have_ids

    def _install_cet(self):
        self._begin_install(self._worker_cet)

    def _worker_cet(self):
        directory = self.cfg.get("game_dir")
        release = game_runtime.cet_release_for_game(directory)
        if not release:
            self.ui_request(self.status, "Для этой версии игры выберите совместимый архив на странице релизов CET.")
            return
        if game_runtime.cet_matches_release(directory, release):
            self.ui_request(self.status, f"CET {release.version} уже на месте. Проверьте его запуск в игре.")
            return
        plan = [{"mod_id": 107, "name": "Cyber Engine Tweaks", "kind": "загрузчик"}]
        self._run_chain_ui(plan, f"CET {release.version} установлен. При первом запуске игра предложит выбрать клавишу оверлея.")

    def _worker_chain(self, mod_id, mod_name, file_id=None, nxm=None):
        name = mod_name or f"Мод Nexus {mod_id}"
        directory = self.cfg.get("game_dir")
        if file_id is None and not (mod_id == 107 and game_runtime.cet_release_for_game(directory)):
            file_id = self._resolve_main(mod_id)
        selected = {"mod_id": mod_id, "name": name, "main": True,
                    "kind": "выбранный мод", "file_id": file_id, "nxm": nxm}
        self._queue_with_dependencies(selected, "Мод и запланированные зависимости установлены. Проверьте мод в игре.")

    def _queue_with_dependencies(self, selected, success):
        mod_id = selected["mod_id"]
        name, file_id = selected["name"], selected.get("file_id")
        self.ui_request(self.status, f"Проверяю зависимости: {name}…")
        detected, have_ids = self._checked_frameworks()
        directory = self.cfg.get("game_dir")
        installed_files = {(entry.get("mod_id"), entry.get("file_id")) for entry in load_manifest()
                           if entry_in_game(entry, directory) and entry.get("mod_id") in have_ids}

        def is_installed(dependency_id, _name, required_file):
            if required_file:
                return (dependency_id, required_file) in installed_files
            framework = framework_by_mod_id(dependency_id)
            return dependency_id in have_ids or bool(framework and detected.get(framework["key"]))

        def manual_satisfied(requirement):
            if requirement.get("kind") == "file_level" and requirement.get("mod_id") == 107:
                return (not (selected.get("archive") and mod_id == 107) and
                        game_runtime.cet_release_for_game(directory) is not None)
            return (requirement.get("kind") == "dlc" and
                    "phantom liberty" in requirement.get("name", "").casefold() and
                    os.path.isdir(os.path.join(directory, "archive", "pc", "ep1")))

        def choose_dependency_file(dependency_id):
            if dependency_id == mod_id or (dependency_id == 107 and game_runtime.cet_release_for_game(directory)):
                return None
            return self._resolve_main(dependency_id)

        requirements = {}
        try:
            plan, manual = build_dependency_plan(mod_id, name, fetch=self.api.mod_requirements,
                                                 is_installed=is_installed, file_id=file_id,
                                                 fetch_for_file=self.api.file_requirements,
                                                 pick_file=choose_dependency_file,
                                                 is_manual_satisfied=manual_satisfied,
                                                 requirements_by_mod=requirements)
        except InstallAborted as ex:
            self.ui_request(self.status, str(ex))
            return
        except Exception as ex:
            raise InstallError("Не удалось проверить зависимости выбранного мода: %s" % redact_links(ex)) from ex
        if manual and not self.ui_request(self._confirm_manual_requirements, manual):
            self.ui_request(self.status, "Установка отменена на проверке зависимостей.")
            return
        for item in [*plan, selected]:
            item["requirements"] = requirements[item["mod_id"]]
        self._run_chain_ui(plan + [{**selected, "requires": tuple(item["mod_id"] for item in plan)}], success)

    def _confirm_manual_requirements(self, requirements):
        labels = {"dlc": "Дополнение игры", "other_game": "Мод для другой игры",
                  "file_level": "Требования выбранного файла",
                  "cycle": "Циклическая ссылка", "incompatible": "Разные версии файла"}
        dlg = Toplevel(self.root)
        dlg.title("Зависимости, требующие проверки")
        dlg.transient(self.root)
        dlg.configure(bg=PANEL, padx=14, pady=14)
        ttk.Label(dlg, text="Проверьте условия авторов перед установкой.").pack(anchor="w", pady=(0, 8))
        details = scrolledtext.ScrolledText(dlg, height=12, width=66, wrap="word", padx=8, pady=8)
        details.pack(fill="both", expand=True)
        for index, requirement in enumerate(requirements):
            label = labels.get(requirement["kind"], "Установить или проверить вручную")
            details.insert("end", f"{requirement['name']} · {label}\n")
            if requirement.get("notes"):
                details.insert("end", requirement["notes"] + "\n")
            if requirement.get("url"):
                tag, url = f"url{index}", requirement["url"]
                details.insert("end", url + "\n", tag)
                details.tag_config(tag, foreground="#2666a0", underline=True)
                details.tag_bind(tag, "<Button-1>", lambda _event, target=url: open_nexus_page(target))
            details.insert("end", "\n")
        details.configure(state="disabled")
        actions = ttk.Frame(dlg)
        actions.pack(fill="x", pady=(8, 0))
        answer = False

        def accept():
            nonlocal answer
            answer = True
            dlg.destroy()

        ttk.Button(actions, text="Отмена", command=dlg.destroy).pack(side="right")
        ttk.Button(actions, text="Продолжить после проверки", command=accept).pack(side="right", padx=8)
        dlg.grab_set()
        dlg.wait_window()
        return answer

    def _run_chain_ui(self, plan, ok_msg):
        self.ui_request(self._open_install_tab, plan)
        failed = []
        failed_ids = set()
        cet_release = game_runtime.cet_release_for_game(self.cfg.get("game_dir")) if any(
            item["mod_id"] == 107 for item in plan) else None
        for index, item in enumerate(plan):
            mid = item["mod_id"]
            requires = item.get("requires", ())
            if failed_ids.intersection(requires):
                failed.append(item)
                failed_ids.add(mid)
                self.ui_request(self._chain_set, mid, "Ожидает зависимостей")
                continue
            try:
                if item.get("archive"):
                    self.ui_request(self._chain_set, mid, "Распаковка и установка")
                    n = self._install_local_archive(item["archive"], item["name"],
                                                    mod_id=mid if isinstance(mid, int) else None,
                                                    file_id=item.get("file_id"), requirements=item.get("requirements"))
                    self.ui_request(self._chain_set, mid, f"✅ Установлено · {n} файлов")
                    continue
                if mid == 107 and cet_release:
                    if item.get("exact_file") and str(item.get("required_version") or "").lstrip("vV") != cet_release.version:
                        raise InstallError(f"Мод требует файл CET {item['file_id']}. Для вашей версии игры проверен CET {cet_release.version}. Выберите совместимый файл мода.")
                    self.ui_request(self._chain_set, mid, f"Скачивание CET {cet_release.version} · GitHub")
                    n = self._grab_and_install(mid, None, cet_release.url, item["name"], release=cet_release)
                    self.ui_request(self._chain_set, mid, f"✅ CET {cet_release.version} · {n} файлов")
                    continue
                self.ui_request(self._chain_set, mid, "Поиск файла")
                fid = item.get("file_id") or self._resolve_main(mid)
                nxm = item.get("nxm")
                url = None
                try:
                    if nxm:
                        url = self._download_link_any_key(mid, fid, nxm)
                    elif self.api.premium_key():
                        url = self.api.download_link(mid, fid, entry=self.api.premium_key())
                except (RuntimeError, NoKeyError) as error:
                    log("Nexus download link: %s" % error)
                if not url:
                    if not self.api.valid_keys():
                        raise NoKeyError("Подключите аккаунт Nexus перед скачиванием.")
                    self.ui_request(self._chain_set, mid, "Подтверди на Nexus")
                    nxm = self._browser_confirmation(mid, fid)
                    url = self._download_link_any_key(mid, fid, nxm)
                self.ui_request(self.dl_bar.configure, {"value": 0})
                self.ui_request(self._chain_set, mid, "Скачивание")
                n = self._grab_and_install(mid, fid, url, item["name"], requirements=item.get("requirements"))
                self.ui_request(self._chain_set, mid, "✅ Установлено · %d файлов" % n)
            except Exception as ex:
                failed.append(item)
                failed_ids.add(mid)
                log(traceback.format_exc())
                self.ui_request(self._chain_set, mid, "❌ " + redact_links(ex))
                self.ui_request(self.tlog, "%s — %s" % (item["name"], redact_links(ex)))
                if isinstance(ex, InstallAborted):
                    for pending in plan[index + 1:]:
                        failed.append(pending)
                        self.ui_request(self._chain_set, pending["mod_id"], "Ожидает повторного запуска")
                    break
        self.ui_request(self._finish_plan, failed, ok_msg, len(plan))

    def _finish_plan(self, failed, ok_msg, count):
        self.dl_bar.configure(value=0 if failed else 100)
        self.retry_plan = failed
        self.retry_message = ok_msg
        self.retry_btn.configure(state="normal" if failed else "disabled")
        self._fill_installed()
        msg = "Установлено %d из %d. Можно повторить оставшиеся." % (count-len(failed), count) if failed else ok_msg
        self.install_summary.set(msg)
        self.status(msg)
        self.tlog(msg)

    def _retry_install(self):
        if self.retry_plan:
            self._begin_install(self._run_chain_ui, list(self.retry_plan), self.retry_message)

    @staticmethod
    def _main_files(files):
        return [file for file in files.get("files", []) if file.get("file_id") and (
            file.get("category_id") == 1 or str(file.get("category_name", "")).upper() == "MAIN"
        )]

    def _resolve_main(self, mod_id):
        files = self.api.mod_files(mod_id)
        mains = self._main_files(files)
        if not mains:
            raise InstallError("На Nexus нет основного файла. Выберите конкретный файл на сайте или установите его архив.")
        primary = [file for file in mains if file.get("is_primary") is True]
        if len(primary) == 1 or len(mains) == 1:
            return (primary or mains)[0]["file_id"]
        selected = self.ui_request(self._choose_main_file, files)
        if not selected:
            raise InstallAborted("Выбор основного файла отменён.")
        return selected

    @staticmethod
    def _mod_page_url(mod_id, fid):
        return SITE_BASE + "%s/mods/%s?tab=files&file_id=%s&nmm=1" % (
            GAME_DOMAIN, mod_id, fid)

    def _download_link_any_key(self, mod_id, fid, nxm=None):
        """Ссылка по nxm-параметрам: сначала ключ того же аккаунта, что кликнул
        на сайте, потом остальные по очереди (с 403 ротация не работает сама)."""
        entries = [e for e in self.api.keys if e.get("valid")]
        uid = str((nxm or {}).get("user_id", ""))
        ordered = ([e for e in entries if str(e.get("user_id")) == uid] +
                   [e for e in entries if str(e.get("user_id")) != uid])
        last = None
        for e in ordered:
            try:
                return self.api.download_link(mod_id, fid, nxm=nxm, entry=e)
            except RuntimeError as ex:
                last = ex
        raise last or NoKeyError("нет валидных ключей")

    def _grab_and_install(self, mod_id, fid, url, mod_name=None, *, release=None, requirements=None):
        mod_name = mod_name or f"Мод Nexus {mod_id}"
        self.ui_request(self.status, f"Скачиваю {mod_name}…")
        with tempfile.TemporaryDirectory(prefix="cybermod_") as work:
            archive = archive_dest(work, url)
            http_get_raw(url, archive, progress=self._dl_progress)
            if release:
                with open(archive, "rb") as stream:
                    verified = hashlib.file_digest(stream, "sha256").hexdigest() == release.archive_sha256
                if not verified:
                    raise InstallError("Скачанный CET не совпадает с SHA-256 официального релиза.")
            return self._install_archive(archive, work, mod_name, mod_id=mod_id, file_id=fid,
                                         version=release.version if release else None, requirements=requirements)

    def _build_manual_install_tab(self):
        self.manual_tab = self._page()
        self.nb.add(self.manual_tab, text="Ручная установка")
        card, tab = surface(self.manual_tab, padding=(21, 13))
        card.pack(fill="x")
        tk.Label(tab, text="Установка из архива", bg=PANEL, fg=TEXT,
                 font=(DISPLAY_FONT, 17, "bold")).pack(anchor="w", pady=(0, 10))
        self.manual_game_path = tk.StringVar()
        self.manual_archive_path = tk.StringVar()
        self.manual_nexus_link = tk.StringVar()
        self.manual_note = tk.StringVar()

        def field(label, variable, button, command):
            tk.Label(tab, text=label, bg=PANEL, fg=TEXT, font=(BODY_FONT, 10, "bold")).pack(anchor="w")
            row = tk.Frame(tab, bg=PANEL)
            row.pack(fill="x", pady=(4, 11))
            entry = ttk.Entry(row, textvariable=variable, state="readonly")
            entry.pack(side="left", fill="x", expand=True)
            ttk.Button(row, text=button, command=command).pack(side="left", padx=(8, 0))

        field("Папка Cyberpunk 2077", self.manual_game_path, "Выбрать папку игры…", self._choose_game_dir)
        field("Архив мода · ZIP, 7z или RAR", self.manual_archive_path, "Выбрать архив…", self._choose_manual_archive)
        tk.Label(tab, text="Ссылка на мод Nexus Mods", bg=PANEL, fg=TEXT,
                 font=(BODY_FONT, 10, "bold")).pack(anchor="w")
        link_row = tk.Frame(tab, bg=PANEL)
        link_row.pack(fill="x", pady=(4, 5))
        ttk.Entry(link_row, textvariable=self.manual_nexus_link).pack(side="left", fill="x", expand=True)
        ttk.Button(link_row, text="Вставить", command=self._paste_manual_link).pack(side="left", padx=(8, 0))
        tk.Label(tab, text="Необязательно. Ссылка нужна, чтобы CyberMod нашёл зависимости мода.",
                 bg=PANEL, fg=MUTED, justify="left", wraplength=720).pack(anchor="w", pady=(0, 12))
        ttk.Button(tab, text="Установить", style="Accent.TButton", command=self._start_manual_install).pack(anchor="w")
        tk.Label(tab, textvariable=self.manual_note, bg=PANEL, fg=AMBER,
                 wraplength=720, justify="left").pack(anchor="w", pady=(8, 0))
        self._refresh_manual_game()

    def _refresh_manual_game(self):
        directory = self.cfg.get("game_dir")
        self.manual_game_path.set(directory if valid_game_dir(directory) else "Папка игры ещё не выбрана")

    def _open_manual_install(self):
        self.nb.select(self.manual_tab)
        self._refresh_manual_game()

    def _choose_manual_archive(self):
        archive = filedialog.askopenfilename(parent=self.root, title="Архив мода Cyberpunk 2077",
                                             filetypes=[("Архивы модов", "*.zip *.7z *.rar")])
        if archive:
            self.manual_archive_path.set(archive)
            self.manual_note.set("")

    def _paste_manual_link(self):
        try:
            self.manual_nexus_link.set(self.root.clipboard_get().strip())
        except tk.TclError:
            self.manual_note.set("Сначала скопируйте ссылку на страницу мода Nexus Mods.")

    def _start_manual_install(self):
        archive = self.manual_archive_path.get()
        if not os.path.isfile(archive) or os.path.splitext(archive)[1].lower() not in (".zip", ".7z", ".rar"):
            self.manual_note.set("Выберите скачанный архив ZIP, 7z или RAR.")
            return
        if not valid_game_dir(self.cfg.get("game_dir")):
            self.manual_note.set("Выберите папку Cyberpunk 2077, содержащую bin/x64/Cyberpunk2077.exe.")
            return
        try:
            mod_id, file_id = parse_manual_nexus_link(self.manual_nexus_link.get())
        except ValueError as error:
            self.manual_note.set(str(error))
            return
        if mod_id and not self.api.valid_keys():
            self.manual_note.set("Для проверки по ссылке подключите аккаунт Nexus в настройках. Без ссылки можно установить архив локально.")
            return
        self.manual_note.set("")
        self._begin_install(self._worker_manual_chain, archive, mod_id, file_id)

    def _worker_manual_chain(self, archive, mod_id, file_id):
        name = os.path.splitext(os.path.basename(archive))[0]
        item = {"mod_id": mod_id or "local", "name": name, "archive": archive,
                "file_id": file_id, "kind": "локальный архив", "main": True}
        success = f"{name} установлен. Проверьте мод в игре."
        if mod_id:
            self._queue_with_dependencies(item, success)
        else:
            self._run_chain_ui([item], success)

    def _install_local_archive(self, archive, name, *, mod_id=None, file_id=None, requirements=None):
        with tempfile.TemporaryDirectory(prefix="cybermod_local_") as work:
            return self._install_archive(archive, work, name, mod_id=mod_id, file_id=file_id,
                                         local_id=f"archive:{name.casefold()}", interactive=True, requirements=requirements)

    def _worker_local(self, archive):
        name = os.path.splitext(os.path.basename(archive))[0]
        count = self._install_local_archive(archive, name)
        self.ui_request(self._fill_installed)
        self.ui_request(self.status, f"{name} · установлено {count} файлов. Проверьте мод в игре.")

    def _confirm_replacements(self, name, paths):
        sample = "\n".join(paths[:6])
        if len(paths) > 6:
            sample += f"\n…и ещё {len(paths) - 6}"
        return messagebox.askyesno(
            "Существующие файлы",
            f"«{name}» заменит файлы, которые CyberMod не устанавливал. Они могут принадлежать другому моду.\n\n"
            f"{sample}\n\nСохранить резервные копии и продолжить?",
            parent=self.root, default="no")

    def _install_archive(self, archive, work, name, *, mod_id=None, file_id=None, local_id=None,
                         version=None, interactive=False, requirements=None):
        directory = self.cfg.get("game_dir")
        if not valid_game_dir(directory):
            raise InstallError("Выбранная папка Cyberpunk больше недоступна.")
        self.ui_request(self.status, f"Распаковываю {name}…")
        unpacked = os.path.join(work, "unpacked")
        os.makedirs(unpacked, exist_ok=True)
        extract_archive(archive, unpacked)
        selections = None
        config = find_fomod_config(unpacked)
        if config:
            steps = parse_fomod(config)
            if self.cfg.get("one_click") and not interactive:
                selections = default_fomod_selections(steps)
            else:
                selections = self.ui_request(self._dialog_fomod, steps)
                if selections is None:
                    raise InstallAborted("Установка отменена при выборе вариантов FOMOD.")
        record = {"name": name, "mod_id": mod_id, "file_id": file_id, "local_id": local_id, "version": version,
                  "game_version": game_runtime.game_version(os.path.join(directory, game_runtime.GAME_EXE)),
                  "requirements": requirements,
                  "installed_at": time.strftime("%Y-%m-%d %H:%M")}
        confirm = (lambda paths: self.ui_request(self._dialog_unknown, paths)) if interactive else (lambda paths: False)
        result = install_extracted(unpacked, directory, name, selections=selections,
                                   dialog_unknown=confirm, record=record,
                                   confirm_replacements=lambda paths: self.ui_request(self._confirm_replacements, name, paths))
        count = len(result["installed"])
        self.ui_request(self.tlog, f"{name} · установлено файлов: {count}")
        return count

    def _open_install_tab(self, plan):
        self.nb.select(self.install_tab)
        self._chain_tree.delete(*self._chain_tree.get_children())
        self.retry_plan = []
        self.retry_btn.configure(state="disabled")
        self.install_summary.set("В очереди: %d" % len(plan))
        for item in plan:
            self._chain_tree.insert("", "end", iid=str(item["mod_id"]),
                                    values=(item["name"], item.get("kind", ""), "В очереди"))

    def _chain_set(self, mod_id, txt):
        row = str(mod_id)
        self._chain_tree.set(row, "state", txt)
        tag = "complete" if txt.startswith("✅") else "failed" if txt.startswith("❌") else "running"
        self._chain_tree.item(row, tags=(tag,))
        self._chain_tree.see(row)

    # ------------------------------------------------------------- удаление
    def _fill_installed(self):
        self._invalidate_scan()
        self._scan_if_needed()
        self._refresh_inventory()

    def _refresh_inventory(self):
        directory = self.cfg.get("game_dir")
        self._inventory_revision += 1
        revision = self._inventory_revision
        if directory != self._inventory_directory:
            self._inventory_directory = directory
            self._apply_install_data(revision, [], [], {})
        if directory:
            self.run_bg(self._read_install_data, revision, directory)

    def _read_install_data(self, revision, directory):
        entries = [entry for entry in load_manifest() if entry_in_game(entry, directory)]
        counts = [sum(_is_child(directory, path) and os.path.isfile(path) for path in entry.get("files", []))
                  for entry in entries]
        self.ui_request(self._apply_install_data, revision, entries, counts, detect_frameworks(directory))

    def _apply_install_data(self, revision, entries, counts, loaders):
        if revision != self._inventory_revision:
            return
        ids = {entry["mod_id"] for entry, count in zip(entries, counts)
               if entry.get("mod_id") and count and count == len(entry["files"])}
        if list(self._visible_entries.values()) != entries or counts != self._present_counts:
            self._present_counts = counts
            self.inst_tree.delete(*self.inst_tree.get_children())
            self._visible_entries = {str(index): entry for index, entry in enumerate(entries)}
            self.installed_count.set("В CyberMod: %d" % len(entries))
            for index, entry in enumerate(entries):
                total = len(entry.get("files", []))
                tags = ("alternate",) if index % 2 else ()
                if not total or counts[index] < total:
                    tags += ("missing",)
                self.inst_tree.insert("", "end", iid=str(index), values=(
                    entry.get("name", "?"), f"{counts[index]} из {total}", entry.get("installed_at", "—"),
                    entry.get("mod_id") or "—"), tags=tags)
        for mod_id in self._catalog_installed_ids ^ ids:
            iid = str(mod_id)
            if self.tree.exists(iid):
                item = self.tree.item(iid)
                tags = tuple(tag for tag in item["tags"] if tag != "inst")
                values = list(item["values"])
                name = self._rows_by_id[mod_id].get("name", "без названия")
                values[0] = "✅ " + name if mod_id in ids else name
                self.tree.item(iid, tags=tags + (("inst",) if mod_id in ids else ()), values=values)
        changed = self._catalog_installed_ids != ids or self._loader_files != loaders
        self._catalog_installed_ids = ids
        self._loader_files = loaders
        info = self.desc_cache.get(self._desc_selection)
        if changed and info and info.get("reqs"):
            pos = self.desc_txt.yview()[0]
            self._fill_desc(info)
            self.desc_txt.yview_moveto(pos)
        for key, dot in self.dots2.items():
            present = loaders.get(key, False)
            dot.set_state("ok" if present else "off")
            self.dot_lbl2[key].configure(fg=GREEN if present else MUTED)

    def _uninstall_selected(self):
        if self.active_install or self._game_launching or self._game_process_running():
            self.status("Закройте игру и дождитесь завершения установки.")
            return
        sel = self.inst_tree.selection()
        if not sel:
            self.status("Выбери мод в списке «Установленное».")
            return
        entry = self._visible_entries.get(sel[0])
        if entry is None:
            return
        name = entry.get("name", "мод")
        if not messagebox.askyesno(APP_NAME, "Удалить установленные файлы мода «%s»?" % name):
            return
        self.status("Удаляю мод…")
        self._begin_install(self._worker_uninstall, entry, self.cfg.get("game_dir"))

    def _worker_uninstall(self, entry, directory):
        try:
            with _mod_files_lock:
                if entry in load_manifest(strict=True):
                    n = uninstall_entry(entry, directory, save=True)
                    self.ui_request(self.status, "🗑 Обработано файлов мода: %d" % n)
                else:
                    self.ui_request(self.status, "Мод уже удалён из списка.")
        except (InstallError, OSError) as ex:
            self.ui_request(self.status, "❌ Ошибка удаления: %s" % ex)
        self.ui_request(self._fill_installed)


def uninstall_entry(entry, game_dir=None, *, save=False):
    """Restore replaced originals and preserve any files another mod still owns."""
    with _mod_files_lock:
        remaining = [item for item in load_manifest(strict=True) if item != entry]
        occupied = _owned_paths(remaining)
        root = entry.get("game_dir") or game_dir
        if save and not root:
            raise InstallError("Сначала укажите папку игры.")
        hashes = entry.get("file_hashes", {})
        originals = entry.get("originals", {})
        actions = {}
        for path in entry.get("files", []):
            key = _path_key(path)
            if key in occupied:
                continue
            if root and not _is_child(root, path):
                raise InstallError("Файл мода выходит за пределы папки игры: %s" % path)
            if os.path.lexists(path) and not os.path.isfile(path):
                raise InstallError("Путь мода больше не является файлом: %s" % path)
            if key in hashes and os.path.isfile(path) and _mod_file_hash(path) != hashes[key]:
                raise InstallError("Файл был изменён вне CyberMod: %s" % path)
            original = _original_mod_file(originals[key]) if key in originals else None
            if original or os.path.isfile(path):
                actions[key] = (path, original)

        with _mod_file_changes([path for path, _original in actions.values()]) as (_snapshots, apply):
            for path, original in actions.values():
                apply(path, original)
            if save:
                save_manifest(remaining)

        for path, original in actions.values():
            if original and save:
                try:
                    os.remove(original)
                except OSError:
                    pass
            elif original is None:
                directory = os.path.dirname(path)
                if root and _is_child(root, directory):
                    try:
                        os.rmdir(directory)
                    except OSError:
                        pass
        return len(actions)


# ----------------------------------------------------------------------------
# Точка входа
# ----------------------------------------------------------------------------
def launch_gui(initial_nxm=None):
    root = Tk()
    app = App(root, initial_nxm=initial_nxm)
    root.protocol("WM_DELETE_WINDOW", app.on_close)
    root.mainloop()


def run_selftest():
    """Самопроверка без сети и GUI."""
    global CONFIG_DIR, CONFIG_PATH, MANIFEST_PATH
    tmp_cfg = tempfile.mkdtemp(prefix="cybermod_test_")
    old = (CONFIG_DIR, CONFIG_PATH, MANIFEST_PATH)
    CONFIG_DIR = tmp_cfg
    CONFIG_PATH = os.path.join(tmp_cfg, "config.json")
    MANIFEST_PATH = os.path.join(tmp_cfg, "installed.json")
    checks = []

    def ok(name, cond, info=""):
        checks.append(name)
        assert cond, "%s %s" % (name, info)

    # конфиг + миграция
    cfg = load_config()
    cfg["api_keys"] = [{"key": "a" * 40}]
    save_config(cfg)
    ok("config", load_config()["api_keys"][0]["key"] == "a" * 40)
    json.dump({"api_key": "b" * 40}, open(CONFIG_PATH, "w"))
    ok("migration", load_config()["api_keys"][0]["key"] == "b" * 40)

    # nxm parse
    n = parse_nxm_url("nxm://cyberpunk2077/mods/1234/files/5678?key=K&expires=9&user_id=U")
    ok("nxm", (n["mod_id"], n["file_id"], n["key"]) == (1234, 5678, "K"))

    # strip_html
    h = strip_html("<div class='bbcode'>Привет &amp; мир<br>строка <b>жирная</b></div>")
    ok("strip_html", "Привет & мир" in h and "строка" in h and "<" not in h, repr(h))

    # safe_name
    ok("safe_name", safe_name("Cool: Mod?") == "Cool_ Mod_", safe_name("Cool: Mod?"))

    # ротация ключей
    api = NexusAPI([{"key": "k0", "valid": True}, {"key": "k1", "valid": True},
                    {"key": "k2", "valid": True}])
    ok("api.keys", len(api.valid_keys()) == 3)
    api.keys[0]["cooldown"] = time.time() + 60
    ok("api.cooldown", all(k["key"] != "k0" for k in api.valid_keys()))
    ok("api.no_premium", api.premium_key() is None)

    tmp = tempfile.mkdtemp(prefix="cybermod_test_")
    game = os.path.join(tmp, "game")
    os.makedirs(game, exist_ok=True)

    # zip: CET-мод с общим префиксом
    zcet = os.path.join(tmp, "cet.zip")
    with ZipFile(zcet, "w") as z:
        z.writestr("CoolMod/init.lua", "print('hi')")
        z.writestr("CoolMod/ui/A.png", "")
    exd = os.path.join(tmp, "e1")
    os.makedirs(exd)
    extract_archive(zcet, exd)
    res = install_extracted(exd, game, "CoolMod")
    ok("cet.count", len(res["installed"]) == 2, str(res))
    ok("cet.lua", any("cyber_engine_tweaks" in p and p.endswith("init.lua")
                      for p in res["installed"]), str(res))
    ok("cet.no_double_dir", not any("CoolMod" + os.sep + "CoolMod" in p
                                    for p in res["installed"]))

    # zip: архив-мод
    zmod = os.path.join(tmp, "mod.zip")
    with ZipFile(zmod, "w") as z:
        z.writestr("MyMod.archive", "")
    exd2 = os.path.join(tmp, "e2")
    os.makedirs(exd2)
    extract_archive(zmod, exd2)
    res2 = install_extracted(exd2, game, "MyMod")
    ok("archive.install", any("archive" + os.sep + "pc" + os.sep + "mod" in p
                              for p in res2["installed"]), str(res2))

    # zip: REDmod
    zr = os.path.join(tmp, "redmod.zip")
    with ZipFile(zr, "w") as z:
        z.writestr("mods/TimeDilation/info.json", '{"name":"TimeDilation","version":"1.0"}')
        z.writestr("mods/TimeDilation/custom/sound.dat", "")
    exd3 = os.path.join(tmp, "e3")
    os.makedirs(exd3)
    extract_archive(zr, exd3)
    res3 = install_extracted(exd3, game, "TimeDilation")
    ok("redmod.install", set(res3["installed"]) == {
        os.path.join(game, "mods", "TimeDilation", "info.json"),
        os.path.join(game, "mods", "TimeDilation", "custom", "sound.dat"),
    }, str(res3))

    # разные типы файлов
    ok("scan.dll", scan_loose("plugin.dll", "X")[0].startswith("red4ext/plugins/"))
    ok("scan.reds", scan_loose("thing.reds", "X")[0].startswith("r6/scripts/"))
    ok("scan.tweak", scan_loose("tweaks.toml", "X")[0].startswith("r6/tweaks/"))
    ok("scan.ini", scan_loose("tweaks.ini", "X")[0].startswith("engine/config/"))
    ok("scan.full_structure", scan_loose("archive/pc/mod/x.archive", "X")[0] ==
       "archive/pc/mod/x.archive")

    # loose-файл «как есть» → unknown
    zl = os.path.join(tmp, "loose.zip")
    with ZipFile(zl, "w") as z:
        z.writestr("readme.txt", "hello")
    exd4 = os.path.join(tmp, "e4")
    os.makedirs(exd4)
    extract_archive(zl, exd4)
    res4 = install_extracted(exd4, game, "LooseMod")
    ok("loose.unknown", len(res4["unknown"]) == 1, str(res4))

    # манифест + uninstall
    manifest_add({"name": "MyMod", "files": res2["installed"]}, entries=[])
    ent = load_manifest()
    ok("manifest", ent and ent[0]["name"] == "MyMod")
    n = uninstall_entry(ent[0])
    ok("uninstall", n == 1 and not os.path.isfile(res2["installed"][0]))

    # FOMOD
    fomod_src = os.path.join(tmp, "FomodMod")
    os.makedirs(os.path.join(fomod_src, "fomod"), exist_ok=True)
    os.makedirs(os.path.join(fomod_src, "options", "red"), exist_ok=True)
    os.makedirs(os.path.join(fomod_src, "options", "blue"), exist_ok=True)
    open(os.path.join(fomod_src, "fomod", "ModuleConfig.xml"), "w",
         encoding="utf-8").write(
        "<config xmlns='http://foo'>"
        "<installSteps order='Explicit'><installStep name='Основные файлы'>"
        "<optionalFileGroups order='Explicit'><group name='Цвет' type='SelectExactlyOne'>"
        "<options order='Explicit'>"
        "<option name='Красная'><description>Красная куртка</description>"
        "<files><file source='options/red' destination='opt/red'/></files></option>"
        "<option name='Синяя' defaultType='Default'>"
        "<files><file source='options/blue' destination='opt/blue'/></files></option>"
        "</options></group></optionalFileGroups>"
        "</installStep></installSteps></config>")
    open(os.path.join(fomod_src, "options", "red", "jacket.archive"), "w").write("r")
    open(os.path.join(fomod_src, "options", "blue", "jacket.archive"), "w").write("b")
    steps = parse_fomod(find_fomod_config(fomod_src))
    ok("fomod.parse", len(steps) == 1 and
       steps[0]["groups"][0]["type"] == "SelectExactlyOne", str(steps))
    try:
        install_extracted(fomod_src, game, "FomodMod")
        ok("fomod.needs", False)
    except NeedsFOMOD:
        ok("fomod.needs", True)
    sel = default_fomod_selections(steps)
    ok("fomod.default", sel.get("Цвет") == ["Синяя"], str(sel))
    res5 = install_extracted(fomod_src, game, "FomodMod", selections=sel)
    ok("fomod.install", any("opt" + os.sep + "blue" + os.sep + "jacket.archive" in p
                            for p in res5["installed"]), str(res5))
    sel2 = {"Цвет": ["Красная"]}
    res6 = install_extracted(fomod_src, game, "FomodMod", selections=sel2)
    ok("fomod.other", any("opt" + os.sep + "red" in p for p in res6["installed"]) and
       not any("opt" + os.sep + "blue" in p for p in res6["installed"]))

    # прочее
    ok("valid_game_dir", not valid_game_dir(tmp))
    ok("fmt_num", fmt_num(12345) == "12 345")
    ok("fmt_time", len(fmt_time(0)) == 10)

    # зависимости из описания (fallback для свежих модов)
    reqs = parse_requirements_from_description(
        '<p>Required: <a href="https://www.nexusmods.com/cyberpunk2077/mods/107">'
        'Cyber Engine Tweaks</a> и <a href="/cyberpunk2077/mods/4198">ArchiveXL</a></p>',
        399884)
    ok("reqs.links", {r["mod_id"] for r in reqs} == {107, 4198}, str(reqs))
    reqs2 = parse_requirements_from_description("<p>Requires TweakXL to work</p>", 1)
    ok("reqs.fw", any(r["mod_id"] == 4197 for r in reqs2), str(reqs2))
    ok("reqs.self", all(r["mod_id"] != 399884 for r in reqs))
    ok("fw.by_id", framework_by_mod_id(107)["key"] == "cet")
    ok("fw.by_name", framework_by_name("Requires ArchiveXL")["key"] == "archivexl")
    ok("fw.word_boundary", framework_by_name("rocket launcher") is None)

    # detect_frameworks на фейковой папке игры
    g2 = os.path.join(tmp, "game2")
    os.makedirs(os.path.join(g2, "red4ext", "plugins"), exist_ok=True)
    open(os.path.join(g2, "red4ext", "plugins", "ArchiveXL.dll"), "w").write("x")
    os.makedirs(os.path.join(g2, "bin", "x64", "plugins", "cyber_engine_tweaks"),
                exist_ok=True)
    ok("detect.cet.partial", not detect_frameworks(g2)["cet"])
    open(os.path.join(g2, game_runtime.CET_PLUGIN), "wb").close()
    open(os.path.join(g2, game_runtime.CET_LOADER), "wb").close()
    fdet = detect_frameworks(g2)
    ok("detect.archivexl", fdet["archivexl"] is True, str(fdet))
    ok("detect.cet", fdet["cet"] is True)
    ok("detect.red4ext", fdet["red4ext"] is False)
    ok("detect.tweakxl", fdet["tweakxl"] is False)

    # план загрузчиков: пропускает уже установленные
    plan = loaders_plan(fdet, set())
    ids = {p["mod_id"] for p in plan}
    ok("loaders.skip_cet_axl", 107 not in ids and 4198 not in ids, str(ids))
    ok("loaders.has_red4ext", 2380 in ids and 4197 in ids and 7780 in ids, str(ids))
    ok("loaders.kind", all(p["kind"] == "загрузчик" for p in plan))
    plan2 = loaders_plan(fdet, {2380})
    ok("loaders.skip_manifest", 2380 not in {p["mod_id"] for p in plan2})
    ok("fw.by_key", framework_by_key("tweakxl")["mod_id"] == 4197)
    ok("ping.dead", instance_alive() is False)  # в тестовом конфиге порта нет

    # v2-строка каталога
    row = mod_row_v2({"modId": "107", "name": "Cyber Engine Tweaks",
                      "author": "yamashi", "version": "1.38.1",
                      "endorsements": 250217, "downloads": 20638625,
                      "updatedAt": "2026-10-26T01:28:58Z",
                      "category": "Modders Resources", "summary": "<b>CET</b>"})
    ok("v2.row", row and row["id"] == 107 and row["name"] == "Cyber Engine Tweaks"
       and row["cat_str"] == "Modders Resources" and row["endorse"] == 250217, str(row))
    ok("v2.iso", abs(iso_ts("2026-10-26T01:28:58Z")) > 1500000000, str(iso_ts("2026-10-26T01:28:58Z")))
    ok("v2.bad", mod_row_v2({"modId": None}) is None)

    # BBCode → HTML
    h = bbcode_to_html("[size=4][b]Hi[/b][/size] [color=#ff5ca8]ANY[/color] "
                       "[u]and[/u] [img]https://x/y.jpg[/img]")
    ok("bbcode.styles", "font-size:16px" in h and "<b>Hi</b>" in h and
       "color:#ff5ca8" in h and "<u>and</u>" in h and
       '<img src="https://x/y.jpg">' in h, h)
    h2 = bbcode_to_html("[list][*]a[*]b[/list] [youtube]abc123XYZ_-[/youtube] "
                        "[url=https://nexusmods.com]site[/url] [weird]x[/weird]")
    ok("bbcode.list", "<li>a<li>b" in h2 and
       "img.youtube.com/vi/abc123XYZ_-" in h2 and
       '<a href="https://nexusmods.com">site</a>' in h2 and
       "[weird]" not in h2 and "</weird>" not in h2, h2)
    ok("bbcode.quote", "<blockquote" in bbcode_to_html("[quote]цитата[/quote]"))

    # перевод описаний: нарезка строк и парсер ответа Google
    pc = tr_pieces("aaa\n\nbbb ccc")
    ok("tr.pieces", pc == [(0, "aaa"), (1, ""), (2, "bbb ccc")], str(pc))
    pl = tr_pieces("x" * 80, 30)
    ok("tr.long", len(pl) == 3 and all(i == 0 for i, _ in pl)
       and "".join(c for _, c in pl) == "x" * 80, str([len(c) for _, c in pl]))
    pr = parse_tr_response([["привет", "ru"], [" мир", "ru"]], 2)
    ok("tr.parse", [x[0] for x in pr] == ["привет", " мир"]
       and all(x[1] == "ru" for x in pr), str(pr))
    ok("tr.flat", parse_tr_response(["привет", "ru"], 1)[0][0] == "привет")
    try:
        parse_tr_response([["a"], ["b"]], 3)
        ok("tr.bad", False, "не поймали недобор строк")
    except RuntimeError:
        ok("tr.bad", True)

    # nxm-запись реестра: старый формат (без пересылки) должен браковаться
    ok("nxm.old_cmd", not _nxm_cmd_ok('"C:\\old\\v1.exe" "%1"'))
    valid_nxm_command = _nxm_command()
    ok("nxm.new_cmd", _nxm_cmd_ok(valid_nxm_command))
    ok("nxm.empty_cmd", not _nxm_cmd_ok(""))
    # ключи Nexus кончаются на '=' — фильтр add_keys их больше не бракует
    ok("keys.eq", re.fullmatch(r"[A-Za-z0-9_\-+=]+", "AbCdEf1234567890AbCdEf1234567890==")
       is not None)

    shutil.rmtree(tmp, ignore_errors=True)
    shutil.rmtree(tmp_cfg, ignore_errors=True)
    CONFIG_DIR, CONFIG_PATH, MANIFEST_PATH = old
    print("SELFTEST OK — все проверки пройдены (%d)" % len(checks))
    return 0


def configure_profile(directory):
    global ISOLATED_PROFILE, CONFIG_DIR, CONFIG_PATH, MANIFEST_PATH, LOG_TXT
    ISOLATED_PROFILE = True
    CONFIG_DIR = os.path.abspath(directory)
    CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
    MANIFEST_PATH = os.path.join(CONFIG_DIR, "installed.json")
    LOG_TXT = os.path.join(CONFIG_DIR, "log.txt")


def main():
    parser = argparse.ArgumentParser(prog=APP_NAME)
    parser.add_argument("--profile-dir")
    parser.add_argument("--game-dir")
    parser.add_argument("--register-nxm", metavar="LINK")
    parser.add_argument("--detach-nxm", action="store_true")
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("link", nargs="?")
    args = parser.parse_args()
    if args.profile_dir:
        configure_profile(args.profile_dir)
    if args.detach_nxm:
        restore_nxm_handler()
        return
    if args.selftest:
        try:
            result = run_selftest()
        except Exception:
            log(traceback.format_exc())
            if sys.stderr is not None:
                traceback.print_exc()
            result = 1
        log("Самопроверка завершилась с кодом %d" % result)
        sys.exit(result)
    url = args.register_nxm or args.link
    if url and parse_nxm_url(url)["game"].casefold() != GAME_DOMAIN:
        return
    handle, first = profile_mutex()
    try:
        if not first:
            if url:
                if not forward_nxm_url(url):
                    log("Работающий экземпляр не подтвердил приём ссылки Nexus.")
                    raise InstallError("CyberMod Desktop не принял ссылку Nexus. Повторите загрузку или вставьте ссылку в приложении.")
            else:
                try:
                    _local_call("/focus", 1)
                except OSError:
                    pass
            return
        if args.game_dir:
            if not valid_game_dir(args.game_dir):
                raise InstallError("В заданной папке отсутствует Cyberpunk2077.exe.")
            cfg = load_config()
            cfg["game_dir"] = os.path.realpath(args.game_dir)
            save_config(cfg)
        launch_gui(initial_nxm=url)
    finally:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
        kernel.CloseHandle(handle)


if __name__ == "__main__":
    main()
