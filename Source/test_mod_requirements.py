import unittest

from mod_requirements import build_dependency_plan, fetch_file_level_requirements, fetch_nexus_requirements


def target(mod_id, name, **details):
    return {"mod_id": mod_id, "name": name, **details}


class DependencyPlanTests(unittest.TestCase):
    def make_plan(self, graph, installed=(), **options):
        self.requested = []

        def fetch(mod_id):
            self.requested.append(mod_id)
            return graph.get(mod_id, [])

        return build_dependency_plan(10, "Выбранный мод", fetch=fetch,
                                     is_installed=lambda mid, name, file: (mid, file) in installed,
                                     **options)

    def test_transitive_diamond_queues_a_shared_loader_once_before_dependents(self):
        plan, manual = self.make_plan({10: [target(20, "A"), target(30, "B")],
                                       20: [target(40, "Loader")], 30: [target(40, "Loader")]})
        self.assertEqual([item["mod_id"] for item in plan], [40, 20, 30])
        self.assertEqual([item["requires"] for item in plan], [(), (40,), (40,)])
        self.assertEqual(self.requested.count(40), 1)
        self.assertEqual(manual, [])

    def test_optional_manual_and_other_game_requirements_are_not_downloaded(self):
        plan, manual = self.make_plan({10: [target(20, "Optional", notes="Optional: extra textures"),
            target(30, "Vendor runtime", external=True, url="https://example.org/runtime"),
            target(40, "Other game mod", kind="other_game"),
            {"name": "Game expansion", "kind": "dlc"}, target(50, "Installed loader")]},
            installed={(50, None)})
        self.assertEqual(plan, [])
        self.assertEqual(self.requested, [10])
        self.assertEqual([item["kind"] for item in manual], ["external", "other_game", "dlc"])
        self.assertEqual(manual[0]["url"], "https://example.org/runtime")
        self.assertEqual(manual[0]["required_by"], ["Выбранный мод"])

    def test_cyclic_metadata_reports_cycle_with_each_mod_queued_once(self):
        plan, manual = self.make_plan({10: [target(20, "Addon")], 20: [target(10, "Main")]})
        self.assertEqual([item["mod_id"] for item in plan], [20])
        self.assertEqual([item["kind"] for item in manual], ["cycle"])

    def test_exact_file_replaces_legacy_page_and_ignores_wrong_installed_version(self):
        exact = {100: [target(20, "Compatible file", file_id=201)]}
        plan, manual = self.make_plan({10: [target(20, "Legacy requirement")]}, installed={(20, 200)},
                                      file_id=100, fetch_for_file=lambda file: exact.get(file, []))
        self.assertEqual([(item["mod_id"], item["file_id"]) for item in plan], [(20, 201)])
        self.assertTrue(plan[0]["exact_file"])
        self.assertEqual(manual, [])

    def test_matches_any_installed_alternative_without_queuing_the_first_target(self):
        alt = {"alternatives": [target(20, "Default", file_id=201), target(30, "Alt", file_id=301)]}
        plan, manual = self.make_plan({10: [alt]}, installed={(30, 301)})
        self.assertEqual(plan, [])
        self.assertEqual(manual, [])

    def test_incompatible_file_constraints_are_reported(self):
        plan, manual = self.make_plan({10: [target(20, "A"), target(30, "B")],
                                      20: [target(40, "Loader", file_id=400)],
                                      30: [target(40, "Loader", file_id=401)]})
        self.assertEqual([item["file_id"] for item in plan if item["mod_id"] == 40], [400])
        self.assertEqual([item["kind"] for item in manual], ["incompatible"])

    def test_file_level_mod_requires_manual_check_only_if_exact_lookup_unavailable(self):
        graph = {10: [{"kind": "file_level", "name": "Check selected file"}]}
        for exact, expected in ((None, ["file_level"]), ([], [])):
            with self.subTest(exact=exact):
                plan, manual = self.make_plan(graph, file_id=100, fetch_for_file=lambda _: exact)
                self.assertEqual(plan, [])
                self.assertEqual([item["kind"] for item in manual], expected)


