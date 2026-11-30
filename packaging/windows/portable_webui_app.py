from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import sys
from datetime import UTC, datetime
from pathlib import Path

from codex_image.webui.instance_lock import WebUIInstanceLock
from codex_image.webui.standard_storage import load_standard_storage_paths, standard_storage_defaults
from codex_image.webui.startup_auth import AUTH_SOURCES, initialize_auth_settings


APP_DIR = Path(__file__).resolve().parent
BUNDLE_DIR = APP_DIR.parent

# Match the standard app exactly: user data lives in the legacy roaming
# directory so it survives bundle swaps and is shared with the standard ZIP.
ROAMING_APPDATA = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
LEGACY_DATA_DIR_NAME = "iLab GPT CONJURE"
DEFAULT_DATA_DIR = ROAMING_APPDATA / LEGACY_DATA_DIR_NAME
DATA_DIR = Path(
    os.environ.get("ILAB_CONJURE_DATA_DIR") or DEFAULT_DATA_DIR
).resolve()

MIGRATION_MARKER = ".migration/portable-data-copied-v1.json"
AUTH_SETTINGS = "webui-auth-settings.json"
IMPORT_FROM = "ILAB_CONJURE_IMPORT_FROM"
OFFER_FOLDER = 2
LAUNCHER_DIRS = {"logs", "webui-inputs", "webui-outputs", "webui-outputs/source-data"}
LAUNCHER_FILES = {
    "logs/webui-server.log", "webui-outputs/webui-server.log",
    "post-update-onboarding.json", "update-notice.json",
}
WEBUI_DATA_NAMES = (
    "webui-settings.json", AUTH_SETTINGS, "webui-api-settings.json",
    "webui-network-egress-settings.json", "webui-color-settings.json",
    "webui-prompt-snippets.json", "webui-prompt-templates.json",
    "webui-inputs", "webui-outputs",
)


