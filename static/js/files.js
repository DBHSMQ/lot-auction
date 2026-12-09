const page = document.querySelector("[data-testid='files-page']");
const input = document.querySelector("[data-testid='files-input']");
const folderInput = document.querySelector("[data-testid='files-upload-folder']");
const dropzone = document.querySelector("[data-testid='files-dropzone']");
const overlay = document.querySelector("[data-testid='drop-overlay']");
const uploadPanel = document.querySelector("[data-testid='upload-panel']");
const uploadRows = document.querySelector("[data-testid='files-upload-progress']");
const contextMenu = document.querySelector("[data-testid='context-menu']");
const moveDialog = document.querySelector("[data-testid='move-dialog']");
const createPanel = document.querySelector("[data-testid='folder-create-panel']");
const renameDialog = document.querySelector("[data-rename-dialog]");
const deleteDialog = document.querySelector("[data-delete-dialog]");

let moveSelection = { files: [], folders: [] };
let renameTarget = null;
let deleteSelection = { files: [], folders: [] };
let lastCheck = null;
let dragDepth = 0;
let activeUploads = 0;
let navToken = 0;

function folderNow() {
  return page?.dataset.folderId || "";
}

function folderNameNow() {
  return page?.dataset.folderName || "Мои файлы";
}

function fileList() {
  return document.querySelector("[data-testid='files-list']");
}

function filesCsrf() {
  return typeof csrfToken === "function" ? csrfToken() : "";
}

function paintQuota(used, quota) {
  const box = document.querySelector("[data-testid='files-quota']");
  if (!box) return;
  const safeQuota = Number(quota) || 0;
  const safeUsed = Number(used) || 0;
  box.dataset.used = String(safeUsed);
  box.dataset.quota = String(safeQuota);
  box.setAttribute("aria-valuemax", String(safeQuota));
  box.setAttribute("aria-valuenow", String(safeUsed));
  const percent = safeQuota <= 0 ? 0 : Math.min(100, Math.round((safeUsed * 100) / safeQuota));
  const bar = box.querySelector(".quota-bar");
  if (bar) {
    bar.style.width = `${percent}%`;
    bar.classList.toggle("is-high", percent >= 90);
  }
}

function selectedItems() {
  const files = [];
  const folders = [];
  document.querySelectorAll("[data-testid='item-checkbox']:checked").forEach((box) => {
    const id = Number(box.dataset.id);
    if (box.dataset.kind === "folder") folders.push(id);
    else files.push(id);
  });
  return { files, folders };
}

function updateBulk() {
  const bar = document.querySelector("[data-testid='bulk-bar']");
  const tools = document.querySelector("[data-testid='files-toolbar']");
  const { files, folders } = selectedItems();
  const count = files.length + folders.length;
  if (bar) {
    bar.hidden = count === 0;
    const label = bar.querySelector("[data-selected-label]");
    if (label) label.textContent = `Выбрано: ${count}`;
  }
  if (tools) tools.hidden = count > 0;
  document.querySelectorAll(".file-row").forEach((row) => {
    const box = row.querySelector("[data-testid='item-checkbox']");
    row.classList.toggle("is-selected", Boolean(box?.checked));
  });
  const master = document.querySelector("[data-testid='select-all']");
  const boxes = document.querySelectorAll("[data-testid='item-checkbox']");
  if (master) master.checked = boxes.length > 0 && count === boxes.length;
}

function clearSelection() {
  document.querySelectorAll("[data-testid='item-checkbox']").forEach((box) => {
    box.checked = false;
  });
  const master = document.querySelector("[data-testid='select-all']");
  if (master) master.checked = false;
  updateBulk();
}

function closeMenus() {
  document.querySelectorAll(".create-pop").forEach((menu) => {
    menu.hidden = true;
  });
  if (contextMenu) contextMenu.hidden = true;
}

function openModal(node, focus) {
  if (!node) return;
  node.hidden = false;
  (focus || node.querySelector("input, button"))?.focus();
}

function closeModals() {
  [createPanel, renameDialog, moveDialog, deleteDialog].forEach((node) => {
    if (node) node.hidden = true;
  });
}

async function apiJson(url, method, body) {
  const response = await fetch(url, {
    method,
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": filesCsrf(),
    },
    body: JSON.stringify(body || {}),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    showToast(payload.detail || "Не получилось", "error");
    return null;
  }
  return payload;
}

function rowOf(node) {
  return node?.closest?.("[data-kind]") || null;
}

