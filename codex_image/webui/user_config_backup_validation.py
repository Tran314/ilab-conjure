from __future__ import annotations
import json
from pathlib import Path, PurePosixPath
from typing import Any
import zipfile
from .color_settings import normalize_color_palette_payload as _normalize_color_palette_payload
from .image_uploads import InvalidRasterImage, validate_raster_image
from .prompt_snippets import normalize_prompt_snippets_payload as _normalize_prompt_snippets_payload
from .provider_validation import validate_v2_payload
from .user_config_backup_components import ClientPreferences
from .user_config_backup_format import UserConfigBackupManifest
from .backup_core.paths import validated_member_path as _core_validated_member_path
from .backup_core.staging import extract_member_verified
from .backup_core.zip_validation import (
    CentralDirectoryCodes,
    CentralDirectoryLimits,
    CentralDirectoryValidator,
    stream_member_bytes,
)


ALLOWED_COMPRESSIONS = frozenset({zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED})


JSON_SUFFIX = ".json"


SETTINGS_MEMBERS = frozenset(
    {
        "settings/webui.json",
        "settings/auth-source.json",
        "settings/providers.json",
        "settings/network.json",
        "settings/client-preferences.json",
    }
)


FORBIDDEN_SECRET_KEYS = frozenset(
    {
        "access_token",
        "authorization",
        "cookie",
        "cookies",
        "oauth",
        "refresh_token",
        "token",
    }
)


def validated_zip_member_name(name: Any) -> str:
    return _core_validated_member_path(
        str(name or ""),
        "user_config_restore_member_path_invalid",
        require_nfkc_exact=True,
    )


def read_zip_member(
    archive: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    maximum: int,
) -> bytes:
    return stream_member_bytes(archive, info, maximum, "user_config_restore_manifest_too_large")


def json_value(payload: bytes, label: str) -> Any:
    try:
        return json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("user_config_restore_json_invalid") from exc


def json_object(payload: bytes, label: str) -> dict[str, Any]:
    value = json_value(payload, label)
    if not isinstance(value, dict):
        raise ValueError("user_config_restore_json_shape_invalid")
    return value


def contains_key(value: Any, target: str) -> bool:
    if isinstance(value, dict):
        return any(
            str(key).casefold() == target
            or contains_key(nested, target)
            for key, nested in value.items()
        )
    if isinstance(value, list):
        return any(contains_key(item, target) for item in value)
    return False


def reject_forbidden_secrets(
    value: Any,
    *,
    allow_provider_api_keys: bool,
    inside_provider: bool = False,
) -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            normalized = str(key).casefold()
            if normalized in FORBIDDEN_SECRET_KEYS:
                raise ValueError("user_config_restore_forbidden_secret_field")
            if normalized == "api_key" and not (
                allow_provider_api_keys and inside_provider
            ):
                raise ValueError("user_config_restore_secret_declaration_mismatch")
            child_inside_provider = inside_provider
            if normalized == "providers" and isinstance(nested, list):
                for provider in nested:
                    reject_forbidden_secrets(
                        provider,
                        allow_provider_api_keys=allow_provider_api_keys,
                        inside_provider=True,
                    )
                continue
            reject_forbidden_secrets(
                nested,
                allow_provider_api_keys=allow_provider_api_keys,
                inside_provider=child_inside_provider,
            )
    elif isinstance(value, list):
        for item in value:
            reject_forbidden_secrets(
                item,
                allow_provider_api_keys=allow_provider_api_keys,
                inside_provider=inside_provider,
            )


