// i18n key-parity guard (B5.4): every locale dictionary must expose the same
// key set. Drift (keys present in some locales but not others) is pinned in
// codex_image/webui/frontend/src/i18n/parity-baseline.json as a maximum:
// entries may shrink as translations land, but no new drifted key or locale
// may appear. A drifted key not in the baseline fails the build.
import { readFileSync, readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const I18N = join(dirname(fileURLToPath(import.meta.url)), "..", "codex_image", "webui", "frontend", "src", "i18n");

// Extract the keys of the exported dictionary object literal. The parser
// scans the `export const X ... = { ... }` body with brace-depth tracking and
// collects depth-1 string literals followed by a colon, so escaped quotes in
// values cannot masquerade as keys.
function keysOf(file) {
  const text = readFileSync(join(I18N, file), "utf8");
  const match = /export const \w+[^=]*=\s*\{/.exec(text);
  if (!match) throw new Error(`${file}: no exported dictionary object found`);
  const keys = [];
  let depth = 1;
  let scan = match.index + match[0].length;
  let inString = false;
  let quote = "";
  let content = "";
  while (scan < text.length && depth > 0) {
    const c = text[scan];
    if (inString) {
      if (c === "\\") {
        scan += 1;
        content += c + (text[scan] ?? "");
      } else if (c === quote) {
        inString = false;
        let p = scan + 1;
        while (p < text.length && text[p] === " ") p += 1;
        if (depth === 1 && text[p] === ":") keys.push(content);
        content = "";
      } else {
        content += c;
      }
    } else if (c === '"' || c === "'" || c === "`") {
      inString = true;
      quote = c;
      content = "";
    } else if (c === "{") {
      depth += 1;
    } else if (c === "}") {
      depth -= 1;
    }
    scan += 1;
  }
  return new Set(keys);
}

const localeFiles = readdirSync(I18N)
  .filter((name) => name.endsWith(".ts") && !["types.ts", "dictionaries.ts"].includes(name));
if (localeFiles.length < 2) {
  console.error(`check-webui-i18n-parity: expected multiple locale files, found ${localeFiles.length}`);
  process.exit(1);
}

const sets = new Map();
for (const file of localeFiles.sort()) {
  sets.set(file.replace(/\.ts$/, ""), keysOf(file));
}

const union = new Set();
for (const keys of sets.values()) for (const key of keys) union.add(key);

// key -> sorted list of locales missing it
const drift = new Map();
for (const key of [...union].sort()) {
  const missing = [...sets.keys()].filter((locale) => !sets.get(locale).has(key));
  if (missing.length > 0) drift.set(key, missing);
}

const baseline = JSON.parse(readFileSync(join(I18N, "parity-baseline.json"), "utf8"));

const failures = [];
for (const [key, missing] of drift) {
  const pinned = (baseline[key] ?? []).slice().sort();
  const actual = missing.slice().sort();
  const unexpectedLocales = actual.filter((locale) => !pinned.includes(locale));
  if (pinned.length === 0) {
    failures.push(`"${key}" missing in [${actual.join(", ")}] — not pinned in parity-baseline.json`);
  } else if (unexpectedLocales.length > 0) {
    failures.push(`"${key}" missing in [${unexpectedLocales.join(", ")}] beyond the pinned baseline`);
  }
}

// Duplicate keys inside one locale would silently shadow each other.
for (const file of localeFiles.sort()) {
  const text = readFileSync(join(I18N, file), "utf8");
  const seen = new Set();
  for (const m of text.matchAll(/^\s*"([^"]+)"\s*:/gm)) {
    if (seen.has(m[1])) failures.push(`${file}: duplicate key "${m[1]}"`);
    seen.add(m[1]);
  }
}

if (failures.length > 0) {
  console.error("check-webui-i18n-parity: locale key drift detected:");
  for (const failure of failures) console.error(`  ${failure}`);
  process.exit(1);
}

const driftedCount = drift.size;
console.log(
  `check-webui-i18n-parity: ${sets.size} locales, ${union.size} union keys` +
    (driftedCount > 0 ? `, ${driftedCount} key(s) pinned as baseline drift` : ", no drift"),
);
