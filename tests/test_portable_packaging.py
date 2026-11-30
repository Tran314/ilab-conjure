from __future__ import annotations

import json
import runpy
import shutil
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch
import os
import subprocess
import sys
import tempfile
import unittest


class PortablePackagingTests(unittest.TestCase):
    def test_runtime_cleanup_removes_build_only_files_and_keeps_http_transport(self) -> None:
        cleanup_script = Path("packaging/cleanup-runtime.py")
        self.assertTrue(cleanup_script.exists(), "runtime cleanup script should exist")

        for platform in ("macos", "windows"):
            with self.subTest(platform=platform), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                app_dir = root / "app"
                runtime_dir = root / "runtime"
                keep_paths = (
                    app_dir / "codex_image" / "httpx_transport.py",
                    app_dir / "codex_image" / "webui" / "static" / "app.js",
                    app_dir / ".deps" / "httpx" / "__init__.py",
                    app_dir / ".deps" / "certifi" / "cacert.pem",
                )
                remove_paths = (
                    app_dir / "codex_image" / "webui" / "frontend" / "src" / "feature.ts",
                    app_dir / "codex_image" / "webui" / "static" / "app.js.map",
                    app_dir / "codex_image" / "webui" / "static" / "styles" / "20-tasks.css",
                    app_dir / "package.json",
                    app_dir / "package-lock.json",
                    app_dir / "tsconfig.webui.json",
                    app_dir / "scripts" / "build-webui-css.mjs",
                    app_dir / "launcher" / "Cargo.toml",
                    app_dir / ".deps" / "pip" / "__init__.py",
                    app_dir / ".deps" / "setuptools" / "__init__.py",
                    app_dir / ".deps" / "distutils-precedence.pth",
                    app_dir / ".deps" / "colorama" / "tests" / "test_runtime.py",
                )
                if platform == "macos":
                    remove_paths += (
                        runtime_dir / "Python.framework" / "Versions" / "3.11" / "include" / "Python.h",
                        runtime_dir / "Python.framework" / "Versions" / "3.11" / "share" / "doc" / "python.txt",
                        runtime_dir / "Python.framework" / "Versions" / "3.11" / "lib" / "python3.11" / "test" / "test_os.py",
                        runtime_dir / "Python.framework" / "Versions" / "3.11" / "lib" / "python3.11" / "ctypes" / "test" / "test_runtime.py",
                        runtime_dir / "Python.framework" / "Versions" / "3.11" / "lib" / "python3.11" / "ensurepip" / "__init__.py",
                        runtime_dir / "Python.framework" / "Versions" / "3.11" / "lib" / "python3.11" / "site-packages" / "distutils-precedence.pth",
                    )
                else:
                    remove_paths += (
                        runtime_dir / "Lib" / "site-packages" / "pip" / "__init__.py",
                        runtime_dir / "Lib" / "site-packages" / "setuptools" / "__init__.py",
                        runtime_dir / "Lib" / "site-packages" / "distutils-precedence.pth",
                        runtime_dir / "Scripts" / "pip.exe",
                        runtime_dir / "Lib" / "ctypes" / "test" / "test_runtime.py",
                    )
                    keep_paths += (
                        runtime_dir / "Lib" / "site-packages" / "httpx" / "__init__.py",
                        runtime_dir / "Lib" / "site-packages" / "certifi" / "cacert.pem",
                    )

                for path in (*keep_paths, *remove_paths):
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text("fixture\n", encoding="utf-8")

                subprocess.run(
                    [
                        sys.executable,
                        str(cleanup_script),
                        "--app-dir",
                        str(app_dir),
                        "--runtime-dir",
                        str(runtime_dir),
                        "--platform",
                        platform,
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                )

                for path in keep_paths:
                    self.assertTrue(path.exists(), f"cleanup removed runtime file: {path}")
                for path in remove_paths:
                    self.assertFalse(path.exists(), f"cleanup retained build-only file: {path}")

    def test_all_packaged_webui_entrypoints_persist_network_egress_settings(self) -> None:
        entrypoints = (
            Path("packaging/macos/portable_webui_app.py"),
            Path("packaging/macos/standard_webui_app.py"),
            Path("packaging/windows/portable_webui_app.py"),
            Path("packaging/windows/standard_webui_app.py"),
        )
        expected = (
            'network_egress_settings_path=DATA_DIR '
            '/ "webui-network-egress-settings.json"'
        )

        for entrypoint in entrypoints:
            text = entrypoint.read_text(encoding="utf-8")
            self.assertIn(expected, text, str(entrypoint))

        launcher_text = Path("launcher/src/lib.rs").read_text(encoding="utf-8")
        self.assertIn('"webui-network-egress-settings.json"', launcher_text)

    def test_ci_workflow_avoids_github_unsupported_job_hashfiles_if(self) -> None:
        workflow = Path(".github/workflows/ci.yml")
        self.assertTrue(workflow.exists(), f"{workflow} should exist")

        text = workflow.read_text(encoding="utf-8")
        self.assertIn("name: CI", text)
        self.assertIn("Public export guard", text)
        self.assertIn("github.repository == 'kadevin/ilab-conjure'", text)
        jobs = text.split("\njobs:\n", 1)[1]
        for line in jobs.splitlines():
            if line.startswith("    if:"):
                self.assertNotIn("hashFiles(", line, "hashFiles is unavailable in job-level if")

    def test_windows_portable_packaging_files_define_self_contained_bundle(self) -> None:
        build_script = Path("packaging/windows/build-portable.ps1")
        launcher = Path("packaging/windows/Start WebUI Portable.bat")
        updater = Path("packaging/windows/Update WebUI Portable.bat")
        updater_helper = Path("packaging/windows/Update WebUI Portable.ps1")
        readme = Path("packaging/windows/README-portable.md")
        notices = Path("packaging/windows/THIRD_PARTY_NOTICES.md")

        for path in (build_script, launcher, updater, updater_helper, readme, notices):
            self.assertTrue(path.exists(), f"{path} should exist")

        build_text = build_script.read_text(encoding="utf-8")
        self.assertIn('$PythonVersion = "3.14.10"', build_text)
        self.assertIn("python-${PythonVersion}-embed-amd64.zip", build_text)
        self.assertIn("pip-26.2.2-py3-none-any.whl", build_text)
        self.assertIn("Python runtime SHA256 mismatch", build_text)
        self.assertIn("pip wheel SHA256 mismatch", build_text)
        self.assertIn("requirements-webui.txt", build_text)
        self.assertIn('"launcher"', build_text)
        self.assertIn("package.json", build_text)
        self.assertIn("package-lock.json", build_text)
        self.assertIn("tsconfig.webui.json", build_text)
        self.assertIn("scripts/build-webui-css.mjs", build_text)
        self.assertIn("certifi\\cacert.pem", build_text)
        self.assertIn("Start WebUI Portable.bat", build_text)
        self.assertIn("Update WebUI Portable.bat", build_text)
        self.assertIn("Update WebUI Portable.ps1", build_text)
        self.assertIn("THIRD_PARTY_NOTICES.md", build_text)
        self.assertIn("portable-version.txt", build_text)
        self.assertIn("cargo build --manifest-path", build_text)
        self.assertIn("launcher\\Cargo.toml", build_text)
        self.assertIn("Start iLab GPT CONJURE.exe", build_text)
        self.assertIn("Invoke-WebRequest", build_text)
        self.assertIn("Compress-Archive", build_text)
        self.assertIn("[System.IO.File]::WriteAllText", build_text)
        self.assertIn("[System.Text.Encoding]::ASCII", build_text)
        self.assertNotIn('" | Set-Content -Path $HashPath -Encoding ASCII', build_text)
        self.assertIn("codex_image", build_text)

        launcher_text = launcher.read_text(encoding="utf-8")
        self.assertIn(r"python\python.exe", launcher_text)
        prepare = launcher_text.index("portable_webui_app.py --prepare")
        self.assertLess(prepare, launcher_text.index('mkdir "%DATA_DIR%\\logs"'))
        self.assertLess(prepare, launcher_text.index("portable_webui_app:app"))
        self.assertNotIn("codex_image.webui.startup_auth", launcher_text)
        self.assertIn("SSL_CERT_FILE", launcher_text)
        self.assertIn("REQUESTS_CA_BUNDLE", launcher_text)
        self.assertIn(r"python\Lib\site-packages\certifi\cacert.pem", launcher_text)
        self.assertIn("portable_webui_app:app", launcher_text)
        self.assertIn("api/health", launcher_text)
        self.assertIn("DATA_DIR", launcher_text)
        self.assertIn("APPDATA", launcher_text)
        self.assertIn("ILAB_CONJURE_BUNDLE_DIR", launcher_text)
        self.assertIn("urllib.request.urlopen", launcher_text)
        self.assertNotIn("powershell", launcher_text.lower())
        self.assertNotIn("Invoke-RestMethod", launcher_text)
        self.assertNotIn("ExecutionPolicy", launcher_text)
        self.assertNotIn("LATEST_RELEASE_URL", launcher_text)
        self.assertNotIn("update-notice.json", launcher_text)
        self.assertNotIn("ILAB_SKIP_VERSION_CHECK", launcher_text)
        self.assertNotIn("ilab-gpt-conjure-portable-launcher", launcher_text)

        updater_text = updater.read_text(encoding="utf-8")
        updater_helper_text = updater_helper.read_text(encoding="utf-8")
        self.assertIn("Update WebUI Portable.ps1", updater_text)
        self.assertIn("powershell -NoProfile -File", updater_text)
        self.assertIn("%*", updater_text)
        self.assertIn("AUTO_MODE", updater_text)
        self.assertNotIn("ExecutionPolicy Bypass", updater_text)
        self.assertIn("https://github.com/Tran314/ilab-conjure/releases/latest/download/latest.json", updater_helper_text)
        self.assertIn("[switch]$AutoInstall", updater_helper_text)
        self.assertIn("[switch]$RestartLauncher", updater_helper_text)
        self.assertIn("windows-x86_64", updater_helper_text)
        self.assertIn(".platforms", updater_helper_text)
        self.assertIn(".sha256", updater_helper_text)
        self.assertIn("--verify-update-manifest", updater_helper_text)
        self.assertIn("$LauncherExe", updater_helper_text)
        self.assertNotIn("browser_download_url", updater_helper_text)
        self.assertIn("ilab-gpt-conjure_windows_portable_x64_", updater_helper_text)
        self.assertIn("Get-FileHash", updater_helper_text)
        self.assertIn("Expand-Archive", updater_helper_text)
        self.assertIn("data", updater_helper_text)
        self.assertIn("backup", updater_helper_text.lower())
        self.assertIn("Do not move data", updater_helper_text)
        self.assertIn('$VersionFile = Join-Path $BundleDir "portable-version.txt"', updater_helper_text)
        self.assertIn('"portable-version.txt"', updater_helper_text)
        self.assertIn("Get-CurrentPortableVersion", updater_helper_text)
        self.assertIn("Test-VersionCurrentOrNewer", updater_helper_text)
        self.assertIn("Already up to date", updater_helper_text)
        self.assertIn("update-notice.json", updater_helper_text)
        self.assertIn("iLab CONJURE portable updater", updater_helper_text)
        self.assertIn("Clear-UpdateNotice", updater_helper_text)
        self.assertIn("post-update-onboarding.json", updater_helper_text)
        self.assertIn("Write-PostUpdateOnboardingNotice", updater_helper_text)
        self.assertIn("Release asset:", updater_helper_text)
        self.assertIn("Manifest SHA256:", updater_helper_text)
        self.assertIn("Download URL:", updater_helper_text)
        self.assertIn("Assert-PathInsideBundle", updater_helper_text)
        self.assertIn("Refusing to modify path outside bundle", updater_helper_text)
        self.assertIn('"Start iLab GPT CONJURE.exe"', updater_helper_text)
        self.assertIn('@("app", "python", "Start iLab GPT CONJURE.exe", "portable-version.txt")', updater_helper_text)
        self.assertIn("Quit the system tray launcher", updater_helper_text)
        self.assertIn("Start-Sleep -Seconds 2", updater_helper_text)
        self.assertIn("Start-Process -FilePath $LauncherExe", updater_helper_text)
        self.assertLess(
            updater_helper_text.index('Write-Step "Checking latest release"'),
            updater_helper_text.index('Write-Host "Quit the system tray launcher'),
        )
        self.assertLess(
            updater_helper_text.index("Clear-UpdateNotice"),
            updater_helper_text.index("Write-PostUpdateOnboardingNotice -FromVersion $CurrentVersion -ToVersion $ReleaseVersion"),
        )

        readme_text = readme.read_text(encoding="utf-8")
        self.assertIn("Do not put API keys", readme_text)
        self.assertIn("Start iLab GPT CONJURE.exe", readme_text)
        self.assertIn("# iLab CONJURE Windows Portable Package", readme_text)
        self.assertIn("iLab CONJURE runtime source", readme_text)
        self.assertIn("Frontend TypeScript/CSS source, source maps, and frontend build metadata are", readme_text)
        self.assertIn("Complete source\nand rebuild instructions remain available in the public repository", readme_text)
        self.assertIn("system tray", readme_text.lower())
        self.assertIn("OpenAI-compatible API", readme_text)
        self.assertIn("Update WebUI Portable.bat", readme_text)
        self.assertIn("latest GitHub Release", readme_text)
        self.assertIn("does not contact GitHub", readme_text)
        self.assertIn("can start the bundled updater", readme_text)
        self.assertIn("Choose `Check for Updates`", readme_text)
        self.assertIn("confirm `Install Update`", readme_text)
        self.assertIn("restart the tray app", readme_text)
        self.assertIn("selected release asset", readme_text)
        self.assertNotIn("ILAB_SKIP_VERSION_CHECK=1", readme_text)
        notices_text = notices.read_text(encoding="utf-8")
        self.assertIn("Frontend npm packages", notices_text)
        self.assertIn("Konva", notices_text)
        self.assertIn("package-lock.json", notices_text)

    def test_macos_portable_packaging_files_define_arch_specific_bundles(self) -> None:
        build_script = Path("packaging/macos/build-portable.sh")
        launcher = Path("packaging/macos/Start WebUI Portable.command")
        updater = Path("packaging/macos/Update WebUI Portable.command")
        app_module = Path("packaging/macos/portable_webui_app.py")
        readme = Path("packaging/macos/README-portable.md")
        notices = Path("packaging/macos/THIRD_PARTY_NOTICES.md")

        for path in (build_script, launcher, updater, app_module, readme, notices):
            self.assertTrue(path.exists(), f"{path} should exist")

        build_text = build_script.read_text(encoding="utf-8")
        self.assertIn('PYTHON_VERSION="3.14.10"', build_text)
        self.assertIn("python-${PYTHON_VERSION}-macos11.pkg", build_text)
        self.assertIn('PACKAGE_ARCH="arm64"', build_text)
        self.assertIn('PACKAGE_ARCH="x64"', build_text)
        self.assertIn('x86_64)', build_text)
        self.assertIn('macos_portable_${PACKAGE_ARCH}', build_text)
        self.assertIn("pkgutil --expand-full", build_text)
        self.assertIn("install_name_tool", build_text)
        self.assertIn('name "*.dylib"', build_text)
        self.assertIn("codesign --force --sign -", build_text)
        self.assertIn("requirements-webui.txt", build_text)
        self.assertIn('"launcher"', build_text)
        self.assertIn("package.json", build_text)
        self.assertIn("package-lock.json", build_text)
        self.assertIn("tsconfig.webui.json", build_text)
        self.assertIn("scripts/build-webui-css.mjs", build_text)
        self.assertIn("certifi/cacert.pem", build_text)
        self.assertIn("Start WebUI Portable.command", build_text)
        self.assertIn("Update WebUI Portable.command", build_text)
        self.assertIn("THIRD_PARTY_NOTICES.md", build_text)
        self.assertIn("portable-version.txt", build_text)
        self.assertIn("cargo build --manifest-path", build_text)
        self.assertIn("launcher/Cargo.toml", build_text)
        self.assertIn('APP_LAUNCHER_NAME="Start iLab GPT CONJURE"', build_text)
        self.assertIn('APP_BUNDLE_NAME="${APP_LAUNCHER_NAME}.app"', build_text)
        self.assertIn("AppIcon.icns", build_text)
        self.assertIn("iconutil -c icns", build_text)
        self.assertIn("sips -s format png -z 1024 1024", build_text)
        self.assertNotIn("qlmanage -t", build_text)
        self.assertIn("CFBundleIconFile", build_text)
        self.assertIn("<string>iLab CONJURE</string>", build_text)
        self.assertIn("LSUIElement", build_text)
        self.assertIn("chflags -R nouchg,noschg,nohidden", build_text)
        self.assertIn('find "$root" \\( -name ".DS_Store"', build_text)
        self.assertIn("remove_build_path", build_text)
        self.assertIn("COPYFILE_DISABLE=1", build_text)
        self.assertIn("zip -qry --symlinks", build_text)
        self.assertIn('"*/.DS_Store"', build_text)
        self.assertIn('"__MACOSX/*"', build_text)
        self.assertNotIn("--sequesterRsrc", build_text)
        self.assertIn("portable_webui_app", build_text)

        launcher_text = launcher.read_text(encoding="utf-8")
        self.assertIn('export PATH="/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"', launcher_text)
        self.assertIn("Python.framework/Versions/Current/bin/python3", launcher_text)
        self.assertIn("codex_image.webui.startup_auth", launcher_text)
        self.assertIn("webui-auth-settings.json", launcher_text)
        self.assertIn("PYTHON_FRAMEWORK=", launcher_text)
        self.assertIn("clear_macos_quarantine", launcher_text)
        self.assertIn("com.apple.quarantine", launcher_text)
        self.assertIn("xattr -dr com.apple.quarantine", launcher_text)
        self.assertIn("for bundle_path in", launcher_text)
        self.assertNotIn("for path in", launcher_text)
        self.assertIn("SSL_CERT_FILE", launcher_text)
        self.assertIn("REQUESTS_CA_BUNDLE", launcher_text)
        self.assertIn(".deps/certifi/cacert.pem", launcher_text)
        self.assertIn("portable_webui_app:app", launcher_text)
        self.assertIn("api/health", launcher_text)
        self.assertIn("data", launcher_text)
        self.assertIn("ILAB_CONJURE_BUNDLE_DIR", launcher_text)
        self.assertNotIn("LATEST_RELEASE_URL", launcher_text)
        self.assertNotIn("check_latest_release_notice", launcher_text)
        self.assertNotIn("--max-time 2", launcher_text)
        self.assertNotIn("ILAB_SKIP_VERSION_CHECK", launcher_text)
        self.assertNotIn("json.dump", launcher_text)
        self.assertNotIn("ilab-gpt-conjure-portable-launcher", launcher_text)
        self.assertNotIn("update-notice.json", launcher_text)

        updater_text = updater.read_text(encoding="utf-8")
        self.assertIn("https://github.com/Tran314/ilab-conjure/releases/latest/download/latest.json", updater_text)
        self.assertIn("AUTO_INSTALL=0", updater_text)
        self.assertIn("RESTART_LAUNCHER=0", updater_text)
        self.assertIn("--auto", updater_text)
        self.assertIn("--restart-launcher", updater_text)
        self.assertIn("darwin-aarch64", updater_text)
        self.assertIn("darwin-x86_64", updater_text)
        self.assertIn('"platforms"', updater_text)
        self.assertIn('"sha256"', updater_text)
        self.assertIn("--verify-update-manifest", updater_text)
        self.assertIn("LAUNCHER_BIN", updater_text)
        self.assertNotIn("browser_download_url", updater_text)
        self.assertIn("ilab-gpt-conjure_macos_portable_${PACKAGE_ARCH}_", updater_text)
        self.assertIn("shasum -a 256", updater_text)
        self.assertIn("ditto -x -k", updater_text)
        self.assertIn("data", updater_text)
        self.assertIn("backup", updater_text.lower())
        self.assertIn("Do not move data", updater_text)
        self.assertIn('VERSION_FILE="${BUNDLE_DIR}/portable-version.txt"', updater_text)
        self.assertIn('"portable-version.txt"', updater_text)
        self.assertIn("current_portable_version", updater_text)
        self.assertIn("version_is_current_or_newer", updater_text)
        self.assertIn("Already up to date", updater_text)
        self.assertIn("update-notice.json", updater_text)
        self.assertIn("iLab CONJURE portable updater", updater_text)
        self.assertIn("clear_update_notice", updater_text)
        self.assertIn("post-update-onboarding.json", updater_text)
        self.assertIn("write_post_update_onboarding_notice", updater_text)
        self.assertIn("Release asset:", updater_text)
        self.assertIn("Manifest SHA256:", updater_text)
        self.assertIn("Download URL:", updater_text)
        self.assertIn("assert_in_bundle", updater_text)
        self.assertIn("Refusing to modify path outside bundle", updater_text)
        self.assertIn('"Start iLab GPT CONJURE.app"', updater_text)
        self.assertIn('"app" "python" "Start iLab GPT CONJURE.app" "portable-version.txt"', updater_text)
        self.assertIn("Quit the menu bar launcher", updater_text)
        self.assertIn("pause_to_continue", updater_text)
        self.assertIn("sleep 2", updater_text)
        self.assertIn('open "${BUNDLE_DIR}/Start iLab GPT CONJURE.app"', updater_text)
        self.assertLess(
            updater_text.index('step "Checking latest release"'),
            updater_text.index('echo "Quit the menu bar launcher'),
        )
        self.assertLess(
            updater_text.index("clear_update_notice"),
            updater_text.index('write_post_update_onboarding_notice "$CURRENT_VERSION" "$RELEASE_TAG"'),
        )
        self.assertIn("xattr -dr com.apple.quarantine", updater_text)

        app_module_text = app_module.read_text(encoding="utf-8")
        self.assertIn("ILAB_CONJURE_DATA_DIR", app_module_text)
        self.assertIn("create_app", app_module_text)
        self.assertIn("enforce_single_instance=True", app_module_text)

        readme_text = readme.read_text(encoding="utf-8")
        self.assertIn("Double-click", readme_text)
        self.assertIn("Start iLab GPT CONJURE.app", readme_text)
        self.assertIn("# iLab CONJURE macOS Portable Package", readme_text)
        self.assertIn("iLab CONJURE runtime source", readme_text)
        self.assertIn("Frontend TypeScript/CSS source, source maps, and frontend build metadata are", readme_text)
        self.assertIn("Complete source\nand rebuild instructions remain available in the public repository", readme_text)
        self.assertIn("menu bar", readme_text.lower())
        self.assertIn("Apple Silicon", readme_text)
        self.assertIn("Intel", readme_text)
        self.assertIn("unsigned portable zip", readme_text)
        self.assertIn("unsigned `.app` launcher", readme_text)
        self.assertIn("tries to remove quarantine", readme_text)
        self.assertIn("xattr -dr com.apple.quarantine", readme_text)
        self.assertIn("OpenAI-compatible API", readme_text)
        self.assertIn("Update WebUI Portable.command", readme_text)
        self.assertIn("GitHub Releases", readme_text)
        self.assertIn("does not contact GitHub", readme_text)
        self.assertIn("can start the", readme_text)
        self.assertIn("Choose `Check for Updates`", readme_text)
        self.assertIn("confirm `Install Update`", readme_text)
        self.assertIn("restart the menu bar app", readme_text)
        self.assertIn("selected release asset", readme_text)
        self.assertNotIn("ILAB_SKIP_VERSION_CHECK=1", readme_text)
        notices_text = notices.read_text(encoding="utf-8")
        self.assertIn("Frontend npm packages", notices_text)
        self.assertIn("Konva", notices_text)
        self.assertIn("package-lock.json", notices_text)

    def test_macos_standard_app_packaging_builds_ad_hoc_signed_dmg(self) -> None:
        build_script = Path("packaging/macos/build-app.sh")
        app_module = Path("packaging/macos/standard_webui_app.py")
        readme = Path("packaging/macos/README-app.md")

        for path in (build_script, app_module, readme):
            self.assertTrue(path.exists(), f"{path} should exist")

        build_text = build_script.read_text(encoding="utf-8")
        self.assertIn('APP_BUNDLE_NAME="iLab GPT CONJURE.app"', build_text)
        self.assertIn("<string>iLab CONJURE</string>", build_text)
        self.assertIn('hdiutil create -volname "iLab CONJURE"', build_text)
        self.assertIn('DMG_NAME="iLab-GPT-CONJURE-macos-${PACKAGE_ARCH}-${SAFE_VERSION}.dmg"', build_text)
        self.assertIn("Contents/Resources/app", build_text)
        self.assertIn("Contents/Resources/python", build_text)
        self.assertIn("Contents/Helpers", build_text)
        self.assertIn("standard_webui_app.py", build_text)
        self.assertIn("create-dmg-root", build_text)
        self.assertIn("/Applications", build_text)
        self.assertIn("hdiutil create", build_text)
        self.assertIn("UDZO", build_text)
        self.assertIn("codesign --force --sign -", build_text)
        self.assertIn("ilab-conjure-standard-updater", build_text)
        self.assertIn('--bin ilab-conjure-standard-updater', build_text)
        self.assertIn('APP_BUNDLE_HELPERS', build_text)
        self.assertLess(
            build_text.index('remove_local_artifacts "$APP_BUNDLE_ROOT"'),
            build_text.index('codesign --force --deep --sign - "$APP_BUNDLE_ROOT"'),
        )
        self.assertIn("APP_LAUNCHER_MODE=standard", build_text)
        self.assertIn("ILAB_CONJURE_APP_DIR", build_text)
        self.assertIn("ILAB_CONJURE_DATA_DIR", build_text)
        self.assertNotIn("Start WebUI Portable.command", build_text)

        app_module_text = app_module.read_text(encoding="utf-8")
        self.assertIn("Application Support", app_module_text)
        self.assertIn("iLab GPT CONJURE", app_module_text)
        self.assertIn("ILAB_CONJURE_DATA_DIR", app_module_text)
        self.assertIn("create_app", app_module_text)
        self.assertIn("enforce_single_instance=True", app_module_text)

        readme_text = readme.read_text(encoding="utf-8")
        self.assertIn("Drag iLab GPT CONJURE.app to Applications", readme_text)
        self.assertIn("# iLab CONJURE macOS Standard App package", readme_text)
        self.assertIn("~/Library/Application Support/iLab GPT CONJURE", readme_text)
        self.assertIn("portable data", readme_text)
        self.assertIn("not notarized", readme_text)
        self.assertIn("Install Update", readme_text)
        self.assertIn("automatically replaces", readme_text)
        self.assertIn("first version", readme_text)

    @unittest.skipIf(sys.platform == "win32", "macOS packaging shell requires bash")
    def test_macos_dmg_creation_requires_successful_signing_and_strict_verification(self) -> None:
        build_text = Path("packaging/macos/build-app.sh").read_text(encoding="utf-8")
        self.assertIn("\nset -euo pipefail\n", build_text)
        start = build_text.index('remove_local_artifacts "$APP_BUNDLE_ROOT"\n')
        end = build_text.index('\nSHA256=', start)
        # Execute the actual final packaging steps with signature tools stubbed;
        # this must fail closed without rebuilding Python or the Rust launcher.
        final_steps = build_text[start:end]
        stubs = r'''
set -euo pipefail
remove_local_artifacts() { :; }
codesign() {
  local step=app-sign
  local target="${@: -1}"
  if [[ "$1" == "--verify" ]]; then
    [[ "$*" == *"--deep"* && "$*" == *"--strict"* ]] || return 31
    if [[ "$target" == "$DMG_ROOT/$APP_BUNDLE_NAME/Contents/Resources/python/Python.framework" ]]; then
      step=framework-verify
    elif [[ "$target" == "$DMG_ROOT/$APP_BUNDLE_NAME" ]]; then
      step=app-verify
    else
      return 32
    fi
  elif [[ "$target" == "$PYTHON_FRAMEWORK" ]]; then
    step=framework-sign
  else
    [[ "$target" == "$APP_BUNDLE_ROOT" ]] || return 33
  fi
  printf '%s\n' "$step" >> "$TRACE"
  if [[ "$FAIL_STEP" == "$step" ]]; then
    echo "fixture signature failure" >&2
    return 23
  fi
}
hdiutil() { printf 'dmg\n' >> "$TRACE"; touch "$DMG_PATH"; }
'''
        successful_steps = ["framework-sign", "app-sign", "framework-verify", "app-verify", "dmg"]
        for fail_step in (*successful_steps[:-1], "none"):
            with self.subTest(fail_step=fail_step), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                app_name = "Test App.app"
                app = root / app_name
                app.mkdir()
                trace = root / "trace.txt"
                dmg = root / "result.dmg"
                result = subprocess.run(
                    ["bash", "-c", stubs + final_steps],
                    env={
                        **os.environ,
                        "APP_BUNDLE_ROOT": str(app),
                        "APP_BUNDLE_NAME": app_name,
                        "PYTHON_FRAMEWORK": str(app / "Contents/Resources/python/Python.framework"),
                        "DMG_ROOT": str(root / "dmg root"),
                        "DMG_PATH": str(dmg),
                        "TRACE": str(trace),
                        "FAIL_STEP": fail_step,
                    },
                    capture_output=True,
                    text=True,
                )
                if fail_step == "none":
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(trace.read_text().splitlines(), successful_steps)
                    self.assertTrue(dmg.exists())
                else:
                    self.assertEqual(result.returncode, 23, result.stderr)
                    self.assertIn("fixture signature failure", result.stderr)
                    self.assertFalse(dmg.exists())
                    self.assertNotIn("dmg", trace.read_text().splitlines())

    def test_windows_standard_app_zip_packaging_is_not_an_installer(self) -> None:
        build_script = Path("packaging/windows/build-app.ps1")
        app_module = Path("packaging/windows/standard_webui_app.py")
        readme = Path("packaging/windows/README-app.md")

        for path in (build_script, app_module, readme):
            self.assertTrue(path.exists(), f"{path} should exist")

        build_text = build_script.read_text(encoding="utf-8")
        self.assertIn('$BundleName = "iLab-GPT-CONJURE-windows-x64"', build_text)
        self.assertIn("iLab GPT CONJURE.exe", build_text)
        self.assertIn("resources", build_text)
        self.assertIn("standard_webui_app.py", build_text)
        self.assertIn("APP_LAUNCHER_MODE", build_text)
        self.assertIn("standard", build_text)
        self.assertIn("ILAB_CONJURE_APP_DIR", build_text)
        self.assertIn("ILAB_CONJURE_DATA_DIR", build_text)
        self.assertIn("Compress-Archive", build_text)
        self.assertIn("[System.IO.File]::WriteAllText", build_text)
        self.assertIn("[System.Text.Encoding]::ASCII", build_text)
        self.assertNotIn('" | Set-Content -Path $HashPath -Encoding ASCII', build_text)
        self.assertNotIn("New-ItemProperty", build_text)
        self.assertNotIn("Start Menu", build_text)

        app_module_text = app_module.read_text(encoding="utf-8")
        self.assertIn("APPDATA", app_module_text)
        self.assertIn("iLab GPT CONJURE", app_module_text)
        self.assertIn("ILAB_CONJURE_DATA_DIR", app_module_text)
        self.assertIn("create_app", app_module_text)
        self.assertIn("enforce_single_instance=True", app_module_text)

        readme_text = readme.read_text(encoding="utf-8")
        self.assertIn("%APPDATA%\\iLab GPT CONJURE", readme_text)
        self.assertIn("# iLab CONJURE Windows Standard App ZIP", readme_text)
        self.assertIn("portable data", readme_text)
        self.assertIn("This is not an installer", readme_text)

    def test_root_launchers_initialize_auth_settings(self) -> None:
        mac_launcher = Path("Start WebUI.command")
        debug_launcher = Path("Start WebUI Debug.command")
        windows_launcher = Path("Start WebUI.bat")

        for path in (mac_launcher, debug_launcher, windows_launcher):
            self.assertTrue(path.exists(), f"{path} should exist")
            text = path.read_text(encoding="utf-8")
            self.assertIn("codex_image.webui.startup_auth", text)
            self.assertIn("output", text)
            self.assertIn("webui-auth-settings.json", text)

    def test_portable_release_workflow_runs_after_ci_success(self) -> None:
        workflow = Path(".github/workflows/release-portable.yml")
        self.assertTrue(workflow.exists(), f"{workflow} should exist")

        text = workflow.read_text(encoding="utf-8")
        self.assertIn("workflow_run:", text)
        self.assertIn('workflows: ["CI"]', text)
        self.assertIn("types: [completed]", text)
        self.assertIn("github.event.workflow_run.conclusion == 'success'", text)
        self.assertIn("github.event.workflow_run.event == 'push'", text)
        self.assertIn("github.event.workflow_run.head_branch == 'main'", text)
        self.assertIn("packaging/windows/build-portable.ps1", text)
        self.assertIn("packaging/macos/build-portable.sh", text)
        self.assertIn("packaging/windows/build-app.ps1", text)
        self.assertIn("packaging/macos/build-app.sh", text)
        self.assertIn("macos-15", text)
        self.assertIn("macos-15-intel", text)
        self.assertIn("macos-portable", text)
        self.assertIn("macos-portable-arm64", text)
        self.assertIn("macos-portable-x64", text)
        self.assertIn("macos-dmg-arm64", text)
        self.assertIn("macos-dmg-x64", text)
        self.assertIn("windows-app-x64", text)
        self.assertIn("actions/upload-artifact", text)
        self.assertIn("actions/download-artifact", text)
        self.assertIn("scripts/publish-release.py", text)
        self.assertIn("ILAB_CONJURE_UPDATE_SIGNING_PRIVATE_KEY_B64", text)
        self.assertIn("Check out release notes", text)
        self.assertIn("ref: ${{ needs.resolve-release.outputs.checkout-ref }}", text)
        self.assertIn('--repo "$GITHUB_REPOSITORY"', text)
        self.assertEqual(text.count("python scripts/check-package-smoke.py"), 4)
        self.assertIn("environment: release", text)
        # Release-note content, complete asset lists and signing failures are exercised
        # by test_release_pipeline instead of coupling this contract to inline awk.

    def test_windows_portable_defaults_to_appdata_data_dir(self) -> None:
        app_module = Path("packaging/windows/portable_webui_app.py")
        text = app_module.read_text(encoding="utf-8")
        self.assertIn("APPDATA", text)
        self.assertIn('"iLab GPT CONJURE"', text)
        self.assertIn("ILAB_CONJURE_DATA_DIR", text)
        # In-bundle data may only appear as the migration source, never as the default.
        self.assertNotIn('os.environ.get("ILAB_CONJURE_DATA_DIR") or BUNDLE_DIR', text)

        launcher = Path("packaging/windows/Start WebUI Portable.bat").read_text(
            encoding="utf-8"
        )
        self.assertIn("%APPDATA%\\iLab GPT CONJURE", launcher)
        self.assertNotIn("%BUNDLE_DIR%data", launcher)

        updater = Path("packaging/windows/Update WebUI Portable.ps1").read_text(
            encoding="utf-8"
        )
        self.assertIn("ILAB_CONJURE_DATA_DIR", updater)
        self.assertIn("APPDATA", updater)
        replace_items = updater.split("$ReplaceItems = @(", 1)[1].split(")", 1)[0]
        self.assertNotIn('"data"', replace_items)

        build = Path("packaging/windows/build-portable.ps1").read_text(
            encoding="utf-8"
        )
        self.assertNotIn('$DataDir = Join-Path $BundleRoot "data"', build)
        self.assertNotIn('Join-Path $BundleRoot "data"', build)

        readme = Path("packaging/windows/README-portable.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("%APPDATA%\\iLab GPT CONJURE", readme)

    def test_windows_portable_entrypoint_resolves_appdata_and_migrates_bundled_data(
        self,
    ) -> None:
        entrypoint = Path("packaging/windows/portable_webui_app.py").resolve()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = root / "bundle"
            app_dir = bundle / "app"
            app_dir.mkdir(parents=True)
            module_path = app_dir / "portable_webui_app.py"
            module_path.write_bytes(entrypoint.read_bytes())

            legacy = bundle / "data"
            (legacy / "webui-inputs" / "gallery").mkdir(parents=True)
            (legacy / "webui-auth-settings.json").write_text('{"source":"codex"}', encoding="utf-8")
            (legacy / "webui-settings.json").write_text("{}", encoding="utf-8")
            roaming = root / "Roaming"
            env = {
                "APPDATA": str(roaming),
                "ILAB_CONJURE_DATA_DIR": "",
                "ILAB_CONJURE_IMPORT_FROM": "",
            }
            with (
                patch.dict(os.environ, env),
                patch("codex_image.webui.app.create_app", side_effect=lambda **kw: kw),
            ):
                namespace = runpy.run_path(str(module_path))

            expected = (roaming / "iLab GPT CONJURE").resolve()
            self.assertEqual(namespace["DATA_DIR"], expected)
            # Old in-bundle data was copied, not moved, and marked as a copy.
            self.assertTrue((legacy / "webui-settings.json").exists())
            self.assertTrue((expected / "webui-settings.json").exists())
            self.assertTrue((expected / "webui-inputs" / "gallery").exists())
            marker = json.loads(
                (expected / ".migration/portable-data-copied-v1.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(marker["mode"], "copy")

            # Existing appdata content is never overwritten on later launches.
            (legacy / "webui-api-settings.json").write_text("{}", encoding="utf-8")
            with (
                patch.dict(os.environ, env),
                patch("codex_image.webui.app.create_app", side_effect=lambda **kw: kw),
            ):
                runpy.run_path(str(module_path))
            self.assertFalse((expected / "webui-api-settings.json").exists())

    def _windows_portable_fixture(self, root: Path) -> tuple[Path, Path, dict[str, str]]:
        app = root / "new bundle" / "app" / "portable_webui_app.py"
        app.parent.mkdir(parents=True)
        shutil.copyfile("packaging/windows/portable_webui_app.py", app)
        target = root / "profile" / "iLab GPT CONJURE"
        env = {
            **os.environ,
            "APPDATA": str(target.parent),
            "ILAB_CONJURE_DATA_DIR": "",
            "ILAB_CONJURE_IMPORT_FROM": "",
            "PYTHONPATH": str(Path.cwd()),
            "WEB_CONCURRENCY": "1",
        }
        return app, target, env

    def _run_windows_portable_prepare(
        self, app: Path, env: dict[str, str], *args: str,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-X", "utf8", str(app), "--prepare", *args],
            cwd=app.parent, env=env, capture_output=True, encoding="utf-8", timeout=20,
        )

    def test_windows_portable_separate_package_preserves_gallery_history_and_outputs(self) -> None:
        from fastapi.testclient import TestClient
        from codex_image.webui.app import create_app
        from codex_image.webui.gallery_storage import GalleryStorage
        from codex_image.webui.settings_store import WebUISettings
        from codex_image.webui.storage import TaskStorage
        from tests.test_webui_storage import _png_bytes

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            app_path, target, env = self._windows_portable_fixture(root)
            source = root / "旧 portable" / "data"
            external = root / "external input"
            old_output = source / "webui-outputs"
            settings = WebUISettings(source / "webui-settings.json")
            settings.write_paths({
                "input_root": str(external),
                "gallery_root": str(external / "gallery"),
                "output_root": str(old_output),
                "source_data_root": str(old_output / "source-data"),
            })
            settings.write_locale("de")
            old_auth = source / "webui-auth-settings.json"
            old_auth.write_text('{"source":"codex"}', encoding="utf-8")
            image = _png_bytes((4, 4))
            copied_gallery = source / "webui-inputs/gallery"
            copied_gallery.mkdir(parents=True)
            (copied_gallery / "copied.png").write_bytes(image)
            gallery = GalleryStorage(external / "gallery")
            category = gallery.create_category("Portable test")
            item = gallery.create_item("Old image", category["id"], "old.png", image, "image/png")
            storage = TaskStorage(old_output, input_root=external, source_data_root=old_output / "source-data")
            task_id = storage.create_task("generate").task_id
            output = storage.output_file(storage.write_output(task_id, image, "png"))
            storage.write_metadata(task_id, {
                "task_id": task_id, "mode": "generate", "status": "completed",
                "created_at": "2026-08-01T00:00:00Z", "prompt": "previous portable task",
                "output_file": output, "output_files": [output], "generated_count": 1, "total_count": 1,
            })

            offered = self._run_windows_portable_prepare(app_path, env, "--offer")
            self.assertEqual(offered.returncode, 2, offered.stderr)
            self.assertFalse(target.exists())
            target.mkdir()
            imported = self._run_windows_portable_prepare(
                app_path, {**env, "ILAB_CONJURE_IMPORT_FROM": str(source.parent)},
            )
            self.assertEqual(imported.returncode, 0, imported.stderr)
            self.assertIn("Imported old portable data", imported.stdout)
            self.assertEqual((target / old_auth.name).read_bytes(), old_auth.read_bytes())
            self.assertTrue(settings.path.is_file())
            self.assertFalse((target / "webui-outputs/source-data/webui.db").exists())
            self.assertEqual((target / "webui-inputs/gallery/copied.png").read_bytes(), image)
            rebased = WebUISettings(target / settings.path.name).read_paths()
            self.assertEqual(rebased["output_root"], target / "webui-outputs")
            self.assertEqual(rebased["source_data_root"], target / "webui-outputs/source-data")
            self.assertEqual(rebased["input_root"], external)
            self.assertEqual(rebased["gallery_root"], external / "gallery")
            source.rename(source.with_name("retained data"))

            for _ in range(2):
                with (
                    chdir(root),
                    patch.dict(os.environ, env),
                    patch("codex_image.webui.app.create_app", side_effect=lambda **kwargs: create_app(
                        **kwargs, auth_checker=lambda: False, auto_start_queue=False,
                    )),
                ):
                    app = runpy.run_path(str(app_path))["app"]
                with TestClient(app) as client:
                    self.assertEqual(client.get("/api/settings").json()["settings"]["locale"], "de")
                    listed = client.get("/api/gallery").json()["items"]
                    self.assertIn(item["id"], [entry["id"] for entry in listed])
                    self.assertEqual(client.get(f"/api/gallery/{item['id']}/image").content, image)
                    history = client.get("/api/task-history/tasks").json()["tasks"]
                    self.assertEqual([entry["task_id"] for entry in history], [task_id])
                    response = client.get(f"/outputs/{output}")
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.content, image)

    def test_windows_portable_preflight_keeps_existing_target_data_and_explains_skip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app, target, env = self._windows_portable_fixture(Path(tmp))
            bundled = app.parent.parent / "data"
            bundled.mkdir()
            (bundled / "webui-settings.json").write_text('{"locale":"en"}', encoding="utf-8")
            target.mkdir(parents=True)
            existing = target / "webui-settings.json"
            existing.write_text('{"locale":"de"}', encoding="utf-8")

            automatic = self._run_windows_portable_prepare(app, env, "--offer")
            self.assertEqual(automatic.returncode, 0, automatic.stderr)
            self.assertIn("already contains data", automatic.stdout)
            explicit = self._run_windows_portable_prepare(app, env, "--import-from", str(bundled))
            self.assertEqual(explicit.returncode, 1, explicit.stdout)
            self.assertIn("already contains data", explicit.stderr)
            self.assertEqual(existing.read_text(encoding="utf-8"), '{"locale":"de"}')
            self.assertFalse((target / ".migration").exists())

    def test_windows_portable_failed_install_restores_launcher_files_and_can_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app, target, env = self._windows_portable_fixture(Path(tmp).resolve())
            bundled = app.parent.parent / "data"
            bundled.mkdir()
            (bundled / "webui-settings.json").write_text('{"locale":"en"}', encoding="utf-8")
            (bundled / "webui-auth-settings.json").write_text('{"source":"codex"}', encoding="utf-8")
            log = target / "logs/webui-server.log"
            log.parent.mkdir(parents=True)
            log.write_text("launcher log", encoding="utf-8")
            auth = target / "webui-auth-settings.json"
            auth.write_text('{"source":"api"}', encoding="utf-8")
            rename = Path.rename

            def fail_publish(path: Path, destination: Path) -> Path:
                if path.name == "incoming" and destination == target:
                    raise OSError("simulated disk error")
                return rename(path, destination)

            with (
                patch.dict(os.environ, env),
                patch.object(sys, "argv", [str(app), "--prepare"]),
                patch.object(Path, "rename", fail_publish),
                patch("sys.stderr") as stderr,
            ):
                with self.assertRaises(SystemExit) as failed:
                    runpy.run_path(str(app), run_name="__main__")
            self.assertEqual(failed.exception.code, 1)
            self.assertIn("simulated disk error", stderr.write.call_args_list[0].args[0])
            self.assertFalse((target / ".migration").exists())
            self.assertFalse((target / "webui-settings.json").exists())
            self.assertEqual(log.read_text(encoding="utf-8"), "launcher log")
            self.assertEqual(auth.read_text(encoding="utf-8"), '{"source":"api"}')

            result = self._run_windows_portable_prepare(app, env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("existing authentication selection was kept", result.stdout)
            self.assertEqual(log.read_text(encoding="utf-8"), "launcher log")
            self.assertEqual(auth.read_text(encoding="utf-8"), '{"source":"api"}')
            self.assertTrue((target / ".migration/portable-data-copied-v1.json").exists())


if __name__ == "__main__":
    unittest.main()
