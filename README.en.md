> This is the Tran314 fork of [kadevin/ilab-conjure](https://github.com/Tran314/ilab-conjure), with backup restoration security and Windows compatibility fixes. Downloads and signed updates use this fork's independent release channel. Install a complete package manually when switching from an upstream build.

<h1 align="center">iLab CONJURE</h1>

<p align="center">
  <sub>Multi-model AI image generation workbench · GPT Image / Gemini · Gallery, templates, history, and concurrent tasks.</sub>
</p>

<p align="center">
  <a href="https://github.com/Tran314/ilab-conjure/releases"><img alt="release" src="https://img.shields.io/github/v/release/Tran314/ilab-conjure?style=flat-square&logo=github&label=release&color=0EA5E9"></a>
  <a href="https://github.com/Tran314/ilab-conjure/actions/workflows/ci.yml"><img alt="CI status" src="https://github.com/Tran314/ilab-conjure/actions/workflows/ci.yml/badge.svg?branch=main&event=push"></a>
  <a href="https://github.com/Tran314/ilab-conjure/commits/main"><img alt="last commit" src="https://img.shields.io/github/last-commit/Tran314/ilab-conjure?style=flat-square&logo=github&label=last%20commit&color=10B981"></a>
  <a href="https://github.com/Tran314/ilab-conjure/stargazers"><img alt="stars" src="https://img.shields.io/github/stars/Tran314/ilab-conjure?style=flat-square&logo=github&label=stars&color=0284C7"></a>
  <a href="https://github.com/Tran314/ilab-conjure/network/members"><img alt="forks" src="https://img.shields.io/github/forks/Tran314/ilab-conjure?style=flat-square&logo=github&label=forks&color=0369A1"></a>
</p>

<p align="center">
  <img alt="license AGPL-3.0-only" src="https://img.shields.io/badge/license-AGPL--3.0--only-22C55E?style=flat-square">
  <img alt="Python: security-patched release required" src="https://img.shields.io/badge/python-security%20patched-3776AB?style=flat-square&logo=python&logoColor=white">
  <img alt="FastAPI WebUI" src="https://img.shields.io/badge/WebUI-FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white">
  <img alt="CLI" src="https://img.shields.io/badge/CLI-enabled-334155?style=flat-square">
  <img alt="OpenAI-Compatible API" src="https://img.shields.io/badge/OpenAI--Compatible-API-111827?style=flat-square">
  <img alt="Advanced OAuth mode" src="https://img.shields.io/badge/local%20OAuth-advanced%20mode-B45309?style=flat-square">
</p>


<p align="center">
  English · <a href="README.md">中文</a> · <a href="RELEASES.md">Downloads / Releases</a> · <a href="https://ifdian.net/a/ilabconjure">Sponsor</a>
</p>

<p align="center">
  <img src="assets/UI_en.webp" alt="iLab CONJURE WebUI screenshot" width="960" />
</p>

## Overview

iLab CONJURE is a local-first AI image workbench for GPT Image, Gemini, and personal Codex workflows. Generate, edit, and organize images in the WebUI, or automate tasks with the CLI.

Start with an [app package](#app-packages), or [install from source](#install). API mode is recommended for provider integrations. This tool is not intended as a public multi-user service.

## Features

- **Multi-model generation:** Text-to-image, references, and image editing, with configurable providers, remote model names, and concurrency limits.
- **Prompts and assets:** A reusable gallery, recent uploads, image/color/snippet references, prompt templates, and a layered image editor.
- **Output controls:** Size, ratio, quality, count, and format, plus parameter locking and model-supported transparency or web search.
- **Tasks and history:** Concurrent queues, multi-image results, retries, search, favorites, tags, batch management, and ZIP export.
- **Interface and settings:** Compact responsive layouts, light/dark themes, 14 language options, proxies, storage, notifications, and configuration backup.
- **Local tools:** Windows x64 standard and portable packages, a system tray launcher, and a CLI.

<details>
<summary>Models and channels</summary>

GPT Image supports Image 2 and the 2.5/2.6 Flare and Sunburst models with separate remote model bindings. Existing bindings do not upgrade automatically; Codex channels remain on Image 2. Gemini includes Nano Banana Pro, 2.1, 2, and 2 Lite; 2.1 supports 1K/2K/4K, up to 14 reference images, and Google Search.

Responses channels offer a main model, defaulting to `gpt-6-luna`, with `gpt-6.1-terra` among the choices when supported by the provider. Saved choices are preserved; switch older `gpt-5.4-mini` selections manually. Direct Image channels do not use a main model. Fetching a provider's model list only helps fill the form; it neither saves settings nor verifies image generation support.

GPT Image transparency is available for PNG/WebP through native parameters or prompt compatibility, depending on the channel. Results without actual transparency are kept with a notice, without automatic regeneration.

</details>

## Authentication modes

**API mode (recommended):** Configure the provider's Base URL, API key, model name, and API mode in System Settings.

**Codex / ChatGPT OAuth (advanced local mode):** Reuse a local login with Codex Image or Codex Responses. This personal workflow uses internal endpoints, not an officially recommended API integration; availability and account usage rules may change.

Keep credentials, prompts, images, task databases, and logs out of Git. See [SECURITY.md](SECURITY.md) for security boundaries.

## App packages

Find published versions in [Downloads / Releases](RELEASES.md) or the [latest official GitHub release](https://github.com/Tran314/ilab-conjure/releases/latest).

The official packages support Windows 10/11 x64 and include Python, dependencies, and prebuilt frontend assets.

- **Standard ZIP** is recommended for new users. Extract it to a normal user directory and run `iLab GPT CONJURE.exe`. To upgrade, quit the old instance, download the new ZIP, and replace the app files.
- **Portable ZIP** starts with `Start iLab GPT CONJURE.exe`. Confirm an update from the tray or quit the launcher and run `Update WebUI Portable.bat`. The updater verifies the Ed25519 signature and ZIP SHA‑256, preserves user data, and backs up replaced files to `.backup/`.

Both packages use `%APPDATA%\iLab GPT CONJURE` by default. On first launch, the standard package can copy adjacent legacy `data/` after confirmation. The portable package also lets you select an older package folder. Keep the old folder until you have checked your history, images, and settings. [Portable upgrade instructions](packaging/windows/README-portable.md#upgrading)

## Requirements

For source installs only: use **Python 3.11.18, 3.12.16, 3.13.18, 3.14.10, 3.15.2**, or a newer patch on the corresponding branch, and **pip 26.2.2+** for dependency installation. Node.js is only needed for frontend changes; its version is in [`.node-version`](.node-version).

## Install

These commands use a macOS/Linux shell. In Windows PowerShell, replace `python3` with `py -3` (or `python` without the Python Launcher), and `.venv/bin/python` with `.venv\Scripts\python.exe`.

```bash
git clone https://github.com/Tran314/ilab-conjure.git
cd ilab-conjure
python3 codex_image/runtime_security.py
python3 -m venv .venv
.venv/bin/python codex_image/runtime_security.py --installer
.venv/bin/python -m pip install --require-hashes -r requirements-webui.txt
```

If `--installer` reports an outdated pip, upgrade it below, then rerun the installer check and dependency installation commands. Startup checks do not modify global Python or pip; updating packages does not upgrade the interpreter. Older environments also need updated locked dependencies to meet Pillow and certifi security requirements.

<details>
<summary>Upgrade an older pip in the project environment</summary>

Run from the project directory, substituting the Python path above in Windows PowerShell. This downloads a fixed wheel over HTTPS, verifies its SHA-256, and installs only into the project virtual environment. Download or verification failures stop installation; TLS verification stays enabled.

```bash
.venv/bin/python -c "
import hashlib, pathlib, subprocess, sys, tempfile, urllib.request
url = 'https://files.pythonhosted.org/packages/3f/06/3e4420302363fbb71be3c7f35ce042f54bfca330e3e66b3a2e3c4cca579f/pip-26.2.2-py3-none-any.whl'
expected = 'fd7f4dfa8190e014013b9f08f3e973f4e4c26ffd179a204895533a7254813a70'
with tempfile.TemporaryDirectory() as folder:
    wheel = pathlib.Path(folder) / 'pip-26.2.2-py3-none-any.whl'
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != expected:
        sys.exit('SHA256 mismatch; installation stopped')
    wheel.write_bytes(data)
    subprocess.run([sys.executable, str(wheel) + '/pip', 'install', '--no-index', '--no-deps', str(wheel)], check=True)
"
```

</details>

## Start the WebUI

To start from source, open `Start WebUI.bat` on Windows or `Start WebUI.command` on macOS, then visit **http://127.0.0.1:8787/**. You can also start it manually:

```bash
.venv/bin/python -m codex_image.webui.server codex_image.webui.app:app --port 8787 --no-access-log
```

Then open:

```text
http://127.0.0.1:8787/
```

To share the workspace, enable **System Settings → Network → Allow LAN access**,
then restart the WebUI service. Other devices can open the displayed
`http://LAN-IP:port/` address without logging in. Everyone shares tasks, the
gallery, providers, and the queue, including settings changes and deletion.
The setting defaults to off; disabling it also requires a restart. Saving it does
not interrupt running tasks. Use it only on a trusted LAN. Omit `--host` when
starting manually so the setting controls the listener; an explicit
`--host 127.0.0.1` keeps it local. LAN URLs use HTTP, so some browser features that
require a secure context may be unavailable.

## Package builds

`Portable Release` runs after CI passes on a push to `main`. It builds and smoke-tests both Windows x64 ZIPs and their SHA‑256 files. For a tagged release commit, it signs `latest.json` with Ed25519 and publishes the complete asset set after verification. To run it manually for a commit that passed CI, supply `ref` and, when publishing, an existing `release_tag`.

## WebUI usage

1. Select a model and provider; configure API access, networking, and preferences in System Settings.
2. Upload, drag, or paste references, or choose recent uploads and gallery images.
3. Write a prompt, insert references or templates as needed, set output parameters, and start generation.
4. Track tasks on the left and review/download results on the right. Open History Library to search, favorite, tag, or export tasks in bulk.

GPT Image 2.6 adds complexity, extra-high/maximum quality, and SVG/GIF outputs through the Images API. SVG/GIF are generation-only. GIF frame count (2–64) and frame duration (20–2000 ms) live in More options, alongside the calculated total duration; high resolutions lower the frame limit to fit the local decoding budget. SVG batches use one output per request. Image 2.5/2.6 Images API edits support a separate transparent markup layer on the first reference image; markup is sent separately from the original and cannot be combined with a mask.

In compact mode, transparency and compression are under the extra-options icon beside Format. JPEG/WebP compression ranges from 50% to 100%.

Stopping a task interrupts local requests and waiting slots, but the provider may still generate and bill. Generated images and history are retained. Opening History Library in the same tab preserves inputs for your return; after reusing a task, Restore draft can recover the original inputs.

### Batch generation

On the Batch page, choose style and template images. Uploads with identical contents count once per side. You can edit the prompt while the gallery is open. Successful images appear in Preview as the batch runs. The batch banner in History also links to that batch's preview.

Use Cancel tasks in Preview to stop the waiting or running tasks in the current batch, or select tasks in the history sidebar to cancel them. Batch history counts cancellations separately. Retry failed requeues failed combinations. Retry whole batch creates one replacement and keeps the original results.

### Network and downloads

Choose system, direct, or custom HTTP(S) proxy routing. Request timeouts range from 1–30 minutes (default 10), and retry counts from 0–5 (default 2), applying to later tasks after saving. Image-download or DNS retries do not resubmit generation; requests already sent with an uncertain outcome are not automatically replayed.

If Clash/Mihomo Fake-IP DNS prevents downloading a generated image, enable Fake-IP DNS compatibility for image downloads. It is off by default and queries Cloudflare for affected image hostnames only, without changing system or LAN DNS.

### Storage paths and existing data

Storage-path changes require a restart and do not move data. If history appears empty, restore the original paths under Storage & Notifications → Original default folders and restart. Before relocating, back up and quit, then copy the complete input/output directories, including gallery, references, and source data. Do not copy only images or one database, or overwrite existing destination data.

The macOS standard app preserves custom paths. Portable migration rebases only paths inside the old `data/`; external folders stay unchanged. The original path settings are retained in `.migration/webui-settings-before-path-rebase.json`, and original data is not deleted.

### User configuration backup and restore

Under Storage & Notifications → Configuration backup and restore, select chips, gallery, templates, or system settings and export a ZIP. Each backup is a complete snapshot of the selected sections, downloadable for 24 hours after creation. Discarding it or reaching expiry removes the temporary server copy.

You can switch to other settings tabs from backup and restore. After restoring configuration, unsaved network, storage, and provider edits are preserved with a notice.

Restore validates the archive and previews its contents. **Additive restore** keeps existing data, skips duplicates, and creates copies for conflicting resources. **Replacement restore** affects selected sections only, previews deletion/reference impact, and requires another confirmation. Empty backup resource groups cannot replace nonempty local groups; running or queued tasks may also block gallery or settings replacement.

API keys are excluded by default; explicitly including them produces an **unencrypted** ZIP. OAuth sessions are never backed up. Local template thumbnails are included, external images remain URLs, and missing assets or invalid paths are skipped with warnings. Restored storage paths require a restart. Use History Library's separate task backup for generated tasks and historical images.

## Public gallery

Save uploaded or generated images as reusable references, with categories, names, usage notes, replacement, and drag sorting. Select images in the gallery or search with `@`. Assets stay local; deleting an item may leave missing references in older tasks.

## Prompt chips

| Type | Purpose |
| --- | --- |
| `@` | Search current references and the gallery to insert an image mention; gallery images are also attached as references. |
| `#` | Insert a hexadecimal color such as `#FF6600`. |
| `~` / `～` | Insert a saved prompt snippet, expanded to its full text when submitted. |

Use arrow keys to select, Enter to confirm, and Esc to close. Selected text can be saved as a snippet, then viewed, edited, or expanded for reuse.

Image mentions resolve to actual reference order and are deduplicated; pasted plain `@Image 1` text does not bind an image. Removing an upload mention keeps the image; removing the last gallery mention detaches that gallery reference. Removing a reference image also removes its mentions; Restore inputs can recover them. Missing references must be reselected or removed. Templates turn upload mentions into placeholders such as `{{Image 1}}`.

## Prompt templates

Open Manage Prompt Templates to save and reuse longer prompts, with categories, favorites, thumbnails, and import/export. Insert adds visible prompt text; Replace overwrites it. Templates never inject hidden prompts and are stored by default in `output/webui-prompt-templates.json`.

## CLI

```bash
.venv/bin/python -m codex_image generate --prompt "A clean product photo of a ceramic mug" --out output/mug.png
```

References, editing, masks, and dry runs are supported; see `--help` for all options.

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md) for development and checks, [RELEASES.md](RELEASES.md) for packaging and releases, and [dependency security notes](docs/dependency-security.md) for runtime baselines. After TypeScript or CSS changes, regenerate and include the assets under `codex_image/webui/static/`.

## License

Licensed under [GNU AGPLv3](LICENSE). Modified versions offered over a network must provide corresponding source under the license. This covers code, not rights to the project name, logo, assets, credentials, user content, or third-party model/API services.

## Support the Project

If iLab CONJURE is useful to you, you can [sponsor the project on Afdian](https://ifdian.net/a/ilabconjure) with an amount of your choice to support ongoing development, maintenance, and bug fixes. Sponsorship is voluntary and does not include generation credits, exclusive paid features, or one-to-one technical support.

## Contact And Custom Work

Connect on WeChat to discuss AI coding and image workflows, or custom local tools, business websites, and agent apps. Mention `iLab CONJURE` or `custom development` when adding the contact.

<p align="center">
  <img src="assets/wechat-qr.jpg" alt="iLab WeChat QR Code" width="240" />
</p>
