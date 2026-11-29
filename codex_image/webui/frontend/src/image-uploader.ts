// Reusable reference-image uploader component — the main composer's
// reference-input interaction (upload tile: click/drag/paste, thumbnail
// strip with removal, category-scoped gallery drawer selection) factored
// into a self-contained unit so the batch page can mount one instance per
// cartesian side. It manages its own per-instance source list and never
// touches the composer's `state.images`, so the main page behavior is
// unchanged (the main page keeps using input-sources.ts/image-strip.ts).
// `uploadSource` shapes of input-sources.ts so batch submission can post
// them verbatim; the asset kind only enters through `addSources` (e.g. the
// batch page's recent-asset dock), never through the built-in
// upload/gallery controls.
import { formatTranslation, translate, LOCALE_CHANGE_EVENT } from "./i18n";
import { uploadThumbnailUrl } from "./upload-thumbnails";
import { escapeHtml } from "./webui-utils";
import { getLegacyBridge } from "./state";

export interface ImageUploaderSource {
  kind: "upload" | "gallery" | "asset";
  id?: string;
  name: string;
  category?: string;
  category_name?: string;
  image_url?: string;
  previewUrl?: string;
  file?: File;
  missing?: boolean;
  thumbnail_url?: string;
  [key: string]: any;
}

export interface CreateImageUploaderOptions {
  root: HTMLElement;
  // Gallery item source — the shared `/api/gallery` state (`state.galleryItems`).
  galleryItems: () => any[];
  categoryLabel: (categoryId: string) => string;
  onChange: (sources: ImageUploaderSource[]) => void;
  onStatus?: (message: string, type?: string) => void;
  // Categories offered in the drawer. Defaults to every category present in
  // the gallery items plus the standard three.
  categories?: () => Array<{ id: string; name: string }>;
  // Cap on selectable images (batch cartesian side limits: 10 per side).
  maxImages?: number;
  // Inject externally produced sources (e.g. a recent-asset dock): appended
  // with gallery/asset id dedupe under the same per-side cap as the built-in
  // pickers. Optional; the batch page wires the history image picker into
  // the style side through this.
  onAddSources?: (incoming: ImageUploaderSource[]) => void;
  // Optional drawer customization: keeps this component generic while pages
  // add entries such as the batch template side's whole-category selection.
  // Receives the rendered drawer elements plus the current category context.
  drawerEnhancer?: (elements: UploaderDrawerElements, context: UploaderDrawerContext) => void;
}

export interface ImageUploaderHandle {
  sources(): ImageUploaderSource[];
  render(): void;
  refreshGallery(): void;
  destroy(): void;
  // Batch-only extensions: external additions (recent assets) and the
  // whole-category convenience pick reusing the same dedupe/cap pipeline.
  addSources(incoming: ImageUploaderSource[]): void;
  addGalleryCategoryGroup(categoryId: string): number;
}

export interface UploaderDrawerContext {
  categories: Array<{ id: string; name: string }>;
  activeCategory: string;
}

export interface UploaderDrawerElements {
  drawer: HTMLElement;
  drawerBackdrop: HTMLElement;
  drawerTabs: HTMLElement;
  drawerGrid: HTMLElement;
  drawerGroupButton?: HTMLButtonElement;
}

const svgUse = (icon: string) =>
  `<svg data-ui-icon="${icon}" width="16" height="16" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><use href="/static/icons/ui.svg?v=1#${icon}"/></svg>`;

function isImageFile(file: any): boolean {
  if (!file) return false;
  if (String(file.type || "").startsWith("image/")) return true;
  return /\.(avif|bmp|gif|heic|heif|jpe?g|png|tiff?|webp)$/i.test(String(file.name || ""));
}

function uploaderGallerySource(item: any, categoryLabel: (id: string) => string): ImageUploaderSource {
  return {
    kind: "gallery",
    id: item.id,
    name: item.name,
    category: item.category,
    category_name: item.category_name || categoryLabel(item.category),
    image_url: item.image_url || "",
    previewUrl: item.image_url || "",
    missing: Boolean(item.missing),
  };
}

