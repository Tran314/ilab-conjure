// Reusable gallery image multi-select picker: one instance per pane.
// Renders category tabs + a scrollable grid of gallery cards plus selected
// chips, driven entirely by caller-supplied callbacks. The single-task
// quick gallery / gallery drawer keep their own single-purpose renderers;
// this component is the shared multi-select form of the same gallery data
// (state.galleryItems / state.galleryCategories) and category labels.
import { escapeHtml } from "./webui-utils";
import { translate } from "./i18n";

export interface GalleryPickerCategory {
  id: string;
  name: string;
}

export interface GalleryPickerItem {
  id: string;
  name: string;
  image_url?: string;
  category?: string;
}

export interface GalleryPickerOptions {
  root: HTMLElement;
  categories: () => GalleryPickerCategory[];
  items: (category: string) => GalleryPickerItem[];
  selectedIds: () => string[];
  onToggle: (itemId: string) => void;
  categoryLabel: (categoryId: string) => string;
  emptyLabel?: () => string;
}

export interface GalleryPickerHandle {
  render(): void;
  activeCategory(): string;
}

function cssEscape(value: string): string {
  if (window.CSS?.escape) return window.CSS.escape(value);
  return value.replace(/["\\]/g, "\\$&");
}

export function createGalleryPicker(options: GalleryPickerOptions): GalleryPickerHandle {
  let activeCategory = "";
  let scrollTop = 0;

  function resolvedCategory(): string {
    const categories = options.categories();
    if (!categories.length) return "";
    if (categories.some((category) => category.id === activeCategory)) return activeCategory;
    return categories[0]?.id ?? "";
  }

  function chipHtml(item: GalleryPickerItem | undefined, id: string): string {
    const name = item?.name || id;
    const imageUrl = item?.image_url || "";
    return `
      <span class="gallery-picker-chip" data-picker-chip="${escapeHtml(id)}">
        ${imageUrl ? `<img src="${escapeHtml(imageUrl)}" alt="">` : ""}
        <span class="gallery-picker-chip-name">${escapeHtml(name)}</span>
        <button class="gallery-picker-chip-remove" type="button" data-picker-remove="${escapeHtml(id)}" aria-label="${escapeHtml(translate("action.clear"))}">×</button>
      </span>
    `;
  }

  function cardHtml(item: GalleryPickerItem, selected: boolean): string {
    return `
      <button class="gallery-picker-card${selected ? " selected" : ""}" type="button"
        data-picker-pick="${escapeHtml(item.id)}"
        aria-pressed="${selected ? "true" : "false"}"
        title="${escapeHtml(item.name || "")}">
        <img src="${escapeHtml(item.image_url || "")}" alt="${escapeHtml(item.name || "")}" loading="lazy" decoding="async" draggable="false">
        <span class="gallery-picker-card-name">${escapeHtml(item.name || "")}</span>
      </button>
    `;
  }

  function bind(container: HTMLElement): void {
    container.querySelectorAll<HTMLElement>("[data-picker-category]").forEach((button) => {
      button.addEventListener("click", () => {
        activeCategory = button.dataset.pickerCategory || activeCategory;
        render();
      });
    });
    container.querySelectorAll<HTMLElement>("[data-picker-pick]").forEach((button) => {
      button.addEventListener("click", () => {
        scrollTop = gridElement()?.scrollTop ?? 0;
        options.onToggle(button.dataset.pickerPick || "");
      });
    });
    container.querySelectorAll<HTMLElement>("[data-picker-remove]").forEach((button) => {
      button.addEventListener("click", () => {
        scrollTop = gridElement()?.scrollTop ?? 0;
        options.onToggle(button.dataset.pickerRemove || "");
      });
    });
  }

  function gridElement(): HTMLElement | null {
    return options.root.querySelector<HTMLElement>(".gallery-picker-grid");
  }

  function render(): void {
    const category = resolvedCategory();
    activeCategory = category;
    const selected = options.selectedIds();
    const selectedSet = new Set(selected);
    const allItems = options.categories().length
      ? options.items("")
      : [];
    const items = category ? options.items(category) : [];
    const categories = options.categories();
    const findItem = (id: string): GalleryPickerItem | undefined =>
      items.find((item) => item.id === id) || allItems.find((item) => item.id === id);

    const chips = selected.length
      ? `<div class="gallery-picker-chips" aria-live="polite">${selected.map((id) => chipHtml(findItem(id), id)).join("")}</div>`
      : "";
    const tabs = categories.length > 1
      ? `<div class="gallery-picker-tabs" role="group" aria-label="${escapeHtml(translate("gallery.categories"))}">${categories.map((entry) => `
          <button class="gallery-picker-tab${entry.id === category ? " active" : ""}" type="button"
            data-picker-category="${escapeHtml(entry.id)}"
            aria-pressed="${entry.id === category ? "true" : "false"}">${escapeHtml(options.categoryLabel(entry.id))}</button>
        `).join("")}</div>`
      : "";
    const grid = items.length
      ? `<div class="gallery-picker-grid">${items.map((item) => cardHtml(item, selectedSet.has(item.id))).join("")}</div>`
      : `<div class="gallery-picker-grid"><div class="gallery-picker-empty">${escapeHtml(options.emptyLabel ? options.emptyLabel() : translate("gallery.emptyCategory"))}</div></div>`;

    options.root.innerHTML = `${chips}${tabs}${grid}`;
    const gridEl = gridElement();
    if (gridEl) gridEl.scrollTop = scrollTop;
    bind(options.root);
  }

  return {
    render,
    activeCategory: () => activeCategory,
  };
}

// Keep CSS selector purity: the data attributes used by tests and styles.
void cssEscape;