function openRename(row) {
  if (!row) return;
  renameTarget = row;
  const field = renameDialog?.querySelector("[data-rename-input]");
  if (field) field.value = row.dataset.name || "";
  openModal(renameDialog, field);
  field?.select();
}

function deleteMessage(files, folders, row) {
  if (row?.dataset.kind === "folder") {
    return `Удалить папку «${row.dataset.name}»? Будут удалены файлы: ${row.dataset.filesCount || "0"}, подпапки: ${row.dataset.foldersCount || "0"}.`;
  }
  if (row?.dataset.kind === "file") return `Удалить «${row.dataset.name}»?`;
  return `Удалить выбранное? Файлов: ${files.length}, папок: ${folders.length}. Папки удаляются вместе с содержимым.`;
}

function openDelete(files, folders, row) {
  deleteSelection = { files, folders };
  const text = deleteDialog?.querySelector("[data-delete-text]");
  if (text) text.textContent = deleteMessage(files, folders, row);
  openModal(deleteDialog, deleteDialog?.querySelector("[type='submit']"));
}

async function performDelete() {
  for (const id of deleteSelection.files) {
    const payload = await apiJson(`/api/admin/files/${id}`, "DELETE", {});
    if (!payload) return;
  }
  for (const id of deleteSelection.folders) {
    const payload = await apiJson(`/api/admin/folders/${id}`, "DELETE", {});
    if (!payload) return;
  }
  refreshView();
}

function openMove(selection) {
  moveSelection = selection;
  document.querySelectorAll("[data-testid='move-target']").forEach((button) => button.classList.remove("is-selected"));
  openModal(moveDialog, document.querySelector("[data-testid='move-target']"));
}

function showContext(x, y, row) {
  if (!contextMenu || !row) return;
  const folder = row.dataset.kind === "folder";
  contextMenu.querySelector("[data-menu='open']").hidden = !folder;
  contextMenu.querySelector("[data-menu='download']").hidden = folder;
  contextMenu.querySelector("[data-menu='zip']").hidden = !folder;
  contextMenu.hidden = false;
  contextMenu.dataset.kind = row.dataset.kind;
  contextMenu.dataset.folderId = row.dataset.folderId || "";
  contextMenu.dataset.fileId = row.dataset.fileId || "";
  contextMenu.dataset.name = row.dataset.name || "";
  contextMenu.dataset.href = row.dataset.href || "";
  contextMenu.dataset.filesCount = row.dataset.filesCount || "0";
  contextMenu.dataset.foldersCount = row.dataset.foldersCount || "0";
  const rect = contextMenu.getBoundingClientRect();
  const left = Math.min(x, window.innerWidth - rect.width - 8);
  const top = Math.min(y, window.innerHeight - rect.height - 8);
  contextMenu.style.left = `${Math.max(8, left)}px`;
  contextMenu.style.top = `${Math.max(8, top)}px`;
}

function activeContextRow() {
  if (!contextMenu || contextMenu.hidden) return null;
  if (contextMenu.dataset.kind === "folder") {
    return document.querySelector(`[data-folder-id='${contextMenu.dataset.folderId}'][data-kind='folder']`);
  }
  return document.querySelector(`[data-file-id='${contextMenu.dataset.fileId}']`);
}

function addUploadRow(name) {
  const row = document.createElement("div");
  row.className = "upload-row";
  row.innerHTML = `<span></span><div class="quota-track"><span class="quota-bar"></span></div>`;
  row.querySelector("span").textContent = name;
  uploadRows?.append(row);
  if (uploadPanel) uploadPanel.hidden = false;
  return row;
}

function markUpload(row, ratio, state, message) {
  const bar = row.querySelector(".quota-bar");
  if (bar) bar.style.width = `${Math.round(Math.max(0, Math.min(1, ratio)) * 100)}%`;
  row.classList.toggle("is-done", state === "done");
  row.classList.toggle("is-error", state === "error");
  const span = row.querySelector("span");
  if (!span) return;
  if (!span.dataset.base) span.dataset.base = span.textContent;
  if (state === "error") span.textContent = `${span.dataset.base} — ${message || "ошибка"}`;
  if (state === "done") span.textContent = `${span.dataset.base} — готово`;
}