// Same shape as input-sources.ts assetSource: recent reference assets the
// batch page injects through `addSources`.
export function uploaderAssetSource(item: Record<string, unknown>): ImageUploaderSource {
  return {
    kind: "asset",
    id: String(item.id || ""),
    name: String(item.name || item.filename || ""),
    filename: String(item.filename || ""),
    mime_type: String(item.mime_type || ""),
    image_url: String(item.image_url || ""),
    thumbnail_url: String(item.thumbnail_url || ""),
    previewUrl: String(item.thumbnail_url || item.image_url || ""),
    missing: Boolean(item.missing),
  };
}

function uploaderUploadSource(file: File): ImageUploaderSource {
  return {
    kind: "upload",
    file,
    originalFile: file,
    name: file.name,
    previewUrl: URL.createObjectURL(file),
    edited: false,
  };
}

function clipboardImageFilename(type: any, index: number): string {
  const extensionByType: Record<string, string> = {
    "image/gif": "gif",
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
  };
  const extension = extensionByType[String(type || "").toLowerCase()] || "png";
  const timestamp = new Date().toISOString().replace(/[:.]/g, "-");
  return `clipboard-${timestamp}-${index + 1}.${extension}`;
}

export function createImageUploader(options: CreateImageUploaderOptions): ImageUploaderHandle {
  const root = options.root;
  const maxImages = Math.max(1, options.maxImages ?? 10);
  let sources: ImageUploaderSource[] = [];
  let drawerOpen = false;
  let activeCategory = "";
  let destroyed = false;

  const setStatus = (message: string, type?: string) => {
    options.onStatus?.(message, type);
  };

  root.classList.add("image-uploader-component");
  root.innerHTML = `
    <div class="image-uploader-workspace">
      <div class="image-input-main image-uploader-main">
        <div class="image-uploader-grid" data-uploader-grid>
          <div class="image-strip" data-uploader-strip>
            <div class="image-thumb-list" data-uploader-thumb-list>
              <div class="image-thumb-items" data-uploader-thumb-items></div>
            </div>
            <div class="image-upload-source" role="button" tabindex="0" data-uploader-dropzone
              aria-label="${escapeHtml(translate("imageInput.uploadImages"))}"
              data-i18n-attr="aria-label:imageInput.uploadImages">
              <label class="upload-tile">
                <input type="file" accept="image/*" multiple data-uploader-input />
                <span class="icon" aria-hidden="true">${svgUse("plus")}</span>
                <span class="upload-title upload-title-full" data-i18n="imageInput.uploadImages">${escapeHtml(translate("imageInput.uploadImages"))}</span>
                <span class="upload-title upload-title-compact" data-i18n="imageInput.uploadCompact">${escapeHtml(translate("imageInput.uploadCompact"))}</span>
              </label>
            </div>
          </div>
        </div>
      </div>
      <div class="image-input-actions image-uploader-actions">
        <button class="ghost-button icon-text-button text-sm" type="button" data-uploader-gallery>
          <span class="button-icon">${svgUse("gallery")}</span>
          <span data-i18n="gallery.quick">${escapeHtml(translate("gallery.quick"))}</span>
        </button>
        <button class="ghost-button icon-text-button text-sm quiet-danger-button" type="button" data-uploader-clear>
          <span class="button-icon">${svgUse("trash")}</span>
          <span data-i18n="action.clear">${escapeHtml(translate("action.clear"))}</span>
        </button>
      </div>
    </div>
    <div class="resource-sheet-backdrop hidden" data-uploader-drawer-backdrop></div>
    <div class="resource-sheet image-uploader-drawer gallery-drawer-sheet" role="dialog" aria-modal="true" aria-hidden="true" data-uploader-drawer
      aria-label="${escapeHtml(translate("gallery.title"))}" data-i18n-attr="aria-label:gallery.title">
      <div class="resource-sheet-heading image-uploader-drawer-heading">
        <strong data-i18n="gallery.title">${escapeHtml(translate("gallery.title"))}</strong>
        <button class="ghost-button drawer-close-button" type="button" data-uploader-drawer-close
          aria-label="${escapeHtml(translate("close.gallery"))}" title="${escapeHtml(translate("action.close"))}"
          data-i18n-attr="aria-label:close.gallery;title:action.close">
          <span class="drawer-close-icon">${svgUse("close")}</span>
        </button>
      </div>
      <div class="gallery-drawer-category-tabs" data-uploader-drawer-tabs></div>
      <div class="image-uploader-drawer-grid" data-uploader-drawer-grid></div>
      <div class="image-uploader-drawer-footer" data-uploader-drawer-footer hidden></div>
    </div>
  `;

  const grid = root.querySelector<HTMLElement>("[data-uploader-grid]")!;
  const dropzone = root.querySelector<HTMLElement>("[data-uploader-dropzone]")!;
  const input = root.querySelector<HTMLInputElement>("[data-uploader-input]")!;
  const thumbItems = root.querySelector<HTMLElement>("[data-uploader-thumb-items]")!;
  const drawer = root.querySelector<HTMLElement>("[data-uploader-drawer]")!;
  const drawerBackdrop = root.querySelector<HTMLElement>("[data-uploader-drawer-backdrop]")!;
  const drawerTabs = root.querySelector<HTMLElement>("[data-uploader-drawer-tabs]")!;
  const drawerGrid = root.querySelector<HTMLElement>("[data-uploader-drawer-grid]")!;

  const drawerFooter = root.querySelector<HTMLElement>("[data-uploader-drawer-footer]")!;

  let drawerGroupButton: HTMLButtonElement | null = null;

  const notifyChange = () => {
    render();
    options.onChange(sources.slice());
  };

  const galleryItems = () => (Array.isArray(options.galleryItems()) ? options.galleryItems() : []);

  const categories = (): Array<{ id: string; name: string }> => {
    if (options.categories) return options.categories();
    const seen = new Map<string, string>();
    for (const item of galleryItems()) {
      const id = String(item.category || "");
      if (!id || seen.has(id)) continue;
      seen.set(id, item.category_name || options.categoryLabel(id) || id);
    }
    return Array.from(seen.entries()).map(([id, name]) => ({ id, name }));
  };

  const itemsInCategory = (categoryId: string): any[] => {
    const items = galleryItems();
    if (!categoryId) return items;
    return items.filter((item) => item.category === categoryId);
  };

  const isSelectedGalleryId = (itemId: string) =>
    sources.some((source) => source.kind === "gallery" && source.id === itemId);

  function revokeUploadPreview(source: ImageUploaderSource): void {
    if (source.kind === "upload" && source.previewUrl?.startsWith("blob:")) {
      URL.revokeObjectURL(source.previewUrl);
    }
  }

  function addFiles(files: Iterable<File> | ArrayLike<File>, options_: { successMessage?: (count: number) => string } = {}): boolean {
    const imageFiles = Array.from(files || []).filter(isImageFile) as File[];
    if (!imageFiles.length) return false;
    const room = Math.max(0, maxImages - sources.length);
    const accepted = imageFiles.slice(0, room);
    if (!accepted.length) {
      setStatus(formatTranslation("imageUploader.limitReached", { count: maxImages }), "error");
      return false;
    }
    sources.push(...accepted.map(uploaderUploadSource));
    if (accepted.length < imageFiles.length) {
      setStatus(formatTranslation("imageUploader.limitReached", { count: maxImages }), "error");
    } else if (options_.successMessage) {
      setStatus(options_.successMessage(accepted.length), "ok");
    }
    notifyChange();
    return true;
  }

  function toggleGalleryItem(item: any): void {
    const existingIndex = sources.findIndex((source) => source.kind === "gallery" && source.id === item.id);
    if (existingIndex >= 0) {
      sources.splice(existingIndex, 1);
      notifyChange();
      return;
    }
    if (sources.length >= maxImages) {
      setStatus(formatTranslation("imageUploader.limitReached", { count: maxImages }), "error");
      return;
    }
    sources.push(uploaderGallerySource(item, options.categoryLabel));
    notifyChange();
  }

  // External additions (recent-asset dock, whole-category picks): dedupe by
  // durable id, append under the same cap, then re-render via notifyChange.
  function addSources(incoming: ImageUploaderSource[]): void {
    const candidates = Array.isArray(incoming) ? incoming : [];
    if (!candidates.length) return;
    const existingIds = new Set(
      sources.filter((source) => source.id).map((source) => String(source.id)),
    );
    let appended = 0;
    let skippedLimit = false;
    for (const source of candidates) {
      const id = String(source?.id || "");
      if (id && existingIds.has(id)) continue;
      if (sources.length >= maxImages) { skippedLimit = true; break; }
      sources.push(source);
      if (id) existingIds.add(id);
      appended += 1;
    }
    if (!appended && !skippedLimit) return;
    if (skippedLimit) {
      setStatus(formatTranslation("imageUploader.limitReached", { count: maxImages }), "error");
    }
    if (appended) notifyChange();
  }

  // Whole-category pick: every gallery item of the active category joins this
  // side's selection (deduped, capped). The cartesian expansion then pairs
  // each of them with every style-side image — group select is a convenience
  // over toggling each card, not a new source type.
  function addGalleryCategoryGroup(categoryId: string): number {
    const picked = itemsInCategory(categoryId).map((item) => uploaderGallerySource(item, options.categoryLabel));
    const before = sources.length;
    addSources(picked);
    return sources.length - before;
  }

  function removeAt(index: number): void {
    const removed = sources[index];
    if (!removed) return;
    revokeUploadPreview(removed);
    sources.splice(index, 1);
    notifyChange();
  }

  function clearAll(): void {
    sources.forEach(revokeUploadPreview);
    sources = [];
    notifyChange();
  }

  function render(): void {
    if (destroyed) return;
    const hasInputs = Boolean(sources.length);
    grid.classList.toggle("has-inputs", hasInputs);
    thumbItems.innerHTML = "";
    sources.forEach((source, index) => {
      const wrapper = document.createElement("div");
      wrapper.className = `thumb ${source.kind === "gallery" ? "gallery-thumb" : source.kind === "asset" ? "asset-thumb" : "upload-thumb"}${source.missing ? " missing-thumb" : ""}`;
      const image = document.createElement("img");
      const isUploadedImage = source.kind === "upload" && source.file instanceof File;
      const preserveAnimation = isUploadedImage && (/^image\/gif$/i.test(source.file!.type) || /\.gif$/i.test(source.file!.name));
      if (source.kind === "gallery" || source.kind === "asset") {
        image.src = source.thumbnail_url || source.image_url || source.previewUrl || "";
      } else if (isUploadedImage && !preserveAnimation) {
        if (source.thumbnail_url) {
          image.src = source.thumbnail_url;
        } else {
          image.style.visibility = "hidden";
          void uploadThumbnailUrl(source.file!).then((thumbnailUrl) => {
            source.thumbnail_url = thumbnailUrl;
            if (!image.isConnected || !sources.includes(source)) return;
            image.src = thumbnailUrl;
            image.style.visibility = "";
          }).catch(() => {
            if (!image.isConnected || !sources.includes(source)) return;
            image.src = source.previewUrl || "";
            image.style.visibility = "";
          });
        }
      } else if (source.previewUrl) {
        image.src = source.previewUrl;
      }
      image.alt = source.name || translate("inputSource.uploadFallback");
      wrapper.title = source.name || "";
      const badge = document.createElement("span");
      badge.className = "thumb-badge";
      badge.textContent = source.kind === "gallery"
        ? options.categoryLabel(String(source.category || ""))
        : source.kind === "asset"
          ? translate("imageInput.recentBadge")
          : translate("imageInput.uploadBadge");
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "thumb-remove";
      remove.setAttribute("aria-label", translate("imageInput.removeImage"));
      remove.title = translate("imageInput.removeImage");
      remove.innerHTML = `<span class="thumb-remove-icon" aria-hidden="true">${svgUse("close")}</span>`;
      remove.addEventListener("click", (event) => {
        event.stopPropagation();
        removeAt(index);
      });
      wrapper.append(image, badge, remove);
      thumbItems.append(wrapper);
    });
    if (drawerOpen) renderDrawer();
  }

  function renderDrawer(): void {
    const cats = categories();
    if (!activeCategory || !cats.some((category) => category.id === activeCategory)) {
      activeCategory = cats[0]?.id || "";
    }
    drawerTabs.innerHTML = cats.map((category) => `
      <button class="quick-gallery-category${category.id === activeCategory ? " active" : ""}" type="button"
        data-uploader-category="${escapeHtml(category.id)}">${escapeHtml(category.name)}</button>
    `).join("");
    drawerTabs.querySelectorAll<HTMLElement>("[data-uploader-category]").forEach((button) => {
      button.addEventListener("click", () => {
        activeCategory = button.dataset.uploaderCategory || "";
        renderDrawer();
      });
    });

    // Drawer customization hook (e.g. the batch template pane's whole-category
    // group-select button): the enhancer mounts controls into the footer and
    // may replace the shared group button for its own wiring.
    drawerFooter.innerHTML = "";
    drawerFooter.hidden = !options.drawerEnhancer;
    drawerGroupButton = null;
    if (options.drawerEnhancer) {
      drawerGroupButton = document.createElement("button");
      drawerGroupButton.type = "button";
      drawerGroupButton.className = "ghost-button text-sm image-uploader-drawer-group-button";
      drawerFooter.appendChild(drawerGroupButton);
      options.drawerEnhancer(
        { drawer, drawerBackdrop, drawerTabs, drawerGrid, drawerGroupButton },
        { categories: cats, activeCategory },
      );
    }


    const items = itemsInCategory(activeCategory);
    if (!items.length) {
      drawerGrid.innerHTML = `<div class="image-uploader-drawer-empty">${escapeHtml(formatTranslation("quickGallery.empty", { category: options.categoryLabel(activeCategory) || activeCategory }))}</div>`;
      return;
    }
    drawerGrid.innerHTML = items.map((item) => `
      <button type="button" class="image-uploader-drawer-card${isSelectedGalleryId(item.id) ? " selected" : ""}" data-uploader-item="${escapeHtml(item.id)}">
        <img src="${escapeHtml(item.image_url || "")}" alt="${escapeHtml(item.name || "")}" loading="lazy" />
        <span class="image-uploader-drawer-card-name">${escapeHtml(item.name || "")}</span>
      </button>
    `).join("");
    drawerGrid.querySelectorAll<HTMLElement>("[data-uploader-item]").forEach((card) => {
      card.addEventListener("click", () => {
        const item = galleryItems().find((candidate) => candidate.id === card.dataset.uploaderItem);
        if (!item) return;
        toggleGalleryItem(item);
        card.classList.toggle("selected", isSelectedGalleryId(item.id));
      });
    });
  }


  function openDrawer(): void {
    drawerOpen = true;
    renderDrawer();
    drawer.classList.add("open");
    drawer.setAttribute("aria-hidden", "false");
    drawerBackdrop.classList.remove("hidden");
  }

  function closeDrawer(): void {
    if (!drawerOpen) return;
    drawerOpen = false;
    drawer.classList.remove("open");
    drawer.setAttribute("aria-hidden", "true");
    drawerBackdrop.classList.add("hidden");
  }

  // --- Event wiring: click / keyboard / drag-drop / paste ---
  input.addEventListener("change", () => {
    addFiles(input.files || [], {
      successMessage: (count) => formatTranslation("inputSource.pastedCount", { count }),
    });
    input.value = "";
  });

  dropzone.addEventListener("keydown", (event: KeyboardEvent) => {
    if (event.target !== dropzone || event.repeat) return;
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      input.click();
    }
  });

  const dataTransferHasFile = (dataTransfer: DataTransfer | null): boolean => {
    if (!dataTransfer) return false;
    if (Array.from(dataTransfer.types || []).includes("Files")) return true;
    if (Array.from(dataTransfer.files || []).length > 0) return true;
    return Array.from(dataTransfer.items || []).some((item: any) => item?.kind === "file");
  };

  const dataTransferFiles = (dataTransfer: DataTransfer | null): File[] => {
    const files = Array.from(dataTransfer?.files || []) as File[];
    if (files.length) return files;
    return Array.from(dataTransfer?.items || [])
      .filter((item: any) => item?.kind === "file")
      .map((item: any) => item.getAsFile?.())
      .filter(Boolean) as File[];
  };

  const setDropActive = (active: boolean) => grid.classList.toggle("drag-over", active);

  grid.addEventListener("dragenter", (event) => {
    if (!dataTransferHasFile((event as DragEvent).dataTransfer ?? null)) return;
    event.preventDefault();
    event.stopPropagation();
    setDropActive(true);
  });
  grid.addEventListener("dragover", (event) => {
    const dataTransfer = (event as DragEvent).dataTransfer;
    if (!dataTransferHasFile(dataTransfer)) return;
    event.preventDefault();
    event.stopPropagation();
    if (dataTransfer) dataTransfer.dropEffect = "copy";
    setDropActive(true);
  });
  grid.addEventListener("dragleave", (event) => {
    const target = event.currentTarget as HTMLElement | null;
    const related = (event as DragEvent).relatedTarget as Node | null;
    if (target && related && target.contains(related)) return;
    setDropActive(false);
  });
  grid.addEventListener("drop", (event) => {
    const dragEvent = event as DragEvent;
    if (!dataTransferHasFile(dragEvent.dataTransfer)) return;
    event.preventDefault();
    event.stopPropagation();
    setDropActive(false);
    const files = dataTransferFiles(dragEvent.dataTransfer).filter(isImageFile);
    if (!files.length) {
      setStatus(translate("inputSource.dropImagesOnly"), "error");
      return;
    }
    addFiles(files, {
      successMessage: (count) => formatTranslation("inputSource.droppedCount", { count }),
    });
  });

  // Paste is scoped to this uploader: only handles clipboard images when the
  // event targets this instance's subtree (or the instance is the most recent
  // focus target), so two instances on the batch page never both consume one paste.
  const handlePaste = (event: ClipboardEvent) => {
    const files = Array.from(event.clipboardData?.items || [])
      .filter((item: any) => item?.kind === "file" && item.type?.startsWith("image/"))
      .map((item, index) => {
        const file = (item as any).getAsFile?.();
        if (!file) return null;
        const type = file.type || (item as any).type || "image/png";
        return new File([file], clipboardImageFilename(type, index), {
          type,
          lastModified: file.lastModified || Date.now(),
        });
      })
      .filter(Boolean) as File[];
    if (!files.length) return;
    const target = event.target as Node | null;
    if (!target || !root.contains(target)) return;
    event.preventDefault();
    addFiles(files, {
      successMessage: (count) => formatTranslation("inputSource.pastedCount", { count }),
    });
  };
  document.addEventListener("paste", handlePaste);

  root.querySelector<HTMLElement>("[data-uploader-clear]")!.addEventListener("click", clearAll);
  root.querySelector<HTMLElement>("[data-uploader-gallery]")!.addEventListener("click", () => {
    if (drawerOpen) closeDrawer(); else openDrawer();
  });
  root.querySelector<HTMLElement>("[data-uploader-drawer-close]")!.addEventListener("click", closeDrawer);
  drawerBackdrop.addEventListener("click", closeDrawer);

  const handleKeydown = (event: KeyboardEvent) => {
    if (event.key === "Escape" && drawerOpen) {
      event.stopPropagation();
      closeDrawer();
    }
  };
  document.addEventListener("keydown", handleKeydown);

  const relocalize = () => render();
  document.addEventListener(LOCALE_CHANGE_EVENT, relocalize);

  render();

  return {
    sources: () => sources.slice(),
    render,
    refreshGallery: () => {
      if (drawerOpen) renderDrawer();
    },
    addSources,
    addGalleryCategoryGroup,
    destroy: () => {
      destroyed = true;
      sources.forEach(revokeUploadPreview);
      sources = [];
      document.removeEventListener("paste", handlePaste);
      document.removeEventListener("keydown", handleKeydown);
      document.removeEventListener(LOCALE_CHANGE_EVENT, relocalize);
      root.innerHTML = "";
    },
  };
}
