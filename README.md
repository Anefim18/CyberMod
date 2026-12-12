# CyberMod Desktop

**English** · [Русский](docs/README.ru.md) · [Українська](docs/README.uk.md)

**A mod manager for Cyberpunk 2077 on Windows 10 and 11 (x64).** Browse Nexus Mods, install a local archive, and check what actually reached your game folder. CyberMod lists the mod and its dependencies separately, so you can tell when a loader is installed but the mod itself is still waiting for a download.

**[Download Setup.exe](https://github.com/Anefim18/CyberMod/releases/latest/download/Setup.exe)** · [Release 3.4.1](https://github.com/Anefim18/CyberMod/releases/tag/v3.4.1) · [SHA-256](https://github.com/Anefim18/CyberMod/releases/latest/download/SHA256.txt) · [Source code](Source/)

The desktop interface is in Russian. This guide includes the button names you will see on screen. Mod descriptions can be translated into English, Russian or Ukrainian.

![CyberMod catalog showing a selected mod, its requirements and the install button](docs/catalog.jpeg)

*Screenshots show 3.4.0. Version 3.4.1 keeps the written setup guide and removes voice prompts.*

## What you can do

| Task | How CyberMod helps |
| --- | --- |
| Find a mod | Search by name or browse updated, new, popular and top-rated mods. More results load as you scroll. Use **Ещё** to retry a page. |
| Read the requirements | Expand the mod page, compare the listed requirements with the loaders found on your PC and open the author's page. For English, select **АНГЛ** and press **Перевод**. This sends the description to Google Translate. |
| Install a specific version | Pick a main file or import a ZIP, 7Z or RAR archive. Supported FOMOD installers let you choose options before files are copied. |
| Follow a download | Watch each dependency and the main file in **Установка**. If a download fails, **Повторить оставшиеся** retries the unfinished steps. |
| Check the game | Inspect the game version, loader files, saved requirements, missing or modified files, archive overlaps and recent Cyber Engine Tweaks (CET) log entries. |

<details>
<summary>View a mod page at full width</summary>

![Expanded mod page showing the cover, required components and available actions](docs/reader.jpeg)

Use **Развернуть** to expand the page. **Esc** or **К списку** returns to the same row.

</details>

## Install your first mod

Close the game and run **Setup.exe**. Open **CyberMod Desktop** from the Windows Start menu. The installer includes the Python runtime and 7-Zip. It is unsigned. To verify the download, run `Get-FileHash .\Setup.exe -Algorithm SHA256` in PowerShell in your downloads folder and compare the result with [SHA256.txt](https://github.com/Anefim18/CyberMod/releases/latest/download/SHA256.txt).

When asked for the game folder, select the **Cyberpunk 2077** directory that contains `bin\x64\Cyberpunk2077.exe`. If you have multiple copies, choose the one you play. The installed list follows that choice.

### From Nexus Mods

1. Open [Nexus API keys](https://www.nexusmods.com/settings/api-keys) and copy your **Personal API Key**. In the setup wizard, click **Ключ скопирован → Вставить → Проверить ключ**. Confirm the game folder, then click **Завершить → Подключить ссылки Nexus…** so the browser can return downloads to CyberMod.
2. Open **Каталог**. Pick a mod with an effect you can easily check in game. Use **На Nexus** to check the author's supported game versions and **Requirements**.
3. Click **Установить с зависимостями** for the main download, or **Выбрать файл…** to choose a variant. CyberMod queues available Nexus dependencies first. If it asks you to review DLC, external requirements or conflicting versions, follow the author's instructions before continuing.
4. If **Подтверди на Nexus** appears, complete **Mod Manager Download** in the browser. Select **Slow Download** if offered and allow CyberMod to open the link. A free account may require confirmation for each file.
5. Open **Установленное** and look for the mod by name. If you only see loaders, check **Установка** for the next pending file.

### From an archive on your PC

Choose **У меня есть архив** in the wizard or open **Ручная установка → Выбрать архив…**. Select the archive without unpacking it. If you connected Nexus, paste the exact Nexus file link to check its requirements. Without an API key, leave the link blank and install the author's prerequisites yourself. Click **Установить** and complete any package options.

## Launch the game and check the result

1. Open **Диагностика → Проверить моды**. Review any errors and the game path. The scan reads files and logs without changing them.
2. Click **Запустить игру**. For REDmod packages, install the official REDmod DLC first. CyberMod deploys these packages before launch.
3. If the mod uses CET, click **Unbound** beside **Overlay Key** in **CET First Time Setup** and press an unused key such as **F8**. You choose the key. To assign an action to a specific mod, open **Bindings → Hotkeys**, choose another key and click **Save**.
4. Check the effect in game, then exit and run the scan again. **CET загружал** gives the time recorded in the log. Compare it with your last session. An archive-only mod may have no menu or CET entry.

## If something looks wrong

| What you see | What to do |
| --- | --- |
| An older manager opens Nexus links | Close it. Open CyberMod Desktop from Start and use **Настройки → Подключить ссылки Nexus…**. Check the Windows default app for `nxm` links if needed. |
| A file is missing or has changed | Check **Установленное → Файлы в игре** and the path in the report. Verify that you chose the right game copy before reinstalling. |
| **Вне учёта CyberMod** lists files you already had | These files are present in the game but have no matching installation record in CyberMod. A single mod can add several files. Check how you installed it before making changes. |
| Two mods use the same file | CyberMod blocks overwriting a file owned by another managed mod. For an existing unmanaged file with different contents, it asks before backing up and replacing it. |
| Two archives share resources | A compatibility patch may do this deliberately. Check the authors' load order and patch notes. A scan cannot establish that every mod will work together in game. |
| The CET overlay never appeared | Open **Настройки → Проверить игру и CET** after launching once. In 3.4.1 the built-in updater pairs Cyberpunk 2.51 with CET 1.39.0. For other game versions check [CET releases](https://github.com/maximegmd/CyberEngineTweaks/releases). |

**Forgot the overlay key?** Close the game and use **Настройки → Сбросить клавишу CET…**. This backs up and resets **all CET bindings**. Choose a new overlay key the next time CET starts.

**Removing a mod.** Close the game and use **Установленное → Удалить выбранный**. CyberMod restores originals it backed up and preserves files still used by another tracked mod. If a tracked file changed outside CyberMod, review it before trying again.

## Source and support

[Source ZIP for 3.4.1](https://github.com/Anefim18/CyberMod/releases/download/v3.4.1/CyberMod-Desktop-3.4.1-Source.zip) · [Build and test instructions in Russian](Source/README.md) · [Changelog in Russian](CHANGELOG.md) · [Report an issue](https://github.com/Anefim18/CyberMod/issues/new)

Include the CyberMod, Windows, game and mod versions, the file you selected and the step that failed. Remove personal details from screenshots. Keep your API key, `config.json` and private `nxm://` links out of public reports.