function xhrSend(method, url, body, onProgress, contentType) {
  return new Promise((resolve) => {
    const xhr = new XMLHttpRequest();
    xhr.open(method, url);
    xhr.setRequestHeader("X-CSRF-Token", filesCsrf());
    xhr.setRequestHeader("Accept", "application/json");
    if (contentType) xhr.setRequestHeader("Content-Type", contentType);
    if (onProgress) {
      xhr.upload.onprogress = (event) => {
        if (event.lengthComputable) onProgress(event.loaded, event.total);
      };
    }
    xhr.onload = () => {
      let payload = {};
      try {
        payload = JSON.parse(xhr.responseText || "{}");
      } catch (_error) {
        payload = {};
      }
      resolve({ status: xhr.status, payload });
    };
    xhr.onerror = () => resolve({ status: 0, payload: {} });
    xhr.send(body);
  });
}

async function uploadOne(entry, folderId) {
  activeUploads += 1;
  const row = addUploadRow(entry.path || entry.file.name);
  const file = entry.file;
  let uploadId = null;
  try {
    const init = await xhrSend(
      "POST",
      "/api/admin/files/uploads",
      JSON.stringify({
        name: file.name,
        path: entry.path || file.name,
        folder_id: folderId ? Number(folderId) : null,
        size: file.size,
        content_type: file.type || "application/octet-stream",
      }),
      null,
      "application/json",
    );
    if (init.status < 200 || init.status >= 300) {
      markUpload(row, 1, "error", init.payload.detail || "Не удалось загрузить");
      showToast(init.payload.detail || "Не удалось загрузить", "error");
      return false;
    }
    uploadId = init.payload.upload.id;
    const chunkBytes = init.payload.upload.chunk_bytes || 4 * 1024 * 1024;
    let seq = 0;
    for (let offset = 0; offset < file.size; offset += chunkBytes) {
      const slice = file.slice(offset, Math.min(file.size, offset + chunkBytes));
      const sent = await xhrSend(
        "PUT",
        `/api/admin/files/uploads/${uploadId}/chunks?seq=${seq}`,
        slice,
        (loaded) => markUpload(row, (offset + loaded) / file.size),
        "application/octet-stream",
      );
      if (sent.status < 200 || sent.status >= 300) {
        markUpload(row, 1, "error", sent.payload.detail || "Не удалось загрузить");
        showToast(sent.payload.detail || "Не удалось загрузить", "error");
        await xhrSend("DELETE", `/api/admin/files/${uploadId}`, null);
        uploadId = null;
        return false;
      }
      seq += 1;
    }
    const done = await xhrSend("POST", `/api/admin/files/uploads/${uploadId}/complete`, "{}");
    if (done.status < 200 || done.status >= 300) {
      markUpload(row, 1, "error", done.payload.detail || "Не удалось загрузить");
      showToast(done.payload.detail || "Не удалось загрузить", "error");
      await xhrSend("DELETE", `/api/admin/files/${uploadId}`, null);
      return false;
    }
    uploadId = null;
    markUpload(row, 1, "done");
    if (done.payload.total_bytes != null) paintQuota(done.payload.total_bytes, done.payload.quota_bytes);
    return true;
  } finally {
    activeUploads -= 1;
  }
}

async function uploadEntries(entries) {
  const folderId = folderNow();
  const ready = (entries || []).filter((entry) => entry && entry.file);
  if (!ready.length) return;
  let ok = false;
  for (const entry of ready) {
    if (await uploadOne(entry, folderId)) ok = true;
  }
  if (ok) await refreshAfterUpload(folderId);
}

function readAll(reader) {
  return new Promise((resolve, reject) => {
    const all = [];
    const next = () => {
      reader.readEntries((batch) => {
        if (!batch.length) {
          resolve(all);
          return;
        }
        all.push(...batch);
        next();
      }, reject);
    };
    next();
  });
}

async function readEntry(entry, prefix) {
  if (entry.isFile) {
    const file = await new Promise((resolve, reject) => entry.file(resolve, reject));
    return [{ file, path: `${prefix}${file.name}` }];
  }
  if (!entry.isDirectory) return [];
  const children = await readAll(entry.createReader());
  const nested = [];
  for (const child of children) nested.push(...(await readEntry(child, `${prefix}${entry.name}/`)));
  return nested;
}

