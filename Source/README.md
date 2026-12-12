# CyberMod Desktop 3.4.1 · исходники

Менеджер модов Cyberpunk 2077 для Windows 10/11 x64. Основан на CyberMod 2.4.0. В приложении сохранены каталог Nexus, окно первого запуска, установка пакетов, журнал и управление установленными модами.

## Запуск и сборка

Установите Python 3.12 x64 с Tcl/Tk, 7-Zip и Inno Setup 6.7 или 7 на ПК для сборки. В PowerShell из этой папки запустите команды.

```powershell
python -m pip install -r requirements.txt
python main.py
.\build.ps1 -InnoCompiler 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe'
```

Скрипт создаёт оконную сборку в `../.work/payload`. Установщик `Setup.exe` и его SHA-256 сохраняются в `../Release`. `-ApplicationOnly` нужен для сборки самого приложения без установщика. `build.bat` запускает тот же скрипт из командной строки Windows.

Pillow входит в сборку и используется для адаптивной шапки и обложек Nexus. Для обложек разрешены JPEG, PNG и WebP с публичного сервера изображений Nexus по HTTPS. При недоступности картинки описание остаётся доступным. Лицензия Pillow поставляется в каталоге `_internal/pillow-12.3.0.dist-info/licenses`.

Сборка включает консольные файлы 7-Zip 26.06, их лицензию и соответствующий архив исходников. При сборке скачанные артефакты сверяются по SHA-256. На ПК пользователя отдельная установка 7-Zip не нужна. [7-Zip 26.06](https://github.com/ip7z/7zip/releases/tag/26.06)

## Проверки

```powershell
python main.py --profile-dir '..\.work\selftest-profile' --selftest
python -m unittest test_transfer
python -m unittest test_catalog test_mod_description test_mod_requirements test_mod_health
python test_chain_e2e.py
```

Сквозной тест использует временную игру и сервер Nexus, запущенный на локальном адресе. Интеграционные действия с игрой можно проверять с отдельным профилем и путём к копии игры.

```powershell
python main.py --profile-dir 'C:\Test\CyberModProfile' --game-dir 'D:\Test\Cyberpunk 2077'
```

При обычном запуске данные лежат в `%LOCALAPPDATA%\CyberMod Desktop`. Список установленного фильтруется по выбранной папке игры. Старый профиль `%LOCALAPPDATA%\CyberMod` остаётся самостоятельным. Установка приложения не меняет обработчик `nxm://`. Его можно назначить из приложения, а при удалении CyberMod восстанавливает предыдущую запись, если соответствующий обработчик всё ещё принадлежит ему.

## Файлы

- `main.py` — интерфейс, Nexus API, очередь загрузки, импорт архивов, транзакции установки и удаления.
- `game_runtime.py` — версия EXE игры, проверка CET, таблица проверенных релизов CET и развёртывание REDmod.
- `mod_requirements.py` — опубликованные требования Nexus, порядок установки и совместимые варианты файлов.
- `mod_description.py` — быстрый текстовый предпросмотр описаний Nexus со ссылками.
- `mod_page.py` — адаптивная страница мода с прокруткой и изображением. Нажатие Esc возвращает к списку.
- `mod_health.py` — проверка каталога игры, загрузчиков, файлов, сохранённых требований, журналов и идентификаторов ресурсов RDAR v12. Индексы читаются без распаковки с общим лимитом в миллион записей. [Описание форматов REDmodding](https://wiki.redmodding.org/cyberpunk-2077-modding/for-mod-creators-theory/files-and-what-they-do/file-formats)
- `neon_theme.py`, `city_header.py`, `neon_header.png`, `neon_backdrop.png` — палитра, элементы интерфейса и фоны. Фоны загружаются из пакета приложения при запуске.
- `setup.iss`, `build.ps1`, `build.bat`, `requirements.txt` — сборка Windows и установщика.
- `test_transfer.py`, `test_catalog.py`, `test_mod_description.py`, `test_mod_requirements.py`, `test_mod_health.py`, `test_chain_e2e.py` — тесты каталога, чтения описаний, зависимостей, диагностики и установки.

Архив CET 1.39.0 загружается по запросу с официальной страницы проекта для игры 2.51. Код проверяет SHA-256 архива и основных файлов CET. [Релиз и контрольная сумма](https://github.com/maximegmd/CyberEngineTweaks/releases/tag/v1.39.0)