def _is_link(path: Path) -> bool:
    metadata = path.lstat()
    return stat.S_ISLNK(metadata.st_mode) or bool(
        getattr(metadata, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _legacy_source(selection: Path) -> Path | None:
    for candidate in (selection / "data", selection):
        if candidate.is_dir() and any((candidate / name).exists() for name in WEBUI_DATA_NAMES):
            return candidate.resolve()
    return None


def _launcher_only(target: Path, directory: Path) -> bool:
    if not directory.is_dir():
        return not directory.exists()
    for path in directory.iterdir():
        relative = path.relative_to(target).as_posix().lower()
        if _is_link(path):
            return False
        if path.is_dir() and relative in LAUNCHER_DIRS and _launcher_only(target, path):
            continue
        if path.is_file() and relative in LAUNCHER_FILES:
            continue
        if path.is_file() and relative == AUTH_SETTINGS:
            # Beta 8 launchers wrote this shape before importing. Keep the file
            # even if it matches the generated shape, since a user can select it too.
            try:
                auth = json.loads(path.read_text(encoding="utf-8"))
            except (UnicodeError, ValueError):
                return False
            if (
                isinstance(auth, dict)
                and set(auth) == {"source"}
                and isinstance(auth["source"], str)
                and auth["source"] in AUTH_SOURCES
            ):
                continue
        return False
    return True


def _copy_ignore(source: str, names: list[str]) -> set[str]:
    ignored = set()
    for name in names:
        if name.lower() in {".migration", ".webui-instance.lock"}:
            ignored.add(name)
        elif _is_link(Path(source) / name):
            raise ValueError(f"Cannot import a linked file or directory: {Path(source) / name}")
    return ignored


def _workspace(target: Path) -> Path:
    return target.parent / f".{target.name}.portable-import"


def _recover(target: Path, previous: Path) -> None:
    if not previous.exists():
        return
    if not target.exists():
        previous.rename(target)
    elif (target / MIGRATION_MARKER).is_file():
        shutil.rmtree(previous)
    else:
        raise ValueError(f"Cannot restore interrupted import. Both folders exist: {previous} and {target}")


def _copy_data(source: Path, target: Path, workspace: Path) -> str:
    incoming = workspace / "incoming"
    previous = workspace / "previous"
    try:
        shutil.copytree(source, incoming, ignore=_copy_ignore)
        marker = incoming / MIGRATION_MARKER
        marker.parent.mkdir()
        marker.write_text(json.dumps({
            "schema_version": 1,
            "source": str(source),
            "migrated_at_unix": int(datetime.now(UTC).timestamp()),
            "mode": "copy",
        }, ensure_ascii=False), encoding="utf-8")
        load_standard_storage_paths(target, settings_dir=incoming)

        kept_auth = False
        if target.exists():
            if not _launcher_only(target, target):
                raise ValueError(f"Data appeared in {target} during import. It was kept unchanged.")
            target.rename(previous)
            kept_auth = (previous / AUTH_SETTINGS).is_file()
            shutil.copytree(previous, incoming, dirs_exist_ok=True)
        incoming.rename(target)
    finally:
        _recover(target, previous)
        if incoming.exists():
            shutil.rmtree(incoming)
    message = f"Imported old portable data from {source} into {target}."
    if kept_auth:
        message += " The existing authentication selection was kept."
    return message + " Keep the old folder until you verify settings, gallery, history, and outputs."


def _prepare(target: Path, workspace: Path, selection: str | None, *, offer: bool = False) -> int:
    _recover(target, workspace / "previous")
    incoming = workspace / "incoming"
    if incoming.exists():
        shutil.rmtree(incoming)
    if (target / MIGRATION_MARKER).is_file():
        if selection:
            raise ValueError(f"An import is already recorded in {target}. Its files were kept unchanged.")
        return 0

    source = _legacy_source(Path(selection)) if selection else _legacy_source(BUNDLE_DIR / "data")
    if selection and source is None:
        raise ValueError(f"No portable WebUI data found in {selection}. Select the old package or its data folder.")

    empty = _launcher_only(target, target)
    if source is None:
        return OFFER_FOLDER if offer and empty else 0
    if source == target:
        print(f"Using portable data in place at {target}. No copy was needed.")
        return 0
    if source.is_relative_to(target) or target.is_relative_to(source):
        raise ValueError(f"Import requires separate data folders: {source} and {target}.")
    if not empty:
        message = f"Skipped import from {source}. {target} already contains data and was kept unchanged."
        if selection:
            raise ValueError(message)
        print(message)
        return 0
    print(_copy_data(source, target, workspace))
    return 0


def _main() -> int:
    parser = argparse.ArgumentParser(description="Prepare Windows portable WebUI data before startup.")
    parser.add_argument("--prepare", action="store_true", required=True)
    parser.add_argument("--offer", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--import-from")
    args = parser.parse_args()
    workspace = _workspace(DATA_DIR)
    try:
        with WebUIInstanceLock.acquire(workspace):
            selection = args.import_from or os.environ.get(IMPORT_FROM)
            return _prepare(DATA_DIR, workspace, selection, offer=args.offer)
    except (OSError, RuntimeError, ValueError) as exc:
        print(
            f"Portable data import failed: {exc}\nKeep the old folder and retry after resolving the error.",
            file=sys.stderr,
        )
        return 1


def _create_portable_app():
    from codex_image.webui.app import create_app

    workspace = _workspace(DATA_DIR)
    with WebUIInstanceLock.acquire(workspace):
        _prepare(DATA_DIR, workspace, os.environ.get(IMPORT_FROM))
        paths = (
            load_standard_storage_paths(DATA_DIR)
            if (DATA_DIR / MIGRATION_MARKER).is_file()
            else standard_storage_defaults(DATA_DIR)
        )
        initialize_auth_settings(DATA_DIR / AUTH_SETTINGS)
        return create_app(
            **paths,
            reference_asset_root=paths["input_root"] / "reference-assets",
            webui_settings_path=DATA_DIR / "webui-settings.json",
            auth_settings_path=DATA_DIR / AUTH_SETTINGS,
            api_settings_path=DATA_DIR / "webui-api-settings.json",
            network_egress_settings_path=DATA_DIR / "webui-network-egress-settings.json",
            color_settings_path=DATA_DIR / "webui-color-settings.json",
            prompt_snippets_path=DATA_DIR / "webui-prompt-snippets.json",
            prompt_templates_path=DATA_DIR / "webui-prompt-templates.json",
            enforce_single_instance=True,
        )


if __name__ == "__main__":
    raise SystemExit(_main())

app = _create_portable_app()