document.querySelectorAll("[data-create-toggle]").forEach((button) => {
  button.addEventListener("click", (event) => {
    event.stopPropagation();
    const menu = document.querySelector("[data-testid='create-menu']");
    if (!menu) return;
    const opening = menu.hidden;
    menu.hidden = !opening;
    if (!opening) return;
    const rect = button.getBoundingClientRect();
    menu.style.position = "fixed";
    if (button.classList.contains("drive-fab")) {
      menu.style.top = "auto";
      menu.style.bottom = "4.8rem";
      menu.style.left = "auto";
      menu.style.right = "1rem";
      menu.style.width = "220px";
    } else {
      menu.style.bottom = "auto";
      menu.style.right = "auto";
      menu.style.left = `${rect.left}px`;
      menu.style.top = `${rect.bottom + 6}px`;
      menu.style.width = `${Math.max(rect.width, 200)}px`;
    }
  });
});

document.querySelector("[data-testid='folder-create']")?.addEventListener("click", () => {
  closeMenus();
  const field = document.querySelector("[data-testid='folder-name-input']");
  if (field) field.value = "";
  openModal(createPanel, field);
});

document.querySelector("[data-testid='files-upload']")?.addEventListener("click", () => {
  closeMenus();
  input?.click();
});

document.querySelector("[data-folder-pick]")?.addEventListener("click", () => {
  closeMenus();
  folderInput?.click();
});

document.querySelector("[data-testid='folder-create-form']")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const name = document.querySelector("[data-testid='folder-name-input']")?.value || "";
  const payload = await apiJson("/api/admin/folders", "POST", {
    name,
    parent_id: folderNow() ? Number(folderNow()) : null,
  });
  if (payload) refreshView();
});

input?.addEventListener("change", () => {
  uploadEntries(Array.from(input.files || []).map((file) => ({ file, path: file.name })));
  input.value = "";
});

folderInput?.addEventListener("change", () => {
  uploadEntries(Array.from(folderInput.files || []).map((file) => ({ file, path: file.webkitRelativePath || file.name })));
  folderInput.value = "";
});


const viewKey = "lot-files-view";
const viewButton = document.querySelector("[data-testid='view-toggle']");
const gridIcon = `<svg viewBox="0 0 24 24" width="18" height="18"><rect x="4" y="4" width="6.5" height="6.5" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.6"/><rect x="13.5" y="4" width="6.5" height="6.5" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.6"/><rect x="4" y="13.5" width="6.5" height="6.5" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.6"/><rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.6"/></svg>`;
const listIcon = `<svg viewBox="0 0 24 24" width="18" height="18"><path d="M8 7h12M8 12h12M8 17h12M4 7h.01M4 12h.01M4 17h.01" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>`;

function applyView(mode) {
  const node = fileList();
  if (node) node.dataset.view = mode;
  if (viewButton) {
    viewButton.innerHTML = mode === "grid" ? listIcon : gridIcon;
    viewButton.setAttribute("aria-pressed", mode === "grid" ? "true" : "false");
    viewButton.setAttribute("aria-label", mode === "grid" ? "Список" : "Плитка");
  }
}

applyView(window.localStorage.getItem(viewKey) === "grid" ? "grid" : "list");
viewButton?.addEventListener("click", () => {
  const next = fileList()?.dataset.view === "grid" ? "list" : "grid";
  window.localStorage.setItem(viewKey, next);
  applyView(next);
});

document.querySelector("[data-clear-selection]")?.addEventListener("click", clearSelection);


dropzone?.addEventListener("dragenter", (event) => {
  if (!event.dataTransfer?.types?.includes("Files")) return;
  dragDepth += 1;
  if (overlay) overlay.hidden = false;
  event.preventDefault();
});
dropzone?.addEventListener("dragover", (event) => {
  if (!event.dataTransfer?.types?.includes("Files")) return;
  event.preventDefault();
});
dropzone?.addEventListener("dragleave", () => {
  dragDepth = Math.max(0, dragDepth - 1);
  if (dragDepth === 0 && overlay) overlay.hidden = true;
});
async function ingestDrop(dataTransfer) {
  const items = dataTransfer?.items ? Array.from(dataTransfer.items) : [];
  const entries = items.map((item) => item.webkitGetAsEntry?.()).filter(Boolean);
  if (entries.length) {
    const collected = [];
    for (const entry of entries) collected.push(...(await readEntry(entry, "")));
    uploadEntries(collected);
    return;
  }
  uploadEntries(Array.from(dataTransfer?.files || []).map((file) => ({ file, path: file.name })));
}

dropzone?.addEventListener("drop", (event) => {
  if (event.dataTransfer?.types?.includes("application/x-lot-items") && event.target.closest("[data-drop-target]")) return;
  if (event.target.closest("[data-testid='drop-zone']")) return;
  dragDepth = 0;
  if (overlay) overlay.hidden = true;
  if (!event.dataTransfer?.types?.includes("Files")) return;
  event.preventDefault();
  ingestDrop(event.dataTransfer);
});

