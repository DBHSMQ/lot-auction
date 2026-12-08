const page = document.querySelector("[data-testid='files-page']");
const currentFolder = page?.dataset.folderId || "";
const currentName = page?.dataset.folderName || "Мои файлы";
const list = document.querySelector("[data-testid='files-list']");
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
  window.location.reload();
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

function markUpload(row, ratio, state) {
  const bar = row.querySelector(".quota-bar");
  if (bar) bar.style.width = `${Math.round(Math.max(0, Math.min(1, ratio)) * 100)}%`;
  row.classList.toggle("is-done", state === "done");
  row.classList.toggle("is-error", state === "error");
  if (state === "error") row.querySelector("span").textContent += " — ошибка";
  if (state === "done") row.querySelector("span").textContent += " — готово";
}

function uploadOne(entry) {
  const row = addUploadRow(entry.path || entry.file.name);
  return new Promise((resolve) => {
    const body = new FormData();
    body.append("csrf_token", filesCsrf());
    if (currentFolder) body.append("folder_id", currentFolder);
    body.append("files", entry.file, entry.file.name);
    body.append("paths", entry.path || entry.file.name);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/admin/files");
    xhr.setRequestHeader("X-CSRF-Token", filesCsrf());
    xhr.setRequestHeader("Accept", "application/json");
    xhr.upload.addEventListener("progress", (event) => {
      if (event.lengthComputable) markUpload(row, event.loaded / event.total);
    });
    xhr.addEventListener("load", () => {
      let payload = {};
      try {
        payload = JSON.parse(xhr.responseText || "{}");
      } catch (_error) {
        payload = {};
      }
      if (xhr.status < 200 || xhr.status >= 300) {
        markUpload(row, 1, "error");
        showToast(payload.detail || "Не удалось загрузить", "error");
        resolve(false);
        return;
      }
      markUpload(row, 1, "done");
      if (payload.total_bytes != null) paintQuota(payload.total_bytes, payload.quota_bytes);
      resolve(true);
    });
    xhr.addEventListener("error", () => {
      markUpload(row, 1, "error");
      resolve(false);
    });
    xhr.send(body);
  });
}

async function uploadEntries(entries) {
  const ready = (entries || []).filter((entry) => entry && entry.file);
  if (!ready.length) return;
  let ok = false;
  for (const entry of ready) {
    if (await uploadOne(entry)) ok = true;
  }
  if (ok) window.setTimeout(() => window.location.reload(), 400);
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
    parent_id: currentFolder ? Number(currentFolder) : null,
  });
  if (payload) window.location.reload();
});

input?.addEventListener("change", () => {
  uploadEntries(Array.from(input.files || []).map((file) => ({ file, path: file.name })));
  input.value = "";
});

folderInput?.addEventListener("change", () => {
  uploadEntries(Array.from(folderInput.files || []).map((file) => ({ file, path: file.webkitRelativePath || file.name })));
  folderInput.value = "";
});

document.querySelector("[data-testid='sort-select']")?.addEventListener("change", (event) => {
  const url = new URL(window.location.href);
  url.searchParams.set("sort", event.currentTarget.value);
  window.location.href = url.toString();
});

const viewKey = "lot-files-view";
const viewButton = document.querySelector("[data-testid='view-toggle']");
const gridIcon = `<svg viewBox="0 0 24 24" width="18" height="18"><rect x="4" y="4" width="6.5" height="6.5" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.6"/><rect x="13.5" y="4" width="6.5" height="6.5" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.6"/><rect x="4" y="13.5" width="6.5" height="6.5" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.6"/><rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.6"/></svg>`;
const listIcon = `<svg viewBox="0 0 24 24" width="18" height="18"><path d="M8 7h12M8 12h12M8 17h12M4 7h.01M4 12h.01M4 17h.01" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>`;

function applyView(mode) {
  if (list) list.dataset.view = mode;
  if (viewButton) {
    viewButton.innerHTML = mode === "grid" ? listIcon : gridIcon;
    viewButton.setAttribute("aria-pressed", mode === "grid" ? "true" : "false");
    viewButton.setAttribute("aria-label", mode === "grid" ? "Список" : "Плитка");
  }
}

applyView(window.localStorage.getItem(viewKey) === "grid" ? "grid" : "list");
viewButton?.addEventListener("click", () => {
  const next = list?.dataset.view === "grid" ? "list" : "grid";
  window.localStorage.setItem(viewKey, next);
  applyView(next);
});

document.querySelector("[data-testid='select-all']")?.addEventListener("change", (event) => {
  document.querySelectorAll("[data-testid='item-checkbox']").forEach((box) => {
    box.checked = event.currentTarget.checked;
  });
  updateBulk();
});

