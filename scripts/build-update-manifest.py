#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import quote


WINDOWS_PLATFORM = "windows-x86_64"
VERSION_PATTERN = re.compile(
    r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-beta\.(0|[1-9][0-9]*))?$"
)
WINDOWS_ASSET_NAMES = {
    "platforms": ("ilab-gpt-conjure_windows_portable_x64_{version}.zip", "portable-zip"),
    "standard_platforms": ("iLab-GPT-CONJURE-windows-x64_{version}.zip", "standard-zip"),
}


def read_sha256(asset_path: Path) -> str:
    sidecar = asset_path.with_name(f"{asset_path.name}.sha256.txt")
    if not sidecar.exists():
        raise SystemExit(f"missing SHA256 sidecar for {asset_path.name}")
    recorded = sidecar.read_text(encoding="utf-8").split()
    with asset_path.open("rb") as stream:
        actual_hash = hashlib.file_digest(stream, "sha256").hexdigest()
    if recorded != [actual_hash, asset_path.name]:
        raise SystemExit(
            f"SHA256 mismatch or incorrect sidecar filename for {asset_path.name}"
        )
    return actual_hash


def release_download_url(repo: str, tag: str, asset_name: str) -> str:
    return (
        f"https://github.com/{repo}/releases/download/"
        f"{quote(tag)}/{quote(asset_name)}"
    )


def build_manifest(
    *,
    assets_dir: Path,
    version: str,
    tag: str,
    repo: str,
    notes: str,
) -> dict[str, object]:
    normalized_version = version.strip()
    normalized_tag = tag.strip()
    if VERSION_PATTERN.fullmatch(normalized_version) is None:
        raise SystemExit(
            f"version must use MAJOR.MINOR.PATCH[-beta.N] canonical syntax: {version}"
        )
    if normalized_tag != f"v{normalized_version}":
        raise SystemExit(
            f"release tag {tag} does not match manifest version v{normalized_version}"
        )
    version = normalized_version
    tag = normalized_tag
    entries = {}
    for group, (template, package) in WINDOWS_ASSET_NAMES.items():
        name = template.format(version=version)
        matches = [path for path in assets_dir.rglob(name) if path.is_file()]
        if len(matches) != 1:
            raise SystemExit(f"expected exactly one {name}, found {len(matches)}")
        asset_path = matches[0]
        entries[group] = {WINDOWS_PLATFORM: {
            "asset": name,
            "url": release_download_url(repo, tag, name),
            "sha256": read_sha256(asset_path),
            "package": package,
        }}

    return {
        "schema_version": 1,
        "version": version,
        "release_url": f"https://github.com/{repo}/releases/tag/{quote(tag)}",
        "notes": notes,
        **entries,
    }


def manifest_signing_payload(manifest: dict[str, object]) -> bytes:
    lines = ["ilab-gpt-conjure-update-manifest-v1"]

    def field(name: str, value: object) -> None:
        text = str(value)
        lines.append(f"{name}:{len(text.encode('utf-8'))}:{text}")

    field("schema_version", manifest["schema_version"])
    field("version", manifest["version"])
    field("release_url", manifest["release_url"])
    platforms = manifest["platforms"]
    if not isinstance(platforms, dict):
        raise SystemExit("manifest platforms must be an object")
    for platform_key, entry in sorted(platforms.items()):
        if not isinstance(entry, dict):
            raise SystemExit(f"manifest platform {platform_key} must be an object")
        field("platform", platform_key)
        for field_name in ("asset", "url", "sha256", "package"):
            field(field_name, entry[field_name])
    return ("\n".join(lines) + "\n").encode("utf-8")


def standard_manifest_signing_payload(manifest: dict[str, object]) -> bytes:
    lines = ["ilab-gpt-conjure-standard-update-manifest-v1"]

    def field(name: str, value: object) -> None:
        text = str(value)
        lines.append(f"{name}:{len(text.encode('utf-8'))}:{text}")

    field("schema_version", manifest["schema_version"])
    field("version", manifest["version"])
    field("release_url", manifest["release_url"])
    platforms = manifest.get("standard_platforms")
    if not isinstance(platforms, dict):
        raise SystemExit("manifest standard_platforms must be an object")
    for platform_key, entry in sorted(platforms.items()):
        if not isinstance(entry, dict):
            raise SystemExit(f"manifest standard platform {platform_key} must be an object")
        field("standard_platform", platform_key)
        for field_name in ("asset", "url", "sha256", "package"):
            field(field_name, entry[field_name])
    return ("\n".join(lines) + "\n").encode("utf-8")


def sign_manifest(manifest: dict[str, object], private_key_b64: str) -> dict[str, str]:
    private_key_pem = base64.b64decode(private_key_b64)
    payload = manifest_signing_payload(manifest)
    return sign_payload(payload, private_key_pem)


def sign_standard_manifest(manifest: dict[str, object], private_key_b64: str) -> dict[str, str]:
    private_key_pem = base64.b64decode(private_key_b64)
    payload = standard_manifest_signing_payload(manifest)
    return sign_payload(payload, private_key_pem)


def sign_payload(payload: bytes, private_key_pem: bytes) -> dict[str, str]:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        key_path = root / "private.pem"
        payload_path = root / "payload.txt"
        signature_path = root / "signature.bin"
        key_path.write_bytes(private_key_pem)
        payload_path.write_bytes(payload)
        subprocess.run(
            [
                "openssl",
                "pkeyutl",
                "-sign",
                "-rawin",
                "-inkey",
                str(key_path),
                "-in",
                str(payload_path),
                "-out",
                str(signature_path),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        return {
            "algorithm": "ed25519",
            "value": base64.b64encode(signature_path.read_bytes()).decode("ascii"),
        }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build iLab CONJURE signed update manifest."
    )
    parser.add_argument("--assets-dir", required=True, type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--notes-file", type=Path)
    parser.add_argument("--signing-private-key-b64")
    parser.add_argument("--require-signature", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    notes = ""
    if args.notes_file:
        notes = args.notes_file.read_text(encoding="utf-8").strip()
    manifest = build_manifest(
        assets_dir=args.assets_dir,
        version=args.version,
        tag=args.tag,
        repo=args.repo,
        notes=notes,
    )
    if args.signing_private_key_b64:
        manifest["signature"] = sign_manifest(manifest, args.signing_private_key_b64)
        manifest["standard_signature"] = sign_standard_manifest(manifest, args.signing_private_key_b64)
    elif args.require_signature:
        raise SystemExit("signing private key is required when --require-signature is set")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
