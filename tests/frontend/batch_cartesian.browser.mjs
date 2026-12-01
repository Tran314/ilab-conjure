import assert from 'node:assert/strict';
import { join } from 'node:path';

async function readJson(response) {
  if (!response.ok()) throw new Error(`${response.status()} ${await response.text()}`);
  return response.json();
}

function waitForText(page, selector, text) {
  return page.waitForFunction(([target, expected]) => document.querySelector(target)?.textContent.includes(expected), [selector, text]);
}

async function assertFocused(locator) {
  assert.equal(await locator.evaluate(element => element === document.activeElement), true);
}

async function submit(page, trigger) {
  const response = page.waitForResponse(url => new URL(url.url()).pathname === '/api/batch-generate' && url.request().method() === 'POST');
  await trigger.click();
  return readJson(await response);
}

async function checkBatchResultNavigation(page, origin) {
  const { batch_id } = await readJson(await page.request.post(`${origin}/fixture/batch-preview`));
  const batchUrl = `${origin}/api/batch/${batch_id}`;
  const batch = await readJson(await page.request.get(batchUrl));
  const [late, multiple] = batch.tasks;
  const urls = batch.tasks.flatMap(task => task.output_urls || []);
  assert.equal(urls.length, 54);
  assert.equal(multiple.output_urls.length, 2);
  const sidebar = await readJson(await page.request.get(`${origin}/api/tasks/sidebar?limit=50`));
  assert.equal(sidebar.tasks.some(task => task.task_id === late.task_id), false);

  let publishLastOutput = false;
  await page.route(batchUrl, route => publishLastOutput ? route.continue() : route.fulfill({ json: {
    ...batch, status: 'running', running: 1, completed: batch.completed - 1,
    tasks: [{ task_id: late.task_id, status: 'running' }, ...batch.tasks.slice(1)],
  } }));
  await page.setViewportSize({ width: 1200, height: 1000 });
  await page.goto(`${origin}/batch?batch_id=${batch_id}`);
  const preview = page.locator('#batchResultsGrid .batch-result-preview');
  const image = preview.locator('img');
  const nav = '.batch-result-navigation';
  const next = page.locator('[data-batch-result-next]');
  const previous = page.locator('[data-batch-result-previous]');
  const dialog = page.getByRole('dialog', { name: 'Image preview' });
  await waitForText(page, nav, '1 / 53');
  assert.equal(await page.locator('#batchResultsGrid img').count(), 1);
  await preview.press('ArrowRight');
  const selected = multiple.output_urls[1];
  assert.equal(await image.getAttribute('src'), selected);
  publishLastOutput = true;
  await waitForText(page, nav, '3 / 54');
  assert.equal(await image.getAttribute('src'), selected);
  await assertFocused(preview);

  await preview.press('Enter');
  await dialog.waitFor();
  await page.keyboard.press('ArrowLeft');
  await waitForText(page, '[data-history-lightbox-counter]', '2 / 54');
  await page.keyboard.press('Escape');
  await dialog.waitFor({ state: 'hidden' });
  await assertFocused(preview);
  assert.equal(await image.getAttribute('src'), multiple.output_urls[0]);

  await previous.press('Enter');
  const visited = [await image.getAttribute('src')];
  for (let index = 1; index < urls.length; index++) {
    await next.press('Enter');
    visited.push(await image.getAttribute('src'));
  }
  assert.deepEqual(visited, urls);
  assert.equal(await next.getAttribute('aria-disabled'), 'true');
  const download = page.locator('#batchResultsGrid [data-download-output-url]');
  assert.equal(await download.getAttribute('href'), urls.at(-1));
  const saved = page.waitForEvent('download');
  await download.press('Enter');
  assert.match((await saved).suggestedFilename(), /\.png$/);
  await page.locator('#batchResultsRefreshButton').click();
  await page.reload();
  await waitForText(page, nav, '54 / 54');
  assert.equal(await image.getAttribute('src'), urls.at(-1));
  const last = batch.tasks.at(-2);
  const runtime = `[data-task-runtime-id="${last.task_id}"]`;
  await waitForText(page, runtime, 'Duration 00:15');
  const fits = element => element.scrollWidth <= element.clientWidth;
  assert.equal(await page.locator(runtime).evaluate(fits), true);

  const main = await page.context().newPage();
  await main.goto(origin);
  await waitForText(main, runtime, 'Duration 00:15');
  assert.equal(await main.locator(runtime).evaluate(fits), true);
  await main.locator(`.task-card[data-task-id="${last.task_id}"]`).click();
  const original = main.locator('#previewGrid img[data-lightbox-url]');
  await original.waitFor();
  await original.click();
  await main.getByRole('dialog', { name: 'Image preview' }).waitFor();
  await main.keyboard.press('Escape');
  await main.getByRole('dialog', { name: 'Image preview' }).waitFor({ state: 'hidden' });
  if (process.env.QA_SCREENSHOT_DIR) {
    await main.screenshot({ path: join(process.env.QA_SCREENSHOT_DIR, 'ilab-main-result.png') });
    await page.locator(runtime).scrollIntoViewIfNeeded();
    await page.screenshot({ path: join(process.env.QA_SCREENSHOT_DIR, 'ilab-batch-result.png') });
  }
  await main.close();

  await page.setViewportSize({ width: 390, height: 900 });
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await next.press('Enter');
  assert.equal(await image.getAttribute('src'), urls.at(-1));
  assert.equal((await page.request.delete(`${origin}/api/tasks/${last.task_id}`)).status(), 200);
  await page.locator('#batchResultsRefreshButton').click();
  await waitForText(page, nav, '53 / 53');
  assert.equal(await image.getAttribute('src'), urls.at(-2));
  const taskIds = batch.tasks.map(task => task.task_id).filter(taskId => taskId !== last.task_id);
  const deleted = await page.request.post(`${origin}/api/tasks/delete-batch`, { data: { task_ids: taskIds } }).then(readJson);
  assert.deepEqual(deleted.deleted, taskIds);
  assert.equal((await page.request.get(batchUrl)).status(), 404);
  const refresh = page.waitForResponse(response => response.url() === batchUrl && response.status() === 404);
  await page.locator('#batchResultsRefreshButton').click();
  await refresh;
  await waitForText(page, '#batchResultsGrid .empty-preview', 'Your generated images will appear here');
  await page.locator('#batchResultsGrid .empty-preview').waitFor();
  await preview.waitFor({ state: 'hidden' });
  await page.locator('#batchHistoryLink').waitFor({ state: 'hidden' });
}

