import { translate } from "./i18n";

export function createPreviewOutputCard(key: string, onImageLoad?: () => void): HTMLElement {
  const card = document.createElement("div");
  card.className = "preview-card";
  card.dataset.previewCardKey = key;
  const featuredLabel = translate("preview.featured");
  const addFeaturedLabel = translate("preview.addFeatured");
  const addReferenceLabel = translate("preview.addReference");
  const stageLabel = translate("preview.stage");
  const stageReferenceLabel = translate("preview.stageReference");
  const promptLabel = translate("preview.prompt");
  const downloadLabel = translate("preview.download");
  const downloadImageLabel = translate("preview.downloadImage");
  card.innerHTML = `
    <span class="preview-index hidden"></span>
    <span class="output-transparency-status hidden"></span>
    <button type="button" class="preview-select-button" data-preview-select-output-index="" aria-pressed="false" aria-label="${addFeaturedLabel}" title="${addFeaturedLabel}" data-i18n-attr="aria-label:preview.addFeatured;title:preview.addFeatured" hidden disabled>
      <svg class="preview-select-icon" data-ui-icon="check-circle" width="16" height="16" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><use href="/static/icons/ui.svg?v=1#check-circle"/></svg>
      <span class="preview-select-label" data-preview-select-label data-i18n="preview.featured">${featuredLabel}</span>
    </button>
    <img alt="" data-lightbox-url="">
    <div class="preview-overlay">
       <div class="prompt-action-row">
         <button type="button" class="add-to-input-btn" data-add-input-url="" aria-label="${addReferenceLabel}" data-i18n="preview.addReference" data-i18n-attr="aria-label:preview.addReference">${addReferenceLabel}</button>
         <button type="button" class="collect-input-btn" data-collect-input-url="" data-collect-output-index="" data-collect-output-name="" aria-label="${stageReferenceLabel}" title="${stageReferenceLabel}" data-i18n="preview.stage" data-i18n-attr="aria-label:preview.stageReference;title:preview.stageReference">${stageLabel}</button>
         <button type="button" class="prompt-popover-button" data-prompt-popover-index="" data-i18n="preview.prompt">${promptLabel}</button>
         <a class="preview-download-link" href="#" download="" data-download-output-url="" title="${downloadImageLabel}" aria-label="${downloadImageLabel}" data-i18n="preview.download" data-i18n-attr="aria-label:preview.downloadImage;title:preview.downloadImage">${downloadLabel}</a>
       </div>
    </div>
  `;
  if (onImageLoad) card.querySelector("img")?.addEventListener("load", onImageLoad);
  return card;
}

export function updatePreviewOutputActions(card: HTMLElement, url: string, name: string, index: number): void {
  const addButton = card.querySelector<HTMLElement>("[data-add-input-url]");
  const collectButton = card.querySelector<HTMLElement>("[data-collect-input-url]");
  const downloadLink = card.querySelector<HTMLAnchorElement>("[data-download-output-url]");
  if (addButton) addButton.dataset.addInputUrl = url;
  if (collectButton) {
    collectButton.dataset.collectInputUrl = url;
    collectButton.dataset.collectOutputIndex = String(index);
    collectButton.dataset.collectOutputName = name;
  }
  if (downloadLink) {
    downloadLink.href = url;
    downloadLink.download = name;
    downloadLink.dataset.downloadOutputUrl = url;
  }
}

export function outputFilenameFromUrl(url: unknown): string {
  try {
    const parsed = new URL(String(url || ""), window.location.origin);
    const parts = parsed.pathname.split("/").filter(Boolean);
    return decodeURIComponent(parts[parts.length - 1] || "");
  } catch {
    const clean = (String(url || "").split("?")[0] || "").split("#")[0] || "";
    const parts = clean.split("/").filter(Boolean);
    try {
      return decodeURIComponent(parts[parts.length - 1] || "");
    } catch {
      return parts[parts.length - 1] || "";
    }
  }
}

export function safeDownloadStem(value: unknown): string {
  return String(value || "image").replace(/[^\w.-]+/g, "-") || "image";
}