class NexusRequirementsTests(unittest.TestCase):
    def test_fetches_author_metadata_excluding_reflexive_entry(self):
        queries = []

        def graphql(query):
            queries.append(query)
            return {"mod": {"modRequirements": {"nexusRequirements": {"totalCount": 4, "nodes": [
                {"modId": "10", "gameId": "3333", "modName": "Same mod", "externalRequirement": False},
                {"modId": "20", "gameId": "3333", "modName": "Loader", "externalRequirement": False,
                 "notes": "Version requirements are on the description"},
                {"modId": "0", "gameId": "3333", "modName": "Vendor", "externalRequirement": True,
                 "url": "https://example.org/"},
                {"modId": "30", "gameId": "1111", "modName": "Another game", "externalRequirement": False},
            ]}, "dlcRequirements": [{"gameExpansion": {"name": "Phantom Liberty"}, "notes": ""}]}}}

        result = fetch_nexus_requirements(graphql, 10, 3333)
        self.assertEqual([req["kind"] for req in result], ["dlc", "mod", "external", "other_game"])
        self.assertEqual(result[2]["url"], "https://example.org/")
        self.assertIn("externalRequirement url notes", queries[0])

    def test_incomplete_response_cannot_be_reported_as_no_requirements(self):
        with self.assertRaisesRegex(ValueError, "список требований"):
            fetch_nexus_requirements(lambda _: {}, 10, 3333)

    def test_migrated_mod_does_not_use_disabled_legacy_requirements(self):
        def graphql(query):
            self.assertIn("skipDisabledRequirements: true", query)
            return {"mod": {"legacyModRequirementsEnabled": False, "modRequirements": {
                "nexusRequirements": {"totalCount": 0, "nodes": []}, "dlcRequirements": [],
            }}}

        result = fetch_nexus_requirements(graphql, 10, 3333)
        self.assertEqual([item["kind"] for item in result], ["file_level"])

    def test_v3_uses_file_uid_and_prioritizes_only_available_compatible_versions(self):
        calls = []

        def get_json(path):
            calls.append(path)
            if path.endswith("/ranges/materialized"):
                return {"dependencies": [
                    {"id": "d1", "candidate_mod_files": [{
                        "name": "Loader files", "mod": {"game_scoped_id": "20", "name": "Loader",
                                                        "game": {"id": "3333"}},
                        "candidate_versions": [
                            {"game_scoped_id": "201", "position": "2", "version": "2.0"},
                            {"game_scoped_id": "202", "position": "10", "version": "3.0"},
                            {"game_scoped_id": "203", "position": "11", "category": "archived"},
                            {"game_scoped_id": "204", "position": "12", "supports_mod_managers": False},
                        ],
                    }]}, {"id": "d2", "candidate_mod_files": []}]}
            return {"dlc_dependency_definitions": [{"id": "d3", "dlc_targets": [
                {"name": "Phantom Liberty"}, {"name": "Other DLC"}]}]}

        exact = fetch_file_level_requirements(get_json, 174950, 3333)
        self.assertEqual(calls, ["mod-file-versions/14315126172518/dependencies/ranges/materialized",
                                 "mod-file-versions/14315126172518/dependencies/dlc"])
        self.assertEqual([item["file_id"] for item in exact[0]["alternatives"]], [202, 201])
        self.assertEqual(exact[2]["dlc_names"], ("Phantom Liberty", "Other DLC"))
        plan, manual = build_dependency_plan(10, "Main", fetch=lambda _: [],
                                             file_id=174950,
                                             fetch_for_file=lambda fid: exact if fid == 174950 else [],
                                             is_installed=lambda *_: False,
                                             is_manual_satisfied=lambda req: "Other DLC" in req.get("dlc_names", ()))
        self.assertEqual([(item["mod_id"], item["file_id"], item["required_version"])
                          for item in plan], [(20, 202, "3.0")])
        self.assertEqual([item["kind"] for item in manual], ["unavailable"])


if __name__ == "__main__":
    unittest.main()
