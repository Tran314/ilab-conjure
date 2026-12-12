import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync } from 'node:fs';

const root = new URL('../codex_image/webui/static/', import.meta.url);
const read = (name) => readFileSync(new URL(name, root));
const digest = (data) => createHash('sha256').update(data).digest('hex');
const assets = ['app.js', 'batch.js', 'history.js', 'pwa.js', 'styles.css'];
const revisions = new Map(assets.map((name) => [name, digest(read(name))]));
const assetUrl = /\/static\/(app\.js|batch\.js|history\.js|pwa\.js|styles\.css)\?v=[\w.-]+/g;
const versionAssets = (source) => source.replace(assetUrl, (_, name) => `/static/${name}?v=${revisions.get(name)}`);

function update(name, next) {
  const file = new URL(name, root);
  if (read(name).toString('utf8') !== next) writeFileSync(file, next);
}

const pages = ['index.html', 'history.html', 'batch.html'];
for (const page of pages) update(page, versionAssets(read(page).toString('utf8')));

const workerFile = 'service-worker.js';
const worker = versionAssets(read(workerFile).toString('utf8'));
const cacheName = /^const CACHE_NAME = "ilab-conjure-shell-[\w.-]+";/m;
const shellUrls = JSON.parse(worker.match(/const APP_SHELL_URLS = (\[[\s\S]*?\]);/)[1]);
const shell = createHash('sha256').update(worker.replace(cacheName, ''));
for (const url of shellUrls) {
  const route = url.split('?')[0];
  const name = route.startsWith('/static/') ? route.slice('/static/'.length)
    : route === '/' ? 'index.html' : route === '/history' ? 'history.html' : route.slice(1);
  shell.update(digest(read(name)));
}
update(workerFile, worker.replace(cacheName, `const CACHE_NAME = "ilab-conjure-shell-${shell.digest('hex')}";`));