document.querySelector("[data-clear-selection]")?.addEventListener("click", clearSelection);

document.querySelectorAll("[data-testid='item-checkbox']").forEach((box) => {
  box.addEventListener("click", (event) => {
    event.stopPropagation();
    const boxes = Array.from(document.querySelectorAll("[data-testid='item-checkbox']"));
    const index = boxes.indexOf(box);
    if (event.shiftKey && lastCheck != null) {
      const [start, end] = [lastCheck, index].sort((left, right) => left - right);
      for (let cursor = start; cursor <= end; cursor += 1) boxes[cursor].checked = box.checked;
    }
    lastCheck = index;
    updateBulk();
  });
});

document.querySelectorAll(".file-row").forEach((row) => {
  row.addEventListener("click", (event) => {
    if (event.target.closest("a, button, input")) return;
    const boxes = Array.from(document.querySelectorAll("[data-testid='item-checkbox']"));
    const box = row.querySelector("[data-testid='item-checkbox']");
    const index = boxes.indexOf(box);
    if (event.shiftKey && lastCheck != null) {
      const [start, end] = [lastCheck, index].sort((left, right) => left - right);
      for (let cursor = start; cursor <= end; cursor += 1) boxes[cursor].checked = true;
    } else if (!event.metaKey && !event.ctrlKey) {
      boxes.forEach((item) => {
        item.checked = item === box;
      });
    } else if (box) box.checked = !box.checked;
    lastCheck = index;
    updateBulk();
  });
  row.addEventListener("dblclick", () => {
    if (row.dataset.href) window.location.href = row.dataset.href;
  });
  row.addEventListener("contextmenu", (event) => {
    event.preventDefault();
    closeMenus();
    showContext(event.clientX, event.clientY, row);
  });
  row.querySelector("[data-testid='item-menu']")?.addEventListener("click", (event) => {
    event.stopPropagation();
    const rect = event.currentTarget.getBoundingClientRect();
    closeMenus();
    showContext(rect.left, rect.bottom + 4, row);
  });
  row.addEventListener("dragstart", (event) => {
    const payload = row.dataset.kind === "folder"
      ? { files: [], folders: [Number(row.dataset.folderId)] }
      : { files: [Number(row.dataset.fileId)], folders: [] };
    event.dataTransfer?.setData("application/x-lot-items", JSON.stringify(payload));
    event.dataTransfer?.setData("text/plain", row.dataset.name || "");
  });
});

document.querySelectorAll("[data-drop-target]").forEach((target) => {
  target.addEventListener("dragover", (event) => {
    if (!event.dataTransfer?.types?.includes("application/x-lot-items")) return;
    event.preventDefault();
    target.classList.add("is-drop");
  });
  target.addEventListener("dragleave", () => target.classList.remove("is-drop"));
  target.addEventListener("drop", async (event) => {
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
    if (payload) window.location.reload();
  });
});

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

const dropZone = document.querySelector("[data-testid='drop-zone']");
dropZone?.addEventListener("click", () => input?.click());
dropZone?.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" && event.key !== " ") return;
  event.preventDefault();
  input?.click();
});
dropZone?.addEventListener("dragover", (event) => {
  if (!event.dataTransfer?.types?.includes("Files")) return;
  event.preventDefault();
  event.stopPropagation();
  dropZone.classList.add("is-over");
});
dropZone?.addEventListener("dragleave", (event) => {
  if (event.currentTarget.contains(event.relatedTarget)) return;
  dropZone.classList.remove("is-over");
});
dropZone?.addEventListener("drop", (event) => {
  event.preventDefault();
  event.stopPropagation();
  dragDepth = 0;
  dropZone.classList.remove("is-over");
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
      window.location.href = `/api/admin/folders/${contextMenu.dataset.folderId}/download`;
      return;
    }
    if (href) window.location.href = href;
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
  if (payload) window.location.reload();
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
  if (payload) window.location.reload();
});

document.querySelectorAll("[data-testid='move-target']").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelectorAll("[data-testid='move-target']").forEach((other) => other.classList.remove("is-selected"));
    button.classList.add("is-selected");
  });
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

document.querySelectorAll("[data-tree-toggle]").forEach((button) => {
  button.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    const item = button.closest("[data-testid='tree-item']");
    const depth = Number(item?.dataset.depth || 0);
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
  });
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
    if (selected.length === 1 && selected[0].dataset.href) window.location.href = selected[0].dataset.href;
  }
});

overlay?.querySelector("p") && (overlay.querySelector("p").textContent = `Отпустите, чтобы загрузить в «${currentName}»`);