dropzone?.addEventListener("click", (event) => {
  if (!event.target.closest("[data-testid='drop-zone']")) return;
  input?.click();
});
dropzone?.addEventListener("keydown", (event) => {
  if (!event.target.closest("[data-testid='drop-zone']")) return;
  if (event.key !== "Enter" && event.key !== " ") return;
  event.preventDefault();
  input?.click();
});
dropzone?.addEventListener("dragover", (event) => {
  const zone = event.target.closest("[data-testid='drop-zone']");
  if (!zone || !event.dataTransfer?.types?.includes("Files")) return;
  event.preventDefault();
  event.stopPropagation();
  zone.classList.add("is-over");
});
dropzone?.addEventListener("dragleave", (event) => {
  const zone = event.target.closest("[data-testid='drop-zone']");
  if (!zone || zone.contains(event.relatedTarget)) return;
  zone.classList.remove("is-over");
});
dropzone?.addEventListener("drop", (event) => {
  const zone = event.target.closest("[data-testid='drop-zone']");
  if (!zone) return;
  event.preventDefault();
  event.stopPropagation();
  dragDepth = 0;
  zone.classList.remove("is-over");
  if (overlay) overlay.hidden = true;
  if (!event.dataTransfer?.types?.includes("Files")) return;
  ingestDrop(event.dataTransfer);
});

contextMenu?.addEventListener("click", (event) => {
  const action = event.target.closest("button");
  if (!action) return;
  const kind = contextMenu.dataset.kind;
  const href = contextMenu.dataset.href;
  contextMenu.hidden = true;
  if (action.dataset.menu === "open" || action.dataset.menu === "download" || action.dataset.menu === "zip") {
    if (action.dataset.menu === "zip" && contextMenu.dataset.folderId) {
      openHref(`/api/admin/folders/${contextMenu.dataset.folderId}/download`);
      return;
    }
    if (href) openHref(href);
    return;
  }
  const row = activeContextRow();
  if (action.dataset.testid === "item-rename") openRename(row);
  if (action.dataset.testid === "item-move") {
    if (kind === "folder") openMove({ files: [], folders: [Number(contextMenu.dataset.folderId)] });
    else openMove({ files: [Number(contextMenu.dataset.fileId)], folders: [] });
  }
  if (action.dataset.testid === "item-delete" || action.dataset.testid === "file-delete") {
    if (kind === "folder") openDelete([], [Number(contextMenu.dataset.folderId)], row);
    else openDelete([Number(contextMenu.dataset.fileId)], [], row);
  }
});

document.querySelector("[data-rename-form]")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!renameTarget) return;
  const name = renameDialog.querySelector("[data-rename-input]")?.value || "";
  const url = renameTarget.dataset.kind === "folder"
    ? `/api/admin/folders/${renameTarget.dataset.folderId}`
    : `/api/admin/files/${renameTarget.dataset.fileId}`;
  const payload = await apiJson(url, "PATCH", { name });
  if (payload) refreshView();
});

moveDialog?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const target = document.querySelector("[data-testid='move-target'].is-selected");
  if (!target) {
    showToast("Выберите папку", "error");
    return;
  }
  const payload = await apiJson("/api/admin/items/move", "POST", {
    file_ids: moveSelection.files,
    folder_ids: moveSelection.folders,
    folder_id: target.dataset.folderId ? Number(target.dataset.folderId) : null,
  });
  if (payload) refreshView();
});

moveDialog?.addEventListener("click", (event) => {
  const button = event.target.closest("[data-testid='move-target']");
  if (!button) return;
  moveDialog.querySelectorAll("[data-testid='move-target']").forEach((other) => other.classList.remove("is-selected"));
  button.classList.add("is-selected");
});

