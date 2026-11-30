from __future__ import annotations

import ast
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from codex_image.webui.app import create_app
from codex_image.webui.queue_storage import SQLiteQueueStorage
from codex_image.webui.storage import TaskStorage


class WebUIRefactorContractTests(unittest.TestCase):
    def test_network_ui_never_renders_proxy_credentials(self) -> None:
        html = Path("codex_image/webui/static/index.html").read_text(encoding="utf-8")
        source_path = Path(
            "codex_image/webui/frontend/src/network-egress-settings.ts"
        )

        self.assertTrue(source_path.is_file())
        source = source_path.read_text(encoding="utf-8")
        self.assertIn('type="url"', html)
        self.assertNotIn("innerHTML", source)
        self.assertNotIn("proxy_map", source)
        self.assertNotIn("resolved.proxy_url", source)
        self.assertIn("textContent", source)

    def test_webui_storage_modules_form_an_import_dag(self) -> None:
        root = Path("codex_image/webui")
        edges: dict[str, set[str]] = {}
        for path in sorted(root.rglob("*.py")):
            rel = path.relative_to("codex_image").with_suffix("")
            module = "codex_image." + ".".join(rel.parts)
            tree = ast.parse(path.read_text(encoding="utf-8"))
            parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
            deps: set[str] = set()
            for node in ast.walk(tree):
                if not isinstance(node, ast.ImportFrom) or not node.level:
                    continue
                in_type_checking = False
                current: ast.AST = node
                while current in parents:
                    current = parents[current]
                    if isinstance(current, ast.If):
                        test = current.test
                        if (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
                            isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
                        ):
                            in_type_checking = True
                            break
                if in_type_checking:
                    continue
                package_parts = list(rel.parts[:-1])
                if node.level > 1:
                    package_parts = package_parts[: -(node.level - 1)]
                target_parts = package_parts + (node.module.split(".") if node.module else [])
                target = "codex_image." + ".".join(target_parts)
                if target != module and target.startswith("codex_image.webui"):
                    deps.add(target)
            edges[module] = deps

        visiting: list[str] = []
        finished: set[str] = set()
        cycles: list[list[str]] = []

        def visit(module: str) -> None:
            if module in visiting:
                cycles.append(visiting[visiting.index(module):] + [module])
                return
            if module in finished or module not in edges:
                return
            visiting.append(module)
            for dep in sorted(edges[module]):
                visit(dep)
            visiting.pop()
            finished.add(module)

        for module in sorted(edges):
            visit(module)

        self.assertEqual([], [" -> ".join(cycle) for cycle in cycles])

    def test_generation_and_provider_layers_have_dedicated_public_entries(self) -> None:
        from codex_image.generation.catalog import get_model_manifest
        from codex_image.generation.service import GenerationService
        from codex_image.providers.registry import default_registry

        self.assertEqual("gpt-image-2", get_model_manifest("gpt-image-2").id)
        self.assertTrue(callable(GenerationService))
        self.assertTrue(callable(default_registry))
        self.assertTrue(Path("scripts/run-webui-provider-fixture.py").is_file())


    def test_auth_routing_backend_contract(self) -> None:
        from codex_image.webui import auth_routing

        self.assertEqual(
            auth_routing.BACKEND_OPENAI_RESPONSES,
            auth_routing.backend_for_submit("api", "responses"),
        )
        self.assertEqual(
            auth_routing.BACKEND_OPENAI_IMAGES,
            auth_routing.backend_for_submit("api", "images"),
        )
        self.assertEqual(
            auth_routing.BACKEND_CODEX_IMAGES,
            auth_routing.backend_for_submit("codex", None),
        )
        self.assertEqual(
            auth_routing.BACKEND_CODEX_RESPONSES,
            auth_routing.backend_for_submit("codex", None, "responses"),
        )

    def test_task_output_and_enrichment_modules_are_importable(self) -> None:
        from codex_image.webui import task_enrichment, task_outputs

        for name in (
            "accept_partial_task_successes",
            "downloadable_output_paths",
            "finalize_generated_task",
            "write_queued_metadata",
        ):
            self.assertTrue(callable(getattr(task_outputs, name)))
        for name in (
            "gallery_item_response",
            "reference_asset_response",
            "with_file_urls",
                "params",
        ):
            self.assertTrue(callable(getattr(task_enrichment, name)))

    def test_storage_utils_module_contract_and_legacy_imports(self) -> None:
        from codex_image.webui import storage_utils
        from codex_image.webui.storage import utc_now
        from codex_image.webui.storage_utils import guess_mime_type as _guess_mime_type

        for name in (
            "utc_now",
            "safe_filename",
            "safe_extension",
            "task_date_directory",
            "safe_output_relative_path",
            "guess_mime_type",
        ):
            self.assertTrue(callable(getattr(storage_utils, name)))
        self.assertTrue(callable(utc_now))
        self.assertTrue(callable(_guess_mime_type))

    def test_shared_constants_defined_exactly_once(self) -> None:
        import ast

        watched = {
            "DEFAULT_API_MODE",
            "DEFAULT_API_IMAGES_CONCURRENCY",
            "MIN_API_IMAGES_CONCURRENCY",
            "MAX_API_IMAGES_CONCURRENCY",
            "PROMPT_FIDELITY_MODES",
            "DEFAULT_PROMPT_FIDELITY",
        }
        watched_functions = {
            "normalize_api_mode",
            "normalize_api_images_concurrency",
            "utc_now",
        }
        webui_root = Path("codex_image/webui")
        assignments: dict[str, list[str]] = {name: [] for name in watched | watched_functions}
        for source_path in sorted(webui_root.rglob("*.py")):
            tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))
            for node in tree.body:
                if isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Name) and target.id in assignments:
                            assignments[target.id].append(str(source_path))
                elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id in assignments:
                    assignments[node.target.id].append(str(source_path))
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in watched_functions:
                    assignments[node.name].append(str(source_path))
        for name in sorted(assignments):
            locations = assignments[name]
            self.assertEqual(
                1,
                len(locations),
                f"{name} must be defined exactly once across codex_image/webui; found in {locations}",
            )
        # Authoritative locations: leaf module for transport constants, storage_utils for utc_now.
        self.assertEqual(["codex_image/webui/api_transport_constants.py"], assignments["DEFAULT_API_MODE"])
        self.assertEqual(["codex_image/webui/api_transport_constants.py"], assignments["normalize_api_mode"])
        self.assertEqual(["codex_image/webui/api_transport_constants.py"], assignments["normalize_api_images_concurrency"])
        self.assertEqual(["codex_image/webui/api_transport_constants.py"], assignments["PROMPT_FIDELITY_MODES"])
        self.assertEqual(["codex_image/webui/api_transport_constants.py"], assignments["DEFAULT_PROMPT_FIDELITY"])
        self.assertEqual(["codex_image/webui/storage_utils.py"], assignments["utc_now"])

    def test_utc_now_imported_from_storage_utils_not_storage(self) -> None:
        import ast

        offenders: list[str] = []
        for source_path in sorted(Path("codex_image/webui").rglob("*.py")):
            if source_path.name == "storage.py":
                continue
            tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module and node.module.endswith("storage") and not node.module.endswith("storage_utils"):
                    if any(alias.name == "utc_now" for alias in node.names):
                        offenders.append(f"{source_path}:{node.lineno}")
        self.assertEqual([], offenders, "utc_now must be imported from storage_utils, not re-exported storage")

    def test_color_settings_module_contract(self) -> None:
        from codex_image.webui import color_settings

        self.assertTrue(callable(color_settings.ColorPaletteSettings))
        self.assertTrue(color_settings.DEFAULT_COLOR_FAVORITES)
        self.assertGreater(color_settings.MAX_COLOR_IMPORT_BYTES, 0)
        for name in ("color_palette_css", "_normalize_hex_color", "parse_color_palette_import"):
            self.assertTrue(callable(getattr(color_settings, name)))
        self.assertEqual("#AABBCC", color_settings._normalize_hex_color("abc"))
        self.assertEqual("brand green", color_settings._color_name_from_slug("brand-green"))
        self.assertGreater(len(color_settings.ColorPaletteSettings.default_settings()["favorites"]), 0)

    def test_prompt_snippets_module_contract(self) -> None:
        from codex_image.webui import prompt_snippets

        self.assertTrue(callable(prompt_snippets.PromptSnippetSettings))
        self.assertGreater(prompt_snippets.MAX_PROMPT_SNIPPETS, 0)
        for name in ("_clean_prompt_snippet_tag", "_normalize_prompt_snippet_payload", "normalize_prompt_snippets_payload"):
            self.assertTrue(callable(getattr(prompt_snippets, name)))
        self.assertEqual("style", prompt_snippets._clean_prompt_snippet_tag("~style"))
        self.assertEqual({"version": 1, "snippets": []}, prompt_snippets.PromptSnippetSettings.default_settings())

    def test_prompt_templates_module_contract(self) -> None:
        from codex_image.webui import prompt_templates

        self.assertTrue(callable(prompt_templates.PromptTemplateSettings))
        self.assertGreater(prompt_templates.MAX_PROMPT_TEMPLATES, 0)
        for name in ("_extract_prompt_template_variables", "_normalize_prompt_template_payload", "_normalize_prompt_templates_payload"):
            self.assertTrue(callable(getattr(prompt_templates, name)))
        self.assertEqual(["产品名"], prompt_templates._extract_prompt_template_variables("生成 {{产品名}} 主图"))
        defaults = prompt_templates.PromptTemplateSettings.default_settings()
        self.assertEqual(defaults["version"], 1)
        self.assertEqual(defaults["templates"], [])
        self.assertIn({"id": "常用", "name": "常用", "order": 10}, defaults["categories"])

    def test_reference_assets_module_contract_and_legacy_imports(self) -> None:
        from codex_image.webui import reference_assets
        from codex_image.webui.storage import (
            REFERENCE_ASSET_SUFFIXES as LegacyReferenceAssetSuffixes,
            ReferenceAssetStorage as LegacyReferenceAssetStorage,
        )
        from codex_image.webui.reference_assets import reference_asset_suffix as legacy_reference_asset_suffix

        self.assertTrue(callable(reference_assets.ReferenceAssetStorage))
        self.assertTrue(callable(reference_assets.reference_asset_suffix))
        self.assertIs(reference_assets.ReferenceAssetStorage, LegacyReferenceAssetStorage)
        self.assertIs(reference_assets.REFERENCE_ASSET_SUFFIXES, LegacyReferenceAssetSuffixes)
        self.assertIs(reference_assets.reference_asset_suffix, legacy_reference_asset_suffix)
        self.assertTrue(reference_assets.REFERENCE_ASSET_SUFFIXES)
        self.assertGreater(reference_assets.MAX_REFERENCE_ASSETS, 0)
        self.assertEqual(".jpg", reference_assets.reference_asset_suffix("photo.jpeg"))
        self.assertEqual(".png", reference_assets.reference_asset_suffix("photo.jpe"))
        self.assertEqual(".jpg", reference_assets.reference_asset_suffix("photo.bin", "image/jpeg"))

    def test_gallery_storage_module_contract_and_legacy_imports(self) -> None:
        from codex_image.webui import gallery_storage
        from codex_image.webui.storage import (
            DEFAULT_GALLERY_CATEGORIES as LegacyDefaultGalleryCategories,
            GALLERY_CATEGORIES as LegacyGalleryCategories,
            GalleryStorage as LegacyGalleryStorage,
        )
        from codex_image.webui.gallery_storage import clean_gallery_category as legacy_clean_gallery_category, clean_gallery_category_id as legacy_clean_gallery_category_id, clean_gallery_category_name as legacy_clean_gallery_category_name, clean_gallery_name as legacy_clean_gallery_name, clean_gallery_prompt_note as legacy_clean_gallery_prompt_note, clean_gallery_prompt_role as legacy_clean_gallery_prompt_role, gallery_name_key as legacy_gallery_name_key, normalize_gallery_category as legacy_normalize_gallery_category

        self.assertIs(gallery_storage.GalleryStorage, LegacyGalleryStorage)
        self.assertIs(gallery_storage.DEFAULT_GALLERY_CATEGORIES, LegacyDefaultGalleryCategories)
        self.assertIs(gallery_storage.GALLERY_CATEGORIES, LegacyGalleryCategories)
        for name in (
            "clean_gallery_name",
            "gallery_name_key",
            "clean_gallery_category",
            "clean_gallery_category_id",
            "clean_gallery_category_name",
            "clean_gallery_prompt_role",
            "clean_gallery_prompt_note",
            "normalize_gallery_category",
        ):
            self.assertTrue(callable(getattr(gallery_storage, name)))
        self.assertIs(gallery_storage.clean_gallery_name, legacy_clean_gallery_name)
        self.assertIs(gallery_storage.gallery_name_key, legacy_gallery_name_key)
        self.assertIs(gallery_storage.clean_gallery_category, legacy_clean_gallery_category)
        self.assertIs(gallery_storage.clean_gallery_category_id, legacy_clean_gallery_category_id)
        self.assertIs(gallery_storage.clean_gallery_category_name, legacy_clean_gallery_category_name)
        self.assertIs(gallery_storage.clean_gallery_prompt_role, legacy_clean_gallery_prompt_role)
        self.assertIs(gallery_storage.clean_gallery_prompt_note, legacy_clean_gallery_prompt_note)
        self.assertIs(gallery_storage.normalize_gallery_category, legacy_normalize_gallery_category)
        self.assertTrue(gallery_storage.DEFAULT_GALLERY_CATEGORIES)
        self.assertIn("portrait", gallery_storage.GALLERY_CATEGORIES)

    def test_queue_storage_module_defines_protocol_and_sqlite_implementation(self) -> None:
        from codex_image.webui import queue_storage

        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            store = queue_storage.SQLiteQueueStorage(Path(tmp) / "webui.db")
            self.assertIsInstance(store, queue_storage.QueueStorageProtocol)

        migrator = queue_storage.LegacyJSONQueueMigrator(Path("missing.json"))
        self.assertFalse(isinstance(migrator, queue_storage.QueueStorageProtocol))
        with self.assertRaises(TypeError):
            migrator.enqueue("task-a")

    def test_recovery_module_is_importable_without_queue_runtime(self) -> None:
        from codex_image.webui import recovery

        for name in (
            "migrate_legacy_task_directories",
            "migrate_legacy_inputs",
            "migrate_legacy_mask",
            "migrate_legacy_outputs",
            "migrate_legacy_gallery_directory",
            "prune_missing_queue_tasks",
            "prune_duplicate_request_payloads",
            "materialize_orphaned_running_failure",
            "recover_queue_state",
            "is_legacy_auto_retry_queue_task",
            "recover_completed_outputs_from_disk",
            "recoverable_total_count",
            "disk_output_paths",
            "output_index_from_path",
        ):
            self.assertTrue(callable(getattr(recovery, name)))

    def test_queue_runtime_module_contract(self) -> None:
        from codex_image.webui import queue_runtime

        for name in (
            "QueueRuntimeResult",
            "install_queue_runtime",
            "queue_channel_worker_loop",
            "queue_worker_loop",
            "ensure_queue_worker_running",
            "queue_channel_available",
            "client_for_queue_channel",
            "execute_task",
        ):
            self.assertTrue(callable(getattr(queue_runtime, name)))
        self.assertFalse(hasattr(queue_runtime, "_record_local_quota_usage"))
        self.assertFalse(hasattr(queue_runtime, "_has_local_quota_retry_alternative"))

        probe = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import sys; "
                    "import codex_image.webui.queue_runtime; "
                    "print('codex_image.webui.app' in sys.modules)"
                ),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual("", probe.stderr)
        self.assertEqual("False", probe.stdout.strip())

    def test_client_modules_keep_legacy_import_contract(self) -> None:
        from codex_image import client
        from codex_image.client_types import ImageResult, image_model_supports_input_fidelity
        from codex_image.codex_images_client import CodexImagesImageClient
        from codex_image.codex_responses_client import CodexImageClient
        from codex_image.openai_images_client import OpenAIImagesImageClient
        from codex_image.openai_responses_client import OpenAIResponsesImageClient

        self.assertIs(client.ImageResult, ImageResult)
        self.assertIs(client.CodexImageClient, CodexImageClient)
        self.assertIs(client.CodexImagesImageClient, CodexImagesImageClient)
        self.assertIs(client.OpenAIImagesImageClient, OpenAIImagesImageClient)
        self.assertIs(client.OpenAIResponsesImageClient, OpenAIResponsesImageClient)
        self.assertIs(client.image_model_supports_input_fidelity, image_model_supports_input_fidelity)
        self.assertEqual("gpt-6-luna", client.DEFAULT_MAIN_MODEL)
        self.assertEqual("gpt-image-2", client.DEFAULT_IMAGE_MODEL)

        probe = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import sys; import codex_image.client; "
                    "print(any(name.startswith('codex_image.webui') for name in sys.modules))"
                ),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual("", probe.stderr)
        self.assertEqual("False", probe.stdout.strip())

    def test_legacy_execution_modules_are_deleted(self) -> None:
        # B3.2 contract: one execution semantics. The legacy execution modules
        # must not exist, and nothing may import them.
        import importlib

        for module in (
            "codex_image.webui.executor",
            "codex_image.webui.executor_transport",
            "codex_image.webui.executor_inputs",
            "codex_image.webui.executor_progress",
        ):
            with self.assertRaises(ModuleNotFoundError, msg=f"{module} must stay deleted"):
                importlib.import_module(module)

        import ast

        legacy_names = {
            "executor",
            "executor_transport",
            "executor_inputs",
            "executor_progress",
        }
        offenders = []
        for path in sorted(Path("codex_image").rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    leaf = node.module.rsplit(".", 1)[-1]
                    if leaf in legacy_names and "webui" in node.module:
                        offenders.append(f"{path}: from {node.module}")
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        leaf = alias.name.rsplit(".", 1)[-1]
                        if leaf in legacy_names and "webui" in alias.name:
                            offenders.append(f"{path}: import {alias.name}")
        self.assertEqual([], offenders)

    def test_queue_runtime_has_no_execution_path_selection(self) -> None:
        # B3.2 contract: queue execution is single-path — every task executes
        # through ExecutionPlanImageClient; the contract builder must not
        # branch between a plan client and a raw direct client.
        import inspect

        from codex_image.webui import queue_runtime

        source = inspect.getsource(queue_runtime._queue_execution_contract)
        self.assertIn("ExecutionPlanImageClient", source)
        # The only client construction inside the contract feeds the plan
        # client wrapper; a bare `return QueueExecutionContract(client=client`
        # would be the legacy direct-client path reappearing.
        self.assertNotIn("client=client,", source)

    def test_import_layering_holds(self) -> None:
        """B5.1 layering contract, as a pinned-maximum baseline.

        Rules:
          - codex_image.generation.* must not import codex_image.webui.*
          - codex_image.providers.* must not import codex_image.webui.*
          - codex_image.webui.* must not import the transport layer directly
            (codex_image.client or codex_image.http*); execution access goes
            through codex_image.generation.

        The webui rule currently has pre-existing exceptions pinned in
        tests/layering_baseline.json (post-B3.2 execution-core modules still
        build/adapt provider clients at the transport boundary). The baseline
        is a maximum: entries may disappear as modules are migrated, but no
        new file or transport module may appear. The generation/providers
        rules have zero exceptions — they hold today and must keep holding.
        """
        import json

        def module_imports(path: Path) -> set[str]:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            rel = path.relative_to("codex_image").with_suffix("")
            targets: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    if node.level:
                        package_parts = list(rel.parts[:-1])
                        if node.level > 1:
                            package_parts = package_parts[: -(node.level - 1)]
                        target = "codex_image." + ".".join(
                            package_parts + (node.module.split(".") if node.module else [])
                        )
                    else:
                        target = node.module or ""
                    targets.add(target)
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        targets.add(alias.name)
            return targets

        def is_transport(module: str) -> bool:
            return (
                module == "codex_image.client"
                or module.startswith("codex_image.client.")
                or module == "codex_image.http"
                or module.startswith("codex_image.http")
            )

        violations: list[str] = []
        for layer in ("generation", "providers"):
            for path in sorted(Path(f"codex_image/{layer}").rglob("*.py")):
                for module in sorted(module_imports(path)):
                    if module == "codex_image.webui" or module.startswith("codex_image.webui."):
                        violations.append(f"{path}: {layer} must not import {module}")

        baseline = json.loads(Path("tests/layering_baseline.json").read_text(encoding="utf-8"))
        pinned = {
            f"webui/{name}": set(modules)
            for name, modules in baseline["webui_imports_transport"].items()
        }
        for path in sorted(Path("codex_image/webui").rglob("*.py")):
            rel = path.relative_to("codex_image").as_posix()
            hits = sorted(m for m in module_imports(path) if is_transport(m))
            allowed = pinned.get(rel, set())
            for module in hits:
                if module not in allowed:
                    violations.append(
                        f"{path}: webui imports transport module {module} directly "
                        "(not pinned in tests/layering_baseline.json)"
                    )
        self.assertEqual([], violations)

    def test_no_module_adds_new_reexports(self) -> None:
        """Guard: no codex_image module may re-export names it does not define.

        A re-export is an imported name never referenced in the module body —
        it exists only to be re-imported elsewhere, hiding the real owner.
        `client.py` and `providers/__init__.py` are intentional public
        facades and are allowlisted. Other pre-existing re-export lattices
        (app.py, executor.py, storage.py, task_metadata.py, …) are pinned at
        their current membership: they may shrink but never grow.
        """
        import ast
        import json
        import re

        allowlist = {"codex_image/client.py", "codex_image/providers/__init__.py"}
        baseline_path = Path("tests/reexport_baseline.json")
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))

        violations = {}
        for path in sorted(Path("codex_image").rglob("*.py")):
            rel = path.as_posix()
            if rel in allowlist:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            import_lines = set()
            for node in ast.walk(tree):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    for line in range(node.lineno, (node.end_lineno or node.lineno) + 1):
                        import_lines.add(line)
            imported = {}
            for node in tree.body:
                if isinstance(node, ast.ImportFrom):
                    for alias in node.names:
                        imported[alias.asname or alias.name] = node.module
            body = "\n".join(
                line
                for number, line in enumerate(path.read_text(encoding="utf-8").split("\n"), 1)
                if number not in import_lines
            )
            reexported = sorted(
                name
                for name in imported
                if name not in ("annotations", "*")
                and not re.search(r"\b" + re.escape(name) + r"\b", body)
            )
            extra = sorted(set(reexported) - set(baseline.get(rel, [])))
            if extra:
                violations[rel] = extra
        self.assertEqual({}, violations)

    def test_create_app_keeps_public_route_surface(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(output_root=Path(tmp), auth_checker=lambda: True, auto_start_queue=False)

            route_surface = {
                (getattr(route, "path", ""), method)
                for route in app.routes
                if hasattr(route, "methods")
                if getattr(route, "path", "") == "/" or getattr(route, "path", "").startswith("/api/")
                for method in set(getattr(route, "methods", None) or []) - {"HEAD", "OPTIONS"}
            }
            expected_surface = {
                ("/", "GET"),
                ("/api/health", "GET"),
                ("/api/app-version", "GET"),
                ("/api/app-version/open-updater", "POST"),
                ("/api/app-version/dismiss-onboarding", "POST"),
                ("/api/settings", "GET"),
                ("/api/settings", "PATCH"),
                ("/api/lan-access", "GET"),
                ("/api/lan-access", "PATCH"),
                ("/api/color-palette", "GET"),
                ("/api/color-palette", "PATCH"),
                ("/api/color-palette/export.css", "GET"),
                ("/api/color-palette/import", "POST"),
                ("/api/prompt-snippets", "GET"),
                ("/api/prompt-snippets", "POST"),
                ("/api/prompt-snippets/{snippet_id}", "PATCH"),
                ("/api/prompt-snippets/{snippet_id}", "DELETE"),
                ("/api/prompt-templates", "GET"),
                ("/api/prompt-templates", "POST"),
                ("/api/prompt-templates/export.json", "GET"),
                ("/api/prompt-templates/import", "POST"),
                ("/api/prompt-templates/{template_id}", "PATCH"),
                ("/api/prompt-templates/{template_id}", "DELETE"),
                ("/api/prompt-templates/{template_id}/use", "POST"),
                ("/api/prompt-template-categories", "POST"),
                ("/api/prompt-template-categories/{category_id}", "PATCH"),
                ("/api/prompt-template-categories/{category_id}", "DELETE"),
                ("/api/auth", "GET"),
                ("/api/auth", "PATCH"),
                ("/api/api-settings", "GET"),
                ("/api/api-settings", "POST"),
                ("/api/api-settings", "PATCH"),
                ("/api/api-settings/models", "POST"),
                ("/api/tasks", "GET"),
                ("/api/tasks/recent", "GET"),
                ("/api/tasks/sidebar", "GET"),
                ("/api/tasks/sidebar/groups/{group_key}", "GET"),
                ("/api/tasks/sidebar/groups/{group_key}/selection", "GET"),
                ("/api/tasks/delete-batch", "POST"),
                ("/api/task-history/summary", "GET"),
                ("/api/task-history/tasks", "GET"),
                ("/api/task-history/tasks/refresh", "POST"),
                ("/api/task-history/tags", "GET"),
                ("/api/task-history/tags", "POST"),
                ("/api/task-history/tags/{tag_id}", "PATCH"),
                ("/api/task-history/tags/{tag_id}", "DELETE"),
                ("/api/task-history/organize", "POST"),
                ("/api/task-history/exports", "POST"),
                ("/api/task-history/exports/{export_id}", "GET"),
                ("/api/task-history/backup-exports", "POST"),
                ("/api/task-history/backup-exports/estimate", "POST"),
                ("/api/task-history/backup-exports/{job_id}", "GET"),
                ("/api/task-history/backup-exports/{job_id}", "DELETE"),
                ("/api/task-history/backup-exports/{job_id}/download", "GET"),
                ("/api/task-history/backup-imports", "POST"),
                ("/api/task-history/backup-imports/{session_id}/chunks", "PUT"),
                ("/api/task-history/backup-imports/{session_id}", "GET"),
                ("/api/task-history/backup-imports/{session_id}", "DELETE"),
                ("/api/task-history/backup-imports/{session_id}/validate", "POST"),
                ("/api/task-history/backup-imports/{session_id}/restore", "POST"),
                ("/api/user-config-backups/summary", "GET"),
                ("/api/user-config-backups", "POST"),
                ("/api/user-config-backups/{job_id}", "GET"),
                ("/api/user-config-backups/{job_id}", "DELETE"),
                ("/api/user-config-backups/{job_id}/download", "GET"),
                ("/api/user-config-restores", "POST"),
                ("/api/user-config-restores/{session_id}/chunks", "PUT"),
                ("/api/user-config-restores/{session_id}", "GET"),
                ("/api/user-config-restores/{session_id}", "DELETE"),
                ("/api/user-config-restores/{session_id}/validate", "POST"),
                ("/api/user-config-restores/{session_id}/restore", "POST"),
                ("/api/tasks/{task_id}", "GET"),
                ("/api/tasks/{task_id}", "DELETE"),
                ("/api/tasks/{task_id}/viewed", "PATCH"),
                ("/api/tasks/{task_id}/outputs.zip", "GET"),
                ("/api/tasks/{task_id}/reveal-output", "POST"),
                ("/api/tasks/{task_id}/markup", "GET"),
                ("/api/tasks/{task_id}/inputs/{input_index}/image", "GET"),
                ("/api/tasks/{task_id}/inputs/{input_index}/thumbnail", "GET"),
                ("/api/tasks/{task_id}/reference-files/{file_index}/download", "GET"),
                ("/api/tasks/{task_id}/outputs/{output_index}/image", "GET"),
                ("/api/tasks/{task_id}/outputs/{output_index}/thumbnail", "GET"),
                ("/api/tasks/{task_id}/outputs/{output_index}/sidebar-thumbnail", "GET"),
                ("/api/tasks/{task_id}/outputs/{output_index}/selected", "PATCH"),
                ("/api/tasks/{task_id}/outputs/delete-unselected", "POST"),
                ("/api/tasks/{task_id}/archive", "PATCH"),
                ("/api/tasks/{task_id}/retry-failed", "POST"),
                ("/api/tasks/{task_id}/accept-successes", "POST"),
                ("/api/queue", "GET"),
                ("/api/queue/reorder", "PATCH"),
                ("/api/queue/cancel-batch", "POST"),
                ("/api/queue/{task_id}/promote", "POST"),
                ("/api/queue/{task_id}", "DELETE"),
                ("/api/events", "GET"),
                ("/api/gallery", "GET"),
                ("/api/gallery", "POST"),
                ("/api/gallery/categories", "GET"),
                ("/api/gallery/categories", "POST"),
                ("/api/gallery/categories/reorder", "PATCH"),
                ("/api/gallery/categories/{category_id}", "PATCH"),
                ("/api/gallery/categories/{category_id}", "DELETE"),
                ("/api/gallery/reorder", "PATCH"),
                ("/api/gallery/{item_id}", "PATCH"),
                ("/api/gallery/{item_id}", "DELETE"),
                ("/api/gallery/{item_id}/image", "GET"),
                ("/api/gallery/{item_id}/image", "PUT"),
                ("/api/prompt-template-assets/{asset_id}/image", "GET"),
                ("/api/reference-assets/recent", "GET"),
                ("/api/reference-assets/{asset_id}/thumbnail", "GET"),
                ("/api/reference-assets/{asset_id}/hide", "POST"),
                ("/api/reference-assets/{asset_id}", "DELETE"),
                ("/api/reference-assets/{asset_id}/image", "GET"),
                ("/api/reference-files/recent", "GET"),
                ("/api/generation-catalog", "GET"),
                ("/api/tasks/sidebar/groups/{group_key}/position/{task_id}", "GET"),
                ("/api/network-egress", "GET"),
                ("/api/network-egress", "PATCH"),
                ("/api/network-egress/test", "POST"),
                ("/api/tasks/{task_id}/provider-responses", "GET"),
                ("/api/generate", "POST"),
                ("/api/edit", "POST"),
                ("/api/batch-generate", "POST"),
                ("/api/batch", "GET"),
                ("/api/batch/{batch_id}", "GET"),
                ("/api/batch/{batch_id}/retry-failed", "POST"),
                ("/api/batch/{batch_id}/retry-batch", "POST"),
            }
            self.assertEqual(expected_surface, route_surface)

    def test_create_app_keeps_core_state_contract(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(output_root=Path(tmp), auth_checker=lambda: True, auto_start_queue=False)

            self.assertIsInstance(app.state.storage, TaskStorage)
            self.assertIsInstance(app.state.queue_storage, SQLiteQueueStorage)
            self.assertTrue(hasattr(app.state, "queue_manager"))
            self.assertTrue(hasattr(app.state, "api_settings"))
            self.assertTrue(hasattr(app.state, "auth_settings"))
            self.assertFalse(hasattr(app.state, "account_quota_cache"))
            self.assertTrue(hasattr(app.state, "active_task_ids"))
            self.assertTrue(hasattr(app.state, "running_worker_tasks"))
            self.assertIs(app.state.ctx.storage, app.state.storage)
            self.assertIs(app.state.ctx.queue_storage, app.state.queue_storage)
            self.assertIs(app.state.ctx.queue_manager, app.state.queue_manager)
            self.assertIs(app.state.ctx.history_backup_planner, app.state.history_backup_planner)
            self.assertIs(app.state.ctx.history_backup_export_service, app.state.history_backup_export_service)
            self.assertIs(app.state.ctx.history_backup_import_service, app.state.history_backup_import_service)

    def test_health_route_still_reports_auth_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(output_root=Path(tmp), auth_checker=lambda: True, auto_start_queue=False)
            response = TestClient(app).get("/api/health")

            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()["auth_available"])
