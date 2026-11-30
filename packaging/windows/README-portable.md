# iLab CONJURE Windows Portable Package

This package is intended for Windows x64 users who want to unzip and run the
WebUI without installing Python separately.

## How to use

1. Extract the zip package into a normal user directory, for example
   `D:\Apps\ilab-gpt-conjure`.
2. If your old portable package contains a `data\` folder, follow the import
   steps under **Upgrading** before starting the WebUI for the first time.
   Otherwise, double-click `Start iLab GPT CONJURE.exe` for the tray launcher
   or `Start WebUI Portable.bat` for the terminal launcher.
3. Open `http://127.0.0.1:8787/` if the browser does not open automatically.
4. Choose `Codex` if this machine has a local Codex / ChatGPT OAuth session, or
   configure an OpenAI-compatible API provider in the WebUI for the recommended
   stable integration path.

The Rust system tray launcher starts the local WebUI server without a separate
terminal window, opens the browser, and keeps a rabbit icon in the Windows
notification area. Its menu can open the WebUI, check published updates, show
project info, restart the service, or quit. It does not contact GitHub
automatically; the check action only runs when you choose it from the menu. It
can start the bundled updater after you confirm an available update. The updater
downloads and verifies the matching zip, replaces package-managed files, and
restarts the tray launcher. User data stays in `%APPDATA%\iLab GPT CONJURE`.
You can also quit the launcher and run `Update WebUI Portable.bat` manually.

## Directory layout

- `Start iLab GPT CONJURE.exe`: system tray launcher with the rabbit icon.
- `Start WebUI Portable.bat`: legacy one-click terminal launcher.
- `Update WebUI Portable.bat`: one-click updater for the latest GitHub Release
  manifest entry matching Windows x64.
- `app/`: iLab CONJURE runtime source, prebuilt static WebUI assets, and
  installed WebUI Python dependencies.
- `python/`: embedded CPython runtime and installed WebUI dependencies.
- User data lives outside the package in `%APPDATA%\iLab GPT CONJURE` (the
  same folder the standard app uses): local settings, gallery files, inputs,
  outputs, queue database, and logs.

Frontend TypeScript/CSS source, source maps, and frontend build metadata are
omitted from this runtime package to reduce its download size. Complete source
and rebuild instructions remain available in the public repository. The
portable startup launcher does not run `npm install` or rebuild frontend assets.

## Security notes

Do not put API keys, OAuth tokens, private prompts, input images, outputs, task
databases, or logs into GitHub issues or public repositories.

OpenAI-compatible API mode is the recommended stable integration path. The
optional Codex / ChatGPT OAuth mode defaults to the Codex Image channel for
personal local workflows only; it can be switched to the Responses compatibility
channel in API settings, but it is not an officially recommended OpenAI API
integration path.

## Upgrading

Choose `Check for Updates` from the system tray launcher. If a newer signed
release manifest is available, confirm `Install Update`; the launcher will hand
off to the bundled updater, quit itself, and let the updater replace package
files and restart the tray app.

You can also quit the system tray launcher, close any WebUI server window, then
double-click `Update WebUI Portable.bat` manually.
The updater reads the published signed `latest.json` manifest, verifies its
Ed25519 signature with the launcher public key, then prints the current version,
latest version, selected release asset, manifest SHA256, and download URL before
making changes. It downloads the latest Windows x64 portable package from
GitHub Releases, verifies the manifest SHA256, replaces only the
package-managed app, launcher, and bundled Python files inside this portable
folder, and preserves user data. A backup of replaced files is saved under
`.backup/`.

If your local PowerShell policy blocks the updater, run it from a trusted local
PowerShell session according to your organization or device policy.

### Importing data from an older portable package

1. Wait for pending work to finish and quit the old tray launcher or WebUI
   terminal. Extract the new package into a separate directory and keep the
   old package and its `data\` folder.
2. Before using the new WebUI, start the new `Start iLab GPT CONJURE.exe`.
   When the folder chooser appears, select the **old** package directory or
   its `data\` folder. An in-place update or a new package with the old
   `data\` already beside `app\` checks that folder automatically. If a
   separate old package is still missing and no chooser appears, close the
   WebUI and use the terminal import in the next step to check the result.
3. To import with the terminal launcher, open Command Prompt in the new package
   directory and pass the old package or data path:

   ```bat
   "Start WebUI Portable.bat" "D:\Apps\ilab-conjure-old"
   ```

4. Read the import result in the launcher. A successful copy goes to
   `%APPDATA%\iLab GPT CONJURE` by default. Keep the old package until you
   have checked your settings, gallery, task history, and opened old output
   images in the new WebUI. Custom storage outside the copied `data\` tree
   stays at its configured path. Keep those directories as well, including
   any that you placed elsewhere inside the old package.

The import can use an empty destination or one with only launcher logs,
update notices, and launcher-created directories. An existing authentication
selection is retained. The import preserves the original package and does not
overwrite a destination that already contains user data, even if its history
is empty. If the launcher reports an occupied destination and you want to open
the old data separately, close the WebUI, choose a new empty data directory,
and launch from Command Prompt with `ILAB_CONJURE_DATA_DIR` set for that session:

```bat
set "ILAB_CONJURE_DATA_DIR=D:\Apps\ilab-conjure-recovered-data"
"Start WebUI Portable.bat" "D:\Apps\ilab-conjure-old"
```

For later launches using this separate directory, set the same variable and
start the launcher without an old folder argument. If an import fails, keep
the old folder, resolve the reported error, and retry the same import.
