from __future__ import annotations

import json
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path

from codex_image.webui.app import create_app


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


def _has_webui_data(path: Path) -> bool:
    if not path.is_dir():
        return False
    return any(
        (path / name).exists()
        for name in (
            "webui-settings.json",
            "webui-auth-settings.json",
            "webui-api-settings.json",
            "webui-network-egress-settings.json",
            "webui-color-settings.json",
            "webui-prompt-snippets.json",
            "webui-prompt-templates.json",
            "webui-inputs",
            "webui-outputs",
        )
    )


def migrate_bundled_data() -> None:
    """Copy pre-change in-bundle `data/` into the appdata dir once.

    Copies (never moves) and refuses to overwrite existing appdata content,
    matching the launcher's legacy portable-to-standard migration contract so
    `standard_storage.load_standard_storage_paths` can rebase saved paths.
    """
    source = BUNDLE_DIR / "data"
    target = DATA_DIR
    if source.resolve() == target or not _has_webui_data(source):
        return
    if _has_webui_data(target) or (target / MIGRATION_MARKER).exists():
        return
    shutil.copytree(source, target, symlinks=True)
    marker_path = target / MIGRATION_MARKER
    marker_path.parent.mkdir(parents=True, exist_ok=True)
    marker_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "source": str(source),
                "migrated_at_unix": int(datetime.now(UTC).timestamp()),
                "mode": "copy",
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )


migrate_bundled_data()

INPUT_ROOT = DATA_DIR / "webui-inputs"
OUTPUT_ROOT = DATA_DIR / "webui-outputs"

DATA_DIR.mkdir(parents=True, exist_ok=True)

app = create_app(
    input_root=INPUT_ROOT,
    output_root=OUTPUT_ROOT,
    gallery_root=INPUT_ROOT / "gallery",
    reference_asset_root=INPUT_ROOT / "reference-assets",
    source_data_root=OUTPUT_ROOT / "source-data",
    webui_settings_path=DATA_DIR / "webui-settings.json",
    auth_settings_path=DATA_DIR / "webui-auth-settings.json",
    api_settings_path=DATA_DIR / "webui-api-settings.json",
    network_egress_settings_path=DATA_DIR / "webui-network-egress-settings.json",
    color_settings_path=DATA_DIR / "webui-color-settings.json",
    prompt_snippets_path=DATA_DIR / "webui-prompt-snippets.json",
    prompt_templates_path=DATA_DIR / "webui-prompt-templates.json",
    enforce_single_instance=True,
)
