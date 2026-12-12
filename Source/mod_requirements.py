"""Nexus requirement metadata and download ordering for a selected Cyberpunk mod."""

from decimal import Decimal, InvalidOperation
import re
from urllib.parse import urlsplit


_OPTIONAL_NOTE = re.compile(
    r"^(?:[\[(* ]*optional[\])* ]*(?:$|[.:;—–-]|[ ]+(?:for|if)\b)"
    r"|(?:not required|необязательно|опционально)(?:$|\b[.!:;—– -]))",
    re.IGNORECASE,
)


def _positive_id(value):
    value = str(value or "")
    return int(value) if value.isascii() and value.isdecimal() and int(value) else None


def _web_url(value):
    value = (value or "").strip()
    try:
        address = urlsplit(value)
    except ValueError:
        return ""
    return value if address.scheme in ("https", "http") and address.hostname else ""


def is_optional(requirement):
    notes = requirement.get("notes") or ""
    return requirement.get("optional") is True or bool(_OPTIONAL_NOTE.match(notes.strip()))


def fetch_nexus_requirements(graphql, mod_id, game_id, game_domain="cyberpunk2077"):
    """Read legacy structured Nexus requirements, including external links and DLC."""
    mod_id, game_id = int(mod_id), int(game_id)
    requirements = []
    offset = 0
    page_size = 50
    while True:
        response = graphql(
            'query { mod(modId: "%d", gameId: "%d") { legacyModRequirementsEnabled '
            'modRequirements(skipDisabledRequirements: true) { '
            'nexusRequirements(offset: %d, count: %d) { totalCount nodes { '
            'modId modName gameId externalRequirement url notes } } '
            'dlcRequirements { gameExpansion { name } notes } } } }'
            % (mod_id, game_id, offset, page_size)
        )
        mod = response.get("mod")
        metadata = mod.get("modRequirements") if isinstance(mod, dict) else None
        page = metadata.get("nexusRequirements") if isinstance(metadata, dict) else None
        nodes = page.get("nodes") if isinstance(page, dict) else None
        if not isinstance(nodes, list) or not isinstance(page.get("totalCount"), int):
            raise ValueError("Nexus не вернул список требований мода %d." % mod_id)
        if offset == 0:
            if mod.get("legacyModRequirementsEnabled") is False:
                requirements.append({"kind": "file_level", "mod_id": mod_id,
                                     "name": "Требования конкретного файла Nexus",
                                     "notes": "Откройте вкладку Files и проверьте требования выбранного файла.",
                                     "url": "https://www.nexusmods.com/%s/mods/%d?tab=files" % (game_domain, mod_id)})
            for dlc in metadata.get("dlcRequirements") or []:
                expansion = dlc.get("gameExpansion") or {}
                requirements.append({"name": expansion.get("name") or "Дополнение игры",
                                     "notes": dlc.get("notes") or "", "kind": "dlc"})
        for node in nodes:
            identifier = _positive_id(node.get("modId"))
            external = bool(node.get("externalRequirement"))
            target_game = _positive_id(node.get("gameId"))
            if not external and target_game == game_id and identifier == mod_id:
                continue
            kind = "external" if external else "other_game" if target_game != game_id else "mod"
            requirements.append({"mod_id": identifier, "name": node.get("modName") or "Требование Nexus",
                                 "url": _web_url(node.get("url")), "notes": node.get("notes") or "",
                                 "external": external, "kind": kind})
        offset += len(nodes)
        if offset >= page["totalCount"]:
            return requirements
        if not nodes:
            raise ValueError("Nexus вернул неполный список требований мода %d." % mod_id)


def _version_position(version):
    try:
        result = Decimal(str(version.get("position") or "0"))
    except InvalidOperation:
        return Decimal(0)
    return result if result.is_finite() else Decimal(0)


def fetch_file_level_requirements(get_json, file_id, game_id, game_domain="cyberpunk2077"):
    """Translate Nexus v3's compatible-file alternatives and DLC requirements."""
    game_id = int(game_id)
    file_uid = (game_id << 32) | int(file_id)
    base = "mod-file-versions/%d/dependencies" % file_uid
    response = get_json(base + "/ranges/materialized")
    materialized = response.get("data", response).get("dependencies")
    if not isinstance(materialized, list):
        raise ValueError("Nexus не вернул требования для файла %d." % int(file_id))
    definitions = []
    for definition in materialized:
        alternatives = []
        url = ""
        names = []
        for group in definition.get("candidate_mod_files") or []:
            mod = group.get("mod") or {}
            identifier = _positive_id(mod.get("game_scoped_id"))
            target_game = _positive_id((mod.get("game") or {}).get("id"))
            if not identifier or target_game != game_id:
                continue
            name = mod.get("name") or group.get("name") or "Мод %d" % identifier
            if name not in names:
                names.append(name)
            url = "https://www.nexusmods.com/%s/mods/%d?tab=files" % (game_domain, identifier)
            versions = sorted(group.get("candidate_versions") or [], key=_version_position, reverse=True)
            for version in versions:
                compatible_file = _positive_id(version.get("game_scoped_id"))
                if (not compatible_file or version.get("supports_mod_managers") is False
                        or version.get("category") in {"archived", "removed"}
                        or version.get("security_scan_status") in {"quarantined", "pending"}):
                    continue
                alternatives.append({"mod_id": identifier, "name": name, "file_id": compatible_file,
                                     "version": version.get("version"), "url": url})
        definitions.append({"name": " или ".join(names) or "Файл, необходимый выбранному моду",
                            "url": url, "notes": definition.get("notes") or "",
                            "alternatives": alternatives})

    dlc_response = get_json(base + "/dlc")
    dlc_definitions = dlc_response.get("data", dlc_response).get("dlc_dependency_definitions")
    if not isinstance(dlc_definitions, list):
        raise ValueError("Nexus не вернул требования к DLC для файла %d." % int(file_id))
    for definition in dlc_definitions:
        names = tuple(target["name"] for target in definition.get("dlc_targets") or [] if target.get("name"))
        definitions.append({"name": " или ".join(names) or "Дополнение игры", "kind": "dlc",
                            "dlc_names": names})
    return definitions