document.querySelector("[data-testid='bulk-move']")?.addEventListener("click", () => openMove(selectedItems()));
document.querySelector("[data-testid='bulk-delete']")?.addEventListener("click", () => {
  const selection = selectedItems();
  if (!selection.files.length && !selection.folders.length) return;
  openDelete(selection.files, selection.folders, null);
});
document.querySelector("[data-testid='bulk-download']")?.addEventListener("click", async () => {
  const { files, folders } = selectedItems();
  const response = await fetch("/api/admin/items/download", {
    method: "POST",
    headers: { Accept: "application/zip", "Content-Type": "application/json", "X-CSRF-Token": filesCsrf() },
    body: JSON.stringify({ file_ids: files, folder_ids: folders }),
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    showToast(payload.detail || "Не удалось скачать", "error");
    return;
  }
  const blob = await response.blob();
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = "files.zip";
  link.click();
  URL.revokeObjectURL(link.href);
});

deleteDialog?.querySelector("form")?.addEventListener("submit", (event) => {
  event.preventDefault();
  performDelete();
});

document.querySelectorAll("[data-close]").forEach((button) => {
  button.addEventListener("click", () => button.closest(".modal-back").hidden = true);
});

document.querySelector("[data-upload-collapse]")?.addEventListener("click", () => {
  uploadPanel?.classList.toggle("is-collapsed");
});
document.querySelector("[data-upload-close]")?.addEventListener("click", () => {
  if (uploadPanel) uploadPanel.hidden = true;
  if (uploadRows) uploadRows.replaceChildren();
});

document.querySelector("[data-sidebar-toggle]")?.addEventListener("click", () => {
  document.querySelector("[data-testid='sidebar']")?.classList.toggle("is-open");
});


document.addEventListener("click", (event) => {
  if (!event.target.closest("[data-testid='create-menu']") && !event.target.closest(".drive-fab")) closeMenus();
  if (!event.target.closest("[data-testid='context-menu']")) {
    if (contextMenu) contextMenu.hidden = true;
  }
});

document.addEventListener("keydown", (event) => {
  const typing = event.target.closest("input, textarea, select");
  if (event.key === "Escape") {
    if (createPanel && !createPanel.hidden || renameDialog && !renameDialog.hidden || moveDialog && !moveDialog.hidden || deleteDialog && !deleteDialog.hidden) {
      closeModals();
      return;
    }
    closeMenus();
    clearSelection();
    return;
  }
  if (typing) return;
  if (event.key === "Delete" || event.key === "Backspace") {
    const selection = selectedItems();
    if (!selection.files.length && !selection.folders.length) return;
    event.preventDefault();
    openDelete(selection.files, selection.folders, null);
  }
  if (event.key === "F2") {
    const selected = document.querySelectorAll(".file-row.is-selected");
    if (selected.length === 1) openRename(selected[0]);
  }
  if (event.key === "Enter") {
    const selected = document.querySelectorAll(".file-row.is-selected");
    if (selected.length === 1 && selected[0].dataset.href) openHref(selected[0].dataset.href);
  }
});

overlay?.querySelector("p") && (overlay.querySelector("p").textContent = `Отпустите, чтобы загрузить в «${folderNameNow()}»`);

const SWAP_KEYS = ["tree", "crumbs", "list", "empty", "searching", "dropzone", "quota", "movetree"];

function swapRegion(doc, key) {
  const fresh = doc.querySelector(`[data-swap="${key}"]`);
  const current = document.querySelector(`[data-swap="${key}"]`);
  if (fresh && current) {
    current.replaceWith(document.adoptNode(fresh));
    return;
  }
  if (fresh && !current) {
    const anchor = document.querySelector("[data-swap='list']") || document.querySelector("[data-swap='dropzone']");
    if (anchor) anchor.parentNode.insertBefore(document.adoptNode(fresh), anchor);
    return;
  }
  if (!fresh && current && (key === "empty" || key === "searching")) current.remove();
}

function openHref(href) {
  if (!href) return;
  let url;
  try {
    url = new URL(href, window.location.origin);
  } catch (_error) {
    return;
  }
  if (url.origin === window.location.origin && url.pathname.startsWith("/admin/files")) {
    navigateTo(url.pathname + url.search);
    return;
  }
  const link = document.createElement("a");
  link.href = href;
  link.download = "";
  document.body.append(link);
  link.click();
  link.remove();
}

async function navigateTo(url, push = true) {
  const token = ++navToken;
  closeMenus();
  if (contextMenu) contextMenu.hidden = true;
  if (overlay) overlay.hidden = true;
  dragDepth = 0;
  let response;
  try {
    response = await fetch(url, { headers: { Accept: "text/html" }, credentials: "same-origin" });
  } catch (_error) {
    window.location.assign(url);
    return;
  }
  if (token !== navToken) return;
  if (!response.ok) {
    window.location.assign(url);
    return;
  }
  const html = await response.text();
  if (token !== navToken) return;
  const doc = new DOMParser().parseFromString(html, "text/html");
  const next = doc.querySelector("[data-testid='files-page']");
  if (!next) {
    window.location.assign(url);
    return;
  }
  SWAP_KEYS.forEach((key) => swapRegion(doc, key));
  page.dataset.folderId = next.dataset.folderId || "";
  page.dataset.folderName = next.dataset.folderName || "Мои файлы";
  page.dataset.sort = next.dataset.sort || "name";
  document.title = doc.title;
  const form = document.querySelector(".drive-controls form");
  const freshForm = doc.querySelector(".drive-controls form");
  if (form && freshForm) {
    form.setAttribute("action", freshForm.getAttribute("action") || "/admin/files");
    const sort = form.querySelector("[data-testid='sort-select']");
    const freshSort = freshForm.querySelector("[data-testid='sort-select']");
    if (sort && freshSort) sort.value = freshSort.value;
    const query = form.querySelector("[name='q']");
    const freshQuery = freshForm.querySelector("[name='q']");
    if (query && freshQuery) query.value = freshQuery.value;
  }
  const hidden = document.querySelector("form.visually-hidden input[name='folder_id']");
  if (hidden) hidden.value = page.dataset.folderId;
  const note = overlay?.querySelector("p");
  if (note) note.textContent = `Отпустите, чтобы загрузить в «${folderNameNow()}»`;
  const finalUrl = new URL(response.url, window.location.origin);
  if (push) history.pushState({ files: true }, "", finalUrl.pathname + finalUrl.search);
  lastCheck = null;
  clearSelection();
  applyView(window.localStorage.getItem(viewKey) === "grid" ? "grid" : "list");
}

function refreshView() {
  return navigateTo(`${window.location.pathname}${window.location.search}`, false);
}

async function refreshShell() {
  const response = await fetch(`${window.location.pathname}${window.location.search}`, {
    headers: { Accept: "text/html" },
    credentials: "same-origin",
  });
  if (!response.ok) return;
  const doc = new DOMParser().parseFromString(await response.text(), "text/html");
  if (!doc.querySelector("[data-testid='files-page']")) return;
  ["tree", "quota", "movetree"].forEach((key) => swapRegion(doc, key));
}

function refreshAfterUpload(folderId) {
  if (folderNow() === (folderId || "")) return refreshView();
  return refreshShell();
}

function toggleTree(button) {
  const item = button.closest("[data-testid='tree-item']");
  if (!item) return;
  const depth = Number(item.dataset.depth || 0);
  const collapsed = item.classList.toggle("is-collapsed");
  button.textContent = collapsed ? "▸" : "▾";
  let sibling = item.nextElementSibling;
  while (sibling && sibling.matches("[data-testid='tree-item']") && Number(sibling.dataset.depth) > depth) {
    const childDepth = Number(sibling.dataset.depth);
    if (collapsed) sibling.hidden = true;
    else if (childDepth === depth + 1) sibling.hidden = false;
    else {
      let parent = sibling.previousElementSibling;
      let visible = true;
      while (parent && Number(parent.dataset.depth) >= depth) {
        if (Number(parent.dataset.depth) === childDepth - 1) {
          visible = !parent.classList.contains("is-collapsed") && !parent.hidden;
          break;
        }
        parent = parent.previousElementSibling;
      }
      sibling.hidden = !visible;
    }
    sibling = sibling.nextElementSibling;
  }
}

page?.addEventListener("click", (event) => {
  const toggle = event.target.closest("[data-tree-toggle]");
  if (toggle && page.contains(toggle)) {
    event.preventDefault();
    event.stopPropagation();
    toggleTree(toggle);
    return;
  }
  const box = event.target.closest("[data-testid='item-checkbox']");
  if (box && page.contains(box)) {
    event.stopPropagation();
    const boxes = Array.from(document.querySelectorAll("[data-testid='item-checkbox']"));
    const index = boxes.indexOf(box);
    if (event.shiftKey && lastCheck != null) {
      const [start, end] = [lastCheck, index].sort((left, right) => left - right);
      for (let cursor = start; cursor <= end; cursor += 1) boxes[cursor].checked = box.checked;
    }
    lastCheck = index;
    updateBulk();
    return;
  }
  const menu = event.target.closest("[data-testid='item-menu']");
  if (menu && page.contains(menu)) {
    event.stopPropagation();
    const row = menu.closest(".file-row");
    const rect = menu.getBoundingClientRect();
    closeMenus();
    showContext(rect.left, rect.bottom + 4, row);
    return;
  }
  const row = event.target.closest(".file-row");
  if (!row || !page.contains(row) || event.target.closest("a, button, input")) return;
  const boxes = Array.from(document.querySelectorAll("[data-testid='item-checkbox']"));
  const picked = row.querySelector("[data-testid='item-checkbox']");
  const index = boxes.indexOf(picked);
  if (event.shiftKey && lastCheck != null) {
    const [start, end] = [lastCheck, index].sort((left, right) => left - right);
    for (let cursor = start; cursor <= end; cursor += 1) boxes[cursor].checked = true;
  } else if (!event.metaKey && !event.ctrlKey) {
    boxes.forEach((item) => {
      item.checked = item === picked;
    });
  } else if (picked) picked.checked = !picked.checked;
  lastCheck = index;
  updateBulk();
});

page?.addEventListener("dblclick", (event) => {
  const row = event.target.closest(".file-row");
  if (!row || !page.contains(row)) return;
  openHref(row.dataset.href);
});

page?.addEventListener("contextmenu", (event) => {
  const row = event.target.closest(".file-row");
  if (!row || !page.contains(row)) return;
  event.preventDefault();
  closeMenus();
  showContext(event.clientX, event.clientY, row);
});

page?.addEventListener("dragstart", (event) => {
  const row = event.target.closest(".file-row");
  if (!row || !page.contains(row)) return;
  const payload = row.dataset.kind === "folder"
    ? { files: [], folders: [Number(row.dataset.folderId)] }
    : { files: [Number(row.dataset.fileId)], folders: [] };
  event.dataTransfer?.setData("application/x-lot-items", JSON.stringify(payload));
  event.dataTransfer?.setData("text/plain", row.dataset.name || "");
});

page?.addEventListener("dragover", (event) => {
  const target = event.target.closest("[data-drop-target]");
  if (!target || !page.contains(target) || !event.dataTransfer?.types?.includes("application/x-lot-items")) return;
  event.preventDefault();
  target.classList.add("is-drop");
});

page?.addEventListener("dragleave", (event) => {
  const target = event.target.closest("[data-drop-target]");
  if (!target) return;
  target.classList.remove("is-drop");
});

page?.addEventListener("drop", async (event) => {
  const target = event.target.closest("[data-drop-target]");
  if (!target || !page.contains(target)) return;
  const raw = event.dataTransfer?.getData("application/x-lot-items");
  if (!raw) return;
  event.preventDefault();
  event.stopPropagation();
  target.classList.remove("is-drop");
  const selection = JSON.parse(raw);
  const folderId = target.dataset.folderId ? Number(target.dataset.folderId) : null;
  const payload = await apiJson("/api/admin/items/move", "POST", {
    file_ids: selection.files || [],
    folder_ids: selection.folders || [],
    folder_id: folderId,
  });
  if (payload) refreshView();
});

page?.addEventListener("change", (event) => {
  if (!event.target.matches("[data-testid='select-all']")) return;
  document.querySelectorAll("[data-testid='item-checkbox']").forEach((box) => {
    box.checked = event.target.checked;
  });
  updateBulk();
});

document.querySelector("[data-testid='sort-select']")?.addEventListener("change", (event) => {
  const url = new URL(window.location.href);
  if (event.target.value && event.target.value !== "name") url.searchParams.set("sort", event.target.value);
  else url.searchParams.delete("sort");
  navigateTo(url.pathname + url.search);
});

document.querySelector(".drive-controls form")?.addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const url = new URL(form.getAttribute("action") || "/admin/files", window.location.origin);
  const query = form.querySelector("[name='q']")?.value || "";
  const sort = form.querySelector("[name='sort']")?.value || "name";
  if (query) url.searchParams.set("q", query);
  if (sort && sort !== "name") url.searchParams.set("sort", sort);
  navigateTo(url.pathname + url.search);
});

document.addEventListener("click", (event) => {
  if (event.defaultPrevented || event.button !== 0) return;
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const link = event.target.closest("a[href]");
  if (!link || link.dataset.testid === "file-download") return;
  const url = new URL(link.href, window.location.origin);
  if (url.origin !== window.location.origin || !url.pathname.startsWith("/admin/files")) return;
  event.preventDefault();
  navigateTo(url.pathname + url.search);
}, true);

window.addEventListener("popstate", () => {
  if (!window.location.pathname.startsWith("/admin/files")) return;
  navigateTo(window.location.pathname + window.location.search, false);
});

window.addEventListener("beforeunload", (event) => {
  if (activeUploads <= 0) return;
  event.preventDefault();
  event.returnValue = "";
});
