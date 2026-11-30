# iLab CONJURE Rust Launcher

This crate is the Windows system tray launcher for iLab CONJURE.

It starts the existing Python WebUI backend without a separate terminal window, opens the default browser at `http://127.0.0.1:8787/`, and provides these tray actions.

- Open WebUI
- Open Settings
- History Library
- Check for Updates
- About iLab CONJURE
- Restart WebUI Service
- Quit

The menu labels follow the WebUI language preference when it exists, otherwise
they fall back to the operating system UI language. The About action shows a
native dialog with the app version, open-source project URL, and an update
check button.

The update checker reads the published signed `latest.json` manifest from the
latest GitHub Release, verifies its Ed25519 signatures with the bundled public
key, and compares the local portable/standard/source version with the manifest
version. For a Windows standard ZIP, Download Update opens the matching ZIP so
you can replace the app files manually. For a portable package, Install Update
starts the bundled updater and exits the current launcher. The updater verifies
the matching ZIP against the signed SHA‑256, replaces package-managed files,
preserves user data, and restarts the launcher. Source checkouts can open the
release page.

The launcher does not replace the Python WebUI backend. It wraps startup,
process lifetime, browser opening, signed update checking, updater handoff, and
user-facing menu actions. Server logs are written to
`output/webui-outputs/webui-server.log` by default.

The source logo is `assets/rabbit-logo.svg`. Windows builds embed
`assets/rabbit-logo.ico` in the launcher executable for File Explorer and the
taskbar. The tray icon is drawn in Rust.

The launcher also exposes `--verify-update-manifest <path>` for the updater
scripts. It parses the manifest and verifies the signature without starting the
WebUI or creating a tray icon.

## Development

```bash
cargo test
cargo run
```

On Windows the binary uses the GUI subsystem, so double-clicking it does not create a console window.
