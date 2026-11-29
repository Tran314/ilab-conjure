"""SLF001-equivalent contract: no cross-module private access in production code.

B5.2 governance rule:
- Production modules (``codex_image/``) may not import or attribute-access a
  single-underscore name owned by another module. De-facto public contracts must
  be named public; underscored names are module-internal implementation details.
- The check resolves imports through re-export lattices to the true owner, so a
  private name can never hide behind a facade module.

Exempt by design (per backlog spec):
  * dunder names — language protocol, not module privacy;
  * tests importing production privates — tests legitimately pin internals;
  * test-to-test underscore imports — test utilities;
  * module-internal use (importing module == owning module) — the whole point of
    private names;
  * plain module imports (``import x``) bind only the module name; attribute
    access ``x._y`` in production code IS flagged.
"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path


def _module_of(path: Path) -> str:
    return "codex_image." + ".".join(path.with_suffix("").parts[1:])


def _flat_modules() -> dict[str, str]:
    flat: dict[str, str] = {}
    for path in sorted(Path("codex_image").rglob("*.py")):
        if path.name != "__init__.py":
            flat[path.stem] = _module_of(path)
    return flat


class PrivateAccessContractTests(unittest.TestCase):
    def test_no_cross_module_private_access_in_production(self) -> None:
        flat = _flat_modules()

        def resolve(module: str) -> str:
            parts = module.split(".")
            if parts[0] == "codex_image":
                return module
            return flat.get(parts[-1], module)

        def resolve_from(selfmod: str | None, node: ast.ImportFrom) -> str:
            module = node.module or ""
            if node.level and selfmod:
                pkg = selfmod.split(".")[:-1]
                if node.level > 1:
                    pkg = pkg[: -(node.level - 1)]
                return ".".join(pkg + ([module] if module else []))
            return resolve(module)

        violations: list[str] = []
        for path in sorted(Path("codex_image").rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            selfmod = _module_of(path)
            aliases: dict[str, str] = {}
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        aliases[(alias.asname or alias.name).split(".")[0]] = resolve(alias.name)
                elif isinstance(node, ast.ImportFrom):
                    target = resolve_from(selfmod, node)
                    if target == selfmod:
                        continue  # module-internal use is the point of privacy
                    for alias in node.names:
                        # `from m import public as _local` imports a PUBLIC member;
                        # the underscore alias is a local binding choice, not private access.
                        if alias.name.startswith("_") and not alias.name.startswith("__"):
                            violations.append(
                                f"{path}:{node.lineno} imports private {alias.name} from {target}"
                            )
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name)
                    and node.value.id in aliases
                    and node.attr.startswith("_")
                    and not node.attr.startswith("__")
                ):
                    target = aliases[node.value.id]
                    if target != selfmod and target.startswith("codex_image"):
                        violations.append(
                            f"{path}:{node.lineno} accesses private {target}.{node.attr}"
                        )
        self.assertEqual([], violations)


if __name__ == "__main__":
    unittest.main()