def build_dependency_plan(mod_id, mod_name, *, fetch, is_installed, file_id=None,
                          fetch_for_file=None, pick_file=None, is_manual_satisfied=None,
                          requirements_by_mod=None):
    """Return prerequisite-first queue items and manual requirements for one mod.

    `fetch(mod_id)` returns authored mod-level requirements. A file-specific
    provider, when supplied, receives the game-scoped file ID. `is_installed`
    receives (mod_id, name, file_id); file IDs are optional for legacy metadata.
    """
    ordered = []
    manual = {}
    visiting = {}
    complete = {}

    def note(requirement, requested_by, kind):
        name = requirement.get("name") or "Неизвестное требование"
        url = _web_url(requirement.get("url"))
        key = kind, url or name.casefold(), requirement.get("file_id")
        item = manual.setdefault(key, {"name": name, "url": url, "kind": kind,
                                       "mod_id": requirement.get("mod_id"), "file_id": requirement.get("file_id"),
                                       "notes": requirement.get("notes") or "", "required_by": []})
        if requested_by not in item["required_by"]:
            item["required_by"].append(requested_by)

    def visit(identifier, name, requested_file):
        visiting[identifier] = name
        selected_file = requested_file or (_positive_id(pick_file(identifier)) if pick_file else None)
        file_requirements = fetch_for_file(selected_file) if selected_file and fetch_for_file else None
        exact = file_requirements or []
        authored = fetch(identifier)
        # Prefer exact requirements over older page-level declarations about the same mods.
        exact_ids = {_positive_id(option.get("mod_id")) for definition in exact
                     for option in definition.get("alternatives", (definition,))}
        exact_ids.discard(None)
        requirements = list(exact) + [req for req in authored if not (
            req.get("kind", "mod") == "mod" and not req.get("external")
            and _positive_id(req.get("mod_id")) in exact_ids
        )]
        requires = []
        # The queue omits satisfied requirements. Keep them for later offline checks,
        # including all compatible alternatives, even if one is already installed.
        checks = []
        if requirements_by_mod is not None:
            requirements_by_mod[identifier] = checks
        for requirement in requirements:
            if is_optional(requirement):
                continue
            kind = requirement.get("kind", "mod")
            if kind == "file_level" and file_requirements is not None:
                continue
            if requirement.get("external") or kind != "mod":
                checks.append({"name": requirement.get("name"), "kind": kind})
                if not is_manual_satisfied or not is_manual_satisfied(requirement):
                    note(requirement, name, "external" if requirement.get("external") else kind)
                continue
            candidates = []
            for option in requirement.get("alternatives", (requirement,)):
                target_id = _positive_id(option.get("mod_id"))
                if target_id:
                    candidates.append((target_id, option.get("name") or "Мод %d" % target_id,
                                       _positive_id(option.get("file_id")), option))
            if not candidates:
                checks.append({"name": requirement.get("name"), "kind": "unavailable"})
                note(requirement, name, "unavailable")
                continue
            checks.append({"name": requirement.get("name") or candidates[0][1],
                           "alternatives": [{"mod_id": mid, "file_id": fid, "version": option.get("version")}
                                            for mid, _, fid, option in candidates]})
            if any(is_installed(mid, title, version) for mid, title, version, _ in candidates):
                continue
            previously_selected = next((candidate for candidate in candidates
                                        if candidate[0] in complete and (not candidate[2] or
                                            candidate[2] == complete[candidate[0]]["file_id"])), None)
            available = next((candidate for candidate in candidates
                              if candidate[0] not in complete and candidate[0] not in visiting), None)
            target_id, title, version, option = previously_selected or available or candidates[0]
            if target_id in visiting:
                note({**option, "name": " → ".join((*visiting.values(), title))}, name, "cycle")
                continue
            if target_id not in complete:
                dependency = visit(target_id, title, version)
                ordered.append(dependency)
            dependency = complete[target_id]
            if version and dependency["file_id"] != version:
                note({**option, "name": title, "file_id": version}, name, "incompatible")
                continue
            if version:
                dependency["exact_file"] = True
                if option.get("version"):
                    dependency["required_version"] = option["version"]
            if target_id not in requires:
                requires.append(target_id)
        visiting.pop(identifier)
        item = {"mod_id": identifier, "name": name, "main": False, "kind": "зависимость",
                "file_id": selected_file, "exact_file": bool(requested_file), "requires": tuple(requires)}
        complete[identifier] = item
        return item

    visit(int(mod_id), mod_name or "Мод %d" % int(mod_id), _positive_id(file_id))
    return ordered, list(manual.values())