export async function runBatchCartesian(page, origin) {
  page.setDefaultTimeout(10000);
  await page.setViewportSize({ width: 1200, height: 1000 });
  await page.goto(`${origin}/batch`);
  const pngs = await page.evaluate(() => Array.from({ length: 10 }, (_, i) => {
    const canvas = document.createElement('canvas');
    canvas.width = 32;
    canvas.height = 24;
    const context = canvas.getContext('2d');
    context.fillStyle = `rgb(${i * 24}, 80, 200)`;
    context.fillRect(0, 0, 32, 24);
    return canvas.toDataURL('image/png').split(',')[1];
  }));
  const files = pngs.map((png, index) => ({ name: `synthetic-${index}.png`, mimeType: 'image/png', buffer: Buffer.from(png, 'base64') }));
  const duplicate = { ...files[0], name: 'same-content-different-name.png' };
  const failStyle = await (await page.request.get(`${origin}/mock/assets/fixture.png`)).body();
  const gallery = async (name, category, buffer) => {
    const response = await page.request.post(`${origin}/api/gallery`, {
      multipart: { name, category, image: { name: `${name}.png`, mimeType: 'image/png', buffer } },
    });
    return (await readJson(response)).item;
  };
  const rejectedStyle = await gallery('Reject this style', 'product', failStyle);
  const galleryTemplate = await gallery('Template art', 'portrait', files[9].buffer);
  await page.reload();
  const style = page.locator('#batchStyleUploader');
  const template = page.locator('#batchTemplateUploader');
  const styleTrigger = style.locator('[data-uploader-gallery]');
  const templateTrigger = template.locator('[data-uploader-gallery]');
  const styleGallery = page.locator('#batchStyleUploaderGallery');
  const templateGallery = page.locator('#batchTemplateUploaderGallery');
  const prompt = page.locator('#batchPromptInput');
  const generate = page.locator('#batchSubmitButton');
  const previews = page.locator('#batchResultsGrid .batch-result-preview');
  const batchLink = page.locator('#batchHistoryLink');
  const editCalls = async () => {
    const { requests } = await readJson(await page.request.get(`${origin}/fixture/requests`));
    return requests.filter(request => request.path.endsWith('/images/edits'));
  };

  await style.locator('input[type=file]').setInputFiles([files[0], duplicate, files[1]]);
  await waitForText(page, '#batchStyleCount', '2');
  const secondThumb = style.getByRole('button', { name: 'Open preview · synthetic-1.png' });
  await secondThumb.press('Enter');
  await page.getByRole('dialog', { name: 'Image preview' }).waitFor();
  await page.keyboard.press('Escape');
  await assertFocused(secondThumb);
  await style.getByRole('button', { name: 'Remove image · synthetic-1.png' }).click();
  await waitForText(page, '#batchStyleCount', '1');
  assert.equal(await style.locator('.thumb').count(), 1);

  await templateTrigger.press('Enter');
  await assertFocused(templateGallery.locator('[data-uploader-drawer-close]'));
  const category = templateGallery.locator('[data-uploader-category="portrait"]');
  await category.press('Enter');
  assert.equal(await category.getAttribute('aria-pressed'), 'true');
  await assertFocused(category);
  const group = templateGallery.locator('.image-uploader-drawer-group-button');
  await group.press('Space');
  await assertFocused(group);
  const templateCard = templateGallery.getByRole('button', { name: 'Template art', exact: true });
  assert.equal(await templateCard.getAttribute('aria-pressed'), 'true');
  await prompt.click();
  await prompt.fill('[fixture:batch] browser batch');
  await templateGallery.waitFor();
  await assertFocused(prompt);
  await styleTrigger.press('Enter');
  await templateGallery.waitFor({ state: 'hidden' });
  const product = styleGallery.locator('[data-uploader-category="product"]');
  await product.press('Space');
  await assertFocused(product);
  const rejectedCard = styleGallery.getByRole('button', { name: 'Reject this style', exact: true });
  await rejectedCard.press('Space');
  assert.equal(await rejectedCard.getAttribute('aria-pressed'), 'true');
  await assertFocused(rejectedCard);
  await rejectedCard.press('Space');
  assert.equal(await rejectedCard.getAttribute('aria-pressed'), 'false');
  await rejectedCard.press('Space');
  await page.keyboard.press('Escape');
  await assertFocused(styleTrigger);
  assert.deepEqual(await editCalls(), []);
  await waitForText(page, '#batchRatioPreview', '2 × 1 = 2 tasks');
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), '1200px page should fit');
  assert.ok(await page.locator('#orientationGroup').evaluate(control => control.scrollWidth <= control.clientWidth));
  const gpt = page.locator('#modelFamilyOptions .active');
  assert.notEqual(await gpt.evaluate(element => getComputedStyle(element).color), 'rgb(255, 255, 255)');

  const original = await submit(page, generate);
  assert.equal(original.total, 2);
  assert.deepEqual(original.tasks.map(task => task.reference_image_order.map(ref => ref.kind)), [['asset', 'gallery'], ['gallery', 'gallery']]);
  assert.equal(original.tasks[1].reference_image_order[0].id, rejectedStyle.id);
  assert.equal(original.tasks[0].reference_image_order[1].id, galleryTemplate.id);
  const runningTimer = `[data-task-running-timer-id="${original.tasks[1].task_id}"] [data-preview-elapsed]`;
  const running = page.locator(runningTimer);
  await running.waitFor();
  const elapsed = await running.getAttribute('aria-label');
  await page.waitForFunction(([selector, start]) => {
    const current = document.querySelector(selector)?.getAttribute('aria-label');
    return current && current !== start;
  }, [runningTimer, elapsed]);
  await page.waitForFunction(() => document.querySelector('#batchResultsGrid img')?.naturalWidth > 0
    && document.querySelector('#batchResultsStatus')?.textContent.includes('Running'));
  await waitForText(page, '#batchProgressAnnouncement', 'Running');
  await waitForText(page, '#batchResultsStatus', '1/2 failures');
  await running.waitFor({ state: 'hidden' });
  assert.equal(await previews.count(), 1);
  assert.ok((await page.request.get(`${origin}${await previews.first().getAttribute('data-lightbox-url')}`)).ok());
  await previews.first().press('Enter');
  await page.getByRole('dialog', { name: 'Image preview' }).waitFor();
  await page.keyboard.press('Escape');
  await assertFocused(previews.first());

  const completedCard = page.locator(`[data-task-id="${original.tasks[0].task_id}"]`);
  const failedCard = page.locator(`[data-task-id="${original.tasks[1].task_id}"]`);
  await completedCard.waitFor();
  const search = page.locator('#taskSearch');
  await search.click();
  await search.pressSequentially('no-match-for-this-batch');
  await completedCard.waitFor({ state: 'hidden' });
  assert.equal(await previews.count(), 1);
  await page.locator('#taskSearchClearButton').click();
  await page.locator('#taskFilterButton').click();
  await page.locator('#taskStatusFilter').selectOption('failed');
  await failedCard.waitFor();
  await completedCard.waitFor({ state: 'hidden' });
  await page.locator('#taskFilterClearButton').click();
  await page.keyboard.press('Escape');
  const today = page.locator('[data-task-group-toggle-key="today"]').first();
  await completedCard.waitFor();
  await today.press('Enter');
  await completedCard.waitFor({ state: 'hidden' });
  await today.press('Enter');
  await completedCard.waitFor();
  await completedCard.press('Enter');
  await page.waitForURL(`**/history?anchor_task_id=${original.tasks[0].task_id}&batch_id=${original.batch_id}`);
  await page.goBack();
  await previews.first().waitFor();
  await page.locator('#batchResultsRefreshButton').click();
  await previews.first().waitFor();
  await page.reload();
  await previews.first().waitFor();
  await failedCard.press('Enter');
  await page.waitForURL(`**/history?anchor_task_id=${original.tasks[1].task_id}&batch_id=${original.batch_id}`);
  await page.locator('.history-batch-badge').first().waitFor();
  assert.deepEqual((await page.locator('.history-batch-badge').allTextContents()).sort(), ['Batch 1/2', 'Batch 2/2']);

  const whole = page.locator('[data-history-batch-retry-group]');
  const failed = page.locator('[data-history-batch-retry]');
  const retryPath = `${origin}/api/batch/${original.batch_id}/retry-batch`;
  let rejectedRequests = 0;
  let releaseFailure;
  const delayFailure = new Promise(resolve => { releaseFailure = resolve; });
  await page.route(retryPath, async route => {
    rejectedRequests += 1;
    await delayFailure;
    await route.fulfill({ status: 500, contentType: 'text/plain', body: 'Controlled error' });
  });
  try {
    await whole.dblclick();
    await waitForText(page, '.history-batch-progress-feedback', 'Retrying');
    assert.ok(await whole.isDisabled());
    assert.ok(await failed.isDisabled());
    assert.equal(rejectedRequests, 1);
  } finally {
    releaseFailure();
  }
  await waitForText(page, '.history-batch-progress-feedback', 'HTTP 500');
  assert.ok(await whole.isEnabled());
  await page.unroute(retryPath);

  const failedResponse = page.waitForResponse(response => response.url().endsWith('/retry-failed'));
  await failed.click();
  assert.deepEqual((await readJson(await failedResponse)).retried_task_ids, [original.tasks[1].task_id]);
  await waitForText(page, '.history-batch-progress-value', 'Batch progress 1/2 (0 failed)');
  await whole.waitFor();
  const wholeResponse = page.waitForResponse(response => response.url() === retryPath);
  const [retry1, retry2, uiRetry] = await Promise.all([
    page.request.post(retryPath).then(readJson),
    page.request.post(retryPath).then(readJson),
    whole.click().then(async () => (await wholeResponse).status()),
  ]);
  assert.equal(retry1.batch_id, retry2.batch_id);
  assert.equal(uiRetry, 200);
  assert.notEqual(retry1.batch_id, original.batch_id);
  assert.equal(retry1.total, 2);
  await page.waitForURL(`**/history?batch_id=${retry1.batch_id}`);
  await waitForText(page, '.history-batch-progress-value', '1/2 failures');
  assert.equal((await editCalls()).length, 5, 'two original, one failed-only, two replacement requests');
  const oldStatus = await readJson(await page.request.get(`${origin}/api/batch/${original.batch_id}`));
  assert.equal(oldStatus.superseded_by, retry1.batch_id);
  assert.ok(oldStatus.tasks[0].output_urls.length);
  await page.goto(`${origin}/history?batch_id=${original.batch_id}`);
  await page.locator('[data-history-batch-preview]').click();
  await page.waitForURL(`**/batch?batch_id=${original.batch_id}`);
  await previews.first().waitFor();
  const fresh = await page.context().newPage();
  await fresh.goto(`${origin}/batch`);
  await fresh.locator('#batchResultsGrid img').waitFor();
  assert.equal(await fresh.locator('#batchHistoryLink').getAttribute('href'), `/history?batch_id=${retry1.batch_id}`);
  await fresh.close();

  await page.setViewportSize({ width: 390, height: 900 });
  await style.locator('input[type=file]').setInputFiles([...files.slice(0, 5), duplicate]);
  await template.locator('input[type=file]').setInputFiles(files.slice(5));
  await waitForText(page, '#batchRatioPreview', '5 × 5 = 25 tasks');
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), '390px page should fit');
  await prompt.fill('[fixture:slow] browser cancellation');
  await generate.click();
  const confirm = page.getByRole('dialog', { name: 'Confirm batch generation' });
  const cancel = confirm.locator('[data-confirm-popover-cancel]');
  await cancel.waitFor();
  await assertFocused(cancel);
  assert.match(await confirm.evaluate(element => document.getElementById(element.getAttribute('aria-describedby')).textContent), /25 generation tasks/);
  await page.keyboard.press('Escape');
  await assertFocused(generate);
  assert.equal((await editCalls()).length, 5);
  await generate.click();
  const active = await submit(page, confirm.locator('[data-confirm-popover-confirm]'));
  assert.equal(active.total, 25);
  const cancelTasks = page.locator('#batchCancelTasksButton');
  await cancelTasks.click();
  assert.equal(await page.locator('#batchManageButton').getAttribute('aria-pressed'), 'true');
  assert.equal(await page.locator('#batchSelectedCount').textContent(), '25 selected');
  const cancellationConfirm = page.locator('.confirm-popover:not(.hidden) [data-confirm-popover-confirm]');
  await page.locator('#batchCancelSelectedButton').press('Enter');
  await cancellationConfirm.waitFor();
  await page.keyboard.press('Escape');
  await cancellationConfirm.waitFor({ state: 'hidden' });
  const cancelCurrent = page.locator('#batchCancelCurrentButton');
  await cancelCurrent.waitFor();
  await cancelCurrent.press('Enter');
  await cancellationConfirm.waitFor();
  await cancellationConfirm.press('Enter');
  await waitForText(page, '#batchResultsStatus', '25 cancelled');
  const cancelledStatus = await readJson(await page.request.get(`${origin}/api/batch/${active.batch_id}`));
  assert.equal(cancelledStatus.status, 'cancelled');
  assert.deepEqual(cancelledStatus.retryable_failed_tasks, []);
  const [archivable, deletable] = active.tasks;
  const manage = page.locator('#batchManageButton');
  await manage.click();
  await page.locator(`[data-batch-select-task-id="${archivable.task_id}"]`).click();
  await page.locator('#batchArchiveButton').click();
  await page.locator('#batchManageButton[aria-pressed="false"]').waitFor();
  await page.locator(`[data-task-id="${archivable.task_id}"]`).waitFor({ state: 'hidden' });
  const archived = await page.request.get(`${origin}/api/tasks/${archivable.task_id}`).then(readJson);
  assert.ok(archived.task.archived_at);
  const deletableCard = page.locator(`.task-card[data-task-id="${deletable.task_id}"]`);
  // A cancelled batch summary can arrive while its worker is still releasing queue slots.
  await page.locator(`.task-card[data-task-id="${deletable.task_id}"]:not(.queue-running):not(.queue-waiting)`).waitFor();
  await manage.click();
  await deletableCard.getByRole('checkbox').click();
  await page.locator('#batchDeleteButton').click();
  const deleteConfirm = page.getByRole('dialog', { name: 'Delete 1 chats?' });
  await deleteConfirm.getByRole('button', { name: 'Delete', exact: true }).press('Enter');
  await deletableCard.waitFor({ state: 'hidden' });
  assert.equal((await page.request.get(`${origin}/api/tasks/${deletable.task_id}`)).status(), 404);
  await batchLink.click();
  await waitForText(page, '.history-batch-progress-value', '24 cancelled');
  assert.equal(await failed.isVisible(), false);
  assert.equal(await whole.isVisible(), false);
  await checkBatchResultNavigation(page, origin);
}
