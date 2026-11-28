"""Anti-regression contract for the backup_core extraction (batch 2).

Backup domain logic — zip member validation, the chunked-upload state machine,
bounded body reading, rollback journaling, capacity preflight — must have a
single implementation inside ``codex_image/webui/backup_core``. These AST
assertions fail if a second copy of the machinery reappears in either domain
layer.
"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path


WEBUI = Path("codex_image/webui")
CORE = "backup_core"

# Domain modules that must stay thin layers over backup_core.
DOMAIN_MODULES = (
    "history_backup_validation.py",
    "history_backup_import.py",
    "history_backup_export.py",
    "history_backup_format.py",
    "user_config_backup_validation.py",
    "user_config_backup_import.py",
    "user_config_backup_export.py",
    "user_config_backup_format.py",
    "routes/history_backup.py",
    "routes/user_config_backup.py",
)


def _tree(relative: str) -> ast.Module:
    return ast.parse((WEBUI / relative).read_text(encoding="utf-8"))


def _function_source_names(tree: ast.Module) -> dict[str, set[str]]:
    """Map each function/method name to the attribute names it uses."""
    result: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names: set[str] = set()
            for child in ast.walk(node):
                if isinstance(child, ast.Name):
                    names.add(child.id)
                elif isinstance(child, ast.Attribute):
                    names.add(child.attr)
            result[node.name] = names
    return result


class BackupCoreContractTests(unittest.TestCase):
    def test_central_directory_scan_only_in_core(self) -> None:
        """No domain module may scan zip central directories itself."""
        forbidden_names = {
            # the machinery of the central-directory scan
            "external_attr", "compress_type", "flag_bits", "S_IFMT",
        }
        violations: dict[str, str] = {}
        for relative in DOMAIN_MODULES:
            tree = _tree(relative)
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and node.attr in forbidden_names:
                    violations.setdefault(relative, node.attr)
        self.assertEqual({}, violations)

    def test_chunked_upload_byte_loop_only_in_core(self) -> None:
        """The append/retry byte machinery must not be re-implemented in domains."""
        violations: dict[str, list[str]] = {}
        for relative in DOMAIN_MODULES:
            tree = _tree(relative)
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                text = ast.dump(node)
                # truncate-back rollback + SEEK_END append is the upload machine's signature
                if "SEEK_END" in text and "truncate" in text:
                    violations.setdefault(relative, []).append(node.name)
        self.assertEqual({}, violations)

    def test_bounded_request_body_loop_only_in_core(self) -> None:
        """Route modules must not hand-roll the request.stream() byte loop."""
        for relative in ("routes/history_backup.py", "routes/user_config_backup.py"):
            tree = _tree(relative)
            for node in ast.walk(tree):
                if isinstance(node, ast.AsyncFor):
                    target = ast.dump(node.iter)
                    self.assertNotIn(
                        "stream",
                        target,
                        f"{relative} re-implements the bounded request-body loop",
                    )

    def test_capacity_preflight_only_in_core(self) -> None:
        """The disk reserve arithmetic must not be re-implemented in domains."""
        for relative in DOMAIN_MODULES:
            tree = _tree(relative)
            for node in ast.walk(tree):
                if isinstance(node, ast.Name) and node.id == "disk_usage":
                    continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and node.attr == "free":
                    self.fail(f"{relative} re-implements capacity preflight arithmetic")

    def test_domain_layers_import_core(self) -> None:
        """Both domains must actually be thin layers: they import backup_core."""
        for relative in (
            "history_backup_validation.py",
            "history_backup_import.py",
            "user_config_backup_validation.py",
            "user_config_backup_import.py",
            "routes/history_backup.py",
            "routes/user_config_backup.py",
        ):
            tree = _tree(relative)
            imported = any(
                isinstance(node, ast.ImportFrom)
                and node.module is not None
                and "backup_core" in node.module
                for node in ast.walk(tree)
            )
            self.assertTrue(imported, f"{relative} does not use backup_core")

    def test_backup_core_is_domain_independent(self) -> None:
        """backup_core must not import either backup domain layer."""
        for path in sorted((WEBUI / "backup_core").glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    self.assertNotIn("history_backup", node.module, path.name)
                    self.assertNotIn("user_config_backup", node.module, path.name)

    def test_error_prefixes_stay_in_domain_routes(self) -> None:
        """Wire error codes remain domain-owned: core carries no prefix literals."""
        for path in sorted((WEBUI / "backup_core").glob("*.py")):
            source = path.read_text(encoding="utf-8")
            self.assertNotIn('"backup_import_', source, path.name)
            self.assertNotIn('"user_config_restore_', source, path.name)
            self.assertNotIn('"user_config_backup_', source, path.name)
            self.assertNotIn('"backup_export_', source, path.name)


if __name__ == "__main__":
    unittest.main()