class UserConfigArchiveValidator:
    def __init__(self, max_entries: int, max_member_bytes: int, max_expanded_bytes: int, max_compression_ratio: float) -> None:
        self._max_entries = max_entries
        self._max_member_bytes = max_member_bytes
        self._max_expanded_bytes = max_expanded_bytes
        self._max_compression_ratio = max_compression_ratio
        self._central_directory = CentralDirectoryValidator(
            CentralDirectoryLimits(
                max_entries=max_entries,
                max_member_bytes=max_member_bytes,
                max_expanded_bytes=max_expanded_bytes,
                max_compression_ratio=max_compression_ratio,
            ),
            CentralDirectoryCodes(
                too_many_entries="user_config_restore_entries_too_many",
                duplicate_member="user_config_restore_duplicate_entry",
                member_too_large="user_config_restore_member_too_large",
                expanded_too_large="user_config_restore_expanded_too_large",
                compression_ratio="user_config_restore_compression_ratio",
                compression_unsupported="user_config_restore_compression_unsupported",
                encrypted_forbidden="user_config_restore_encrypted_entry",
                invalid_path="user_config_restore_member_path_invalid",
                symlink_forbidden="user_config_restore_non_regular_entry",
                non_regular="user_config_restore_non_regular_entry",
                zip_invalid="user_config_restore_member_path_invalid",
            ),
            validated_zip_member_name,
            reject_directories=True,
            enforce_ratio_only_when_nonempty=True,
        )

    def _validate_central_directory(
        self,
        infos: list[zipfile.ZipInfo],
    ) -> dict[str, zipfile.ZipInfo]:
        return self._central_directory.validate(infos)


    def _extract_member(
        self,
        archive: zipfile.ZipFile,
        info: zipfile.ZipInfo,
        staging: Path,
        expected_size: int,
        expected_sha256: str,
    ) -> None:
        target = staging.joinpath(*PurePosixPath(info.filename).parts)
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            target.parent.resolve(strict=True).relative_to(staging.resolve(strict=True))
        except (OSError, ValueError) as exc:
            raise ValueError("user_config_restore_member_path_invalid") from exc
        extract_member_verified(
            archive,
            info,
            target,
            expected_size=expected_size,
            expected_sha256=expected_sha256,
            mismatch_code="user_config_restore_member_size_mismatch",
            hash_mismatch_code="user_config_restore_member_hash_mismatch",
            max_bytes=self._max_member_bytes,
            oversize_code="user_config_restore_member_size_mismatch",
            no_follow=True,
            chmod_final=True,
        )


    def _validate_semantics(
        self,
        manifest: UserConfigBackupManifest,
        staging: Path,
    ) -> dict[str, Any]:
        json_payloads: dict[str, Any] = {}
        for member in manifest.members:
            path = staging.joinpath(*PurePosixPath(member.path).parts)
            if member.path.endswith(JSON_SUFFIX):
                payload = json_value(path.read_bytes(), member.path)
                reject_forbidden_secrets(
                    payload,
                    allow_provider_api_keys=(
                        manifest.contains_secrets
                        and member.path == "settings/providers.json"
                    ),
                )
                if (
                    not manifest.contains_secrets
                    and contains_key(payload, "api_key")
                ):
                    raise ValueError("user_config_restore_secret_declaration_mismatch")
                json_payloads[member.path] = payload

        self._validate_chips(json_payloads)
        self._validate_gallery(manifest, staging, json_payloads)
        self._validate_templates(manifest, staging, json_payloads)
        client_preferences = self._validate_settings(manifest, json_payloads)
        return {
            "json_payloads": json_payloads,
            "client_preferences": client_preferences,
        }


    def _validate_chips(self, payloads: dict[str, Any]) -> None:
        colors = payloads.get("chips/colors.json")
        snippets = payloads.get("chips/prompt-snippets.json")
        if colors is not None:
            if not isinstance(colors, dict):
                raise ValueError("user_config_restore_json_shape_invalid")
            _normalize_color_palette_payload(colors, default_when_missing=False)
        if snippets is not None:
            if not isinstance(snippets, dict):
                raise ValueError("user_config_restore_json_shape_invalid")
            _normalize_prompt_snippets_payload(snippets, default_when_missing=False)


    def _validate_gallery(
        self,
        manifest: UserConfigBackupManifest,
        staging: Path,
        payloads: dict[str, Any],
    ) -> None:
        categories = payloads.get("gallery/categories.json")
        if categories is not None and not isinstance(categories, list):
            raise ValueError("user_config_restore_json_shape_invalid")
        metadata_paths = {
            member.path: payloads[member.path]
            for member in manifest.members
            if member.path.startswith("gallery/items/")
            and member.path.endswith("/metadata.json")
        }
        for metadata_path, metadata in metadata_paths.items():
            if not isinstance(metadata, dict):
                raise ValueError("user_config_restore_json_shape_invalid")
            parts = PurePosixPath(metadata_path).parts
            item_id = parts[2]
            if str(metadata.get("id") or "") != item_id:
                raise ValueError("user_config_restore_gallery_metadata_invalid")
            filename = str(metadata.get("filename") or "")
            image_member = f"gallery/items/{item_id}/{filename}"
            entry = next(
                (member for member in manifest.members if member.path == image_member),
                None,
            )
            if entry is None:
                raise ValueError("user_config_restore_gallery_asset_missing")
            image_path = staging.joinpath(*PurePosixPath(image_member).parts)
            try:
                validated = validate_raster_image(
                    image_path.read_bytes(),
                    filename=filename,
                )
            except (InvalidRasterImage, OSError) as exc:
                raise ValueError("user_config_restore_raster_invalid") from exc
            if (
                metadata.get("sha256") != validated.sha256
                or metadata.get("size_bytes") != entry.size_bytes
                or metadata.get("mime_type") != validated.mime_type
            ):
                raise ValueError("user_config_restore_gallery_metadata_invalid")


    def _validate_templates(
        self,
        manifest: UserConfigBackupManifest,
        staging: Path,
        payloads: dict[str, Any],
    ) -> None:
        template_payload = payloads.get("templates/prompt-templates.json")
        if template_payload is None:
            return
        if not isinstance(template_payload, dict) or not isinstance(
            template_payload.get("templates"),
            list,
        ):
            raise ValueError("user_config_restore_json_shape_invalid")
        declared = {member.path: member for member in manifest.members}
        for template in template_payload["templates"]:
            if not isinstance(template, dict):
                raise ValueError("user_config_restore_json_shape_invalid")
            thumbnail_member = template.get("thumbnail_member")
            thumbnail_url = template.get("thumbnail_url")
            if thumbnail_member and thumbnail_url:
                raise ValueError("user_config_restore_template_thumbnail_ambiguous")
            if thumbnail_member:
                if not isinstance(thumbnail_member, str) or thumbnail_member not in declared:
                    raise ValueError("user_config_restore_template_thumbnail_missing")
        for member in manifest.members:
            if not member.path.startswith("templates/thumbnails/"):
                continue
            path = staging.joinpath(*PurePosixPath(member.path).parts)
            try:
                validated = validate_raster_image(path.read_bytes(), filename=path.name)
            except (InvalidRasterImage, OSError) as exc:
                raise ValueError("user_config_restore_raster_invalid") from exc
            if PurePosixPath(member.path).stem != validated.sha256:
                raise ValueError("user_config_restore_template_thumbnail_digest_invalid")


    def _validate_settings(
        self,
        manifest: UserConfigBackupManifest,
        payloads: dict[str, Any],
    ) -> ClientPreferences | None:
        if "settings" not in manifest.sections:
            return None
        if set(path for path in payloads if path.startswith("settings/")) != SETTINGS_MEMBERS:
            raise ValueError("user_config_restore_settings_members_invalid")
        webui = payloads["settings/webui.json"]
        auth = payloads["settings/auth-source.json"]
        providers = payloads["settings/providers.json"]
        network = payloads["settings/network.json"]
        preferences = payloads["settings/client-preferences.json"]
        if (
            not isinstance(webui, dict)
            or set(webui) != {"values", "present_fields"}
            or not isinstance(webui["values"], dict)
            or not isinstance(webui["present_fields"], list)
            or not isinstance(auth, dict)
            or set(auth) != {"source", "present"}
            or not isinstance(auth["present"], bool)
            or not isinstance(network, dict)
            or set(network) != {"values", "present_fields"}
            or not isinstance(preferences, dict)
        ):
            raise ValueError("user_config_restore_json_shape_invalid")
        validated_providers = validate_v2_payload(providers)
        if not manifest.contains_secrets and any(
            provider.get("api_key")
            for provider in validated_providers["providers"]
        ):
            raise ValueError("user_config_restore_secret_declaration_mismatch")
        if set(preferences) != {
            "theme",
            "notifications_in_app",
            "notifications_system",
        }:
            raise ValueError("user_config_restore_json_shape_invalid")
        try:
            return ClientPreferences(
                preferences["theme"],
                preferences["notifications_in_app"],
                preferences["notifications_system"],
            )
        except (KeyError, ValueError) as exc:
            raise ValueError("user_config_restore_json_shape_invalid") from exc
