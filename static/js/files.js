const page = document.querySelector("[data-testid='files-page']");
const currentFolder = page?.dataset.folderId || "";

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

function setProgress(ratio) {
  const box = document.querySelector("[data-testid='files-upload-progress']");
  if (!box) return;
  box.hidden = false;
  const bar = box.querySelector(".quota-bar");
  if (bar) bar.style.width = `${Math.round(Math.max(0, Math.min(1, ratio)) * 100)}%`;
}

function uploadEntries(entries) {
  const ready = (entries || []).filter((entry) => entry && entry.file);
  if (!ready.length) return;
  const body = new FormData();
  body.append("csrf_token", filesCsrf());
  if (currentFolder) body.append("folder_id", currentFolder);
  ready.forEach((entry) => {
    body.append("files", entry.file, entry.file.name);
    body.append("paths", entry.path || entry.file.name);
  });
  const xhr = new XMLHttpRequest();
  xhr.open("POST", "/api/admin/files");
  xhr.setRequestHeader("X-CSRF-Token", filesCsrf());
  xhr.setRequestHeader("Accept", "application/json");
  xhr.upload.addEventListener("progress", (event) => {
    if (event.lengthComputable) setProgress(event.loaded / event.total);
  });
  xhr.addEventListener("load", () => {
    let payload = {};
    try {
      payload = JSON.parse(xhr.responseText || "{}");
    } catch (_error) {
      payload = {};
    }
    if (xhr.status < 200 || xhr.status >= 300) {
      showToast(payload.detail || "Не удалось загрузить", "error");
      const box = document.querySelector("[data-testid='files-upload-progress']");
      if (box) box.hidden = true;
      return;
    }
    if (payload.total_bytes != null) paintQuota(payload.total_bytes, payload.quota_bytes);
    window.location.reload();
  });
  xhr.addEventListener("error", () => showToast("Не удалось загрузить", "error"));
  setProgress(0);
  xhr.send(body);
}

function readAll(reader) {
  return new Promise((resolve, reject) => {
    const all = [];
    const next = () => {
      reader.readEntries((entries) => {
        if (!entries.length) {
          resolve(all);
          return;
        }
        all.push(...entries);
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
  for (const child of children) {
    nested.push(...(await readEntry(child, `${prefix}${entry.name}/`)));
  }
  return nested;
}

const dropzone = document.querySelector("[data-testid='files-dropzone']");
const input = document.querySelector("[data-testid='files-input']");
const folderInput = document.querySelector("[data-testid='files-upload-folder']");

dropzone?.addEventListener("submit", (event) => {
  event.preventDefault();
  uploadEntries(Array.from(input?.files || []).map((file) => ({ file, path: file.name })));
});

input?.addEventListener("change", () => {
  uploadEntries(Array.from(input.files || []).map((file) => ({ file, path: file.name })));
});

folderInput?.addEventListener("change", () => {
  uploadEntries(
    Array.from(folderInput.files || []).map((file) => ({
      file,
      path: file.webkitRelativePath || file.name,
    })),
  );
});

["dragenter", "dragover"].forEach((name) => {
  dropzone?.addEventListener(name, (event) => {
    event.preventDefault();
    dropzone.classList.add("is-over");
  });
});

["dragleave", "drop"].forEach((name) => {
  dropzone?.addEventListener(name, (event) => {
    event.preventDefault();
    if (name === "dragleave") dropzone.classList.remove("is-over");
  });
});

dropzone?.addEventListener("drop", async (event) => {
  dropzone.classList.remove("is-over");
  const items = event.dataTransfer?.items ? Array.from(event.dataTransfer.items) : [];
  const entries = items.map((item) => item.webkitGetAsEntry?.()).filter(Boolean);
  if (entries.length) {
    const collected = [];
    for (const entry of entries) collected.push(...(await readEntry(entry, "")));
    uploadEntries(collected);
    return;
  }
  uploadEntries(Array.from(event.dataTransfer?.files || []).map((file) => ({ file, path: file.name })));
});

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
  const { files, folders } = selectedItems();
  if (bar) bar.hidden = files.length + folders.length === 0;
}

let lastCheck = null;
document.querySelectorAll("[data-testid='item-checkbox']").forEach((box) => {
  box.addEventListener("click", (event) => {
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

document.querySelector("[data-testid='select-all']")?.addEventListener("change", (event) => {
  document.querySelectorAll("[data-testid='item-checkbox']").forEach((box) => {
    box.checked = event.currentTarget.checked;
  });
  updateBulk();
});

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

document.querySelector("[data-testid='folder-create']")?.addEventListener("click", () => {
  const panel = document.querySelector("[data-testid='folder-create-panel']");
  if (panel) panel.hidden = false;
  document.querySelector("[data-testid='folder-name-input']")?.focus();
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

document.querySelector("[data-testid='sort-select']")?.addEventListener("change", (event) => {
  const url = new URL(window.location.href);
  url.searchParams.set("sort", event.currentTarget.value);
  window.location.href = url.toString();
});

const viewKey = "lot-files-view";
const list = document.querySelector("[data-testid='files-list']");
const viewButton = document.querySelector("[data-testid='view-toggle']");

function applyView(mode) {
  if (list) list.dataset.view = mode;
  if (viewButton) {
    viewButton.textContent = mode === "grid" ? "Список" : "Плитка";
    viewButton.setAttribute("aria-pressed", mode === "grid" ? "true" : "false");
  }
}

applyView(window.localStorage.getItem(viewKey) === "grid" ? "grid" : "list");
viewButton?.addEventListener("click", () => {
  const next = list?.dataset.view === "grid" ? "list" : "grid";
  window.localStorage.setItem(viewKey, next);
  applyView(next);
});

document.querySelectorAll("[data-testid='item-menu']").forEach((button) => {
  button.addEventListener("click", (event) => {
    event.stopPropagation();
    const menu = button.parentElement?.querySelector(".entry-menu");
    document.querySelectorAll(".entry-menu").forEach((other) => {
      if (other !== menu) other.hidden = true;
    });
    if (menu) menu.hidden = !menu.hidden;
  });
});

document.addEventListener("click", () => {
  document.querySelectorAll(".entry-menu").forEach((menu) => {
    menu.hidden = true;
  });
});

let moveSelection = { files: [], folders: [] };

function openMove(selection) {
  moveSelection = selection;
  const dialog = document.querySelector("[data-testid='move-dialog']");
  if (dialog) dialog.hidden = false;
}

document.querySelectorAll("[data-testid='item-move']").forEach((button) => {
  button.addEventListener("click", () => {
    const row = button.closest("[data-kind]");
    if (!row) return;
    if (row.dataset.kind === "folder") openMove({ files: [], folders: [Number(row.dataset.folderId)] });
    else openMove({ files: [Number(row.dataset.fileId)], folders: [] });
  });
});

document.querySelector("[data-testid='bulk-move']")?.addEventListener("click", () => openMove(selectedItems()));

document.querySelectorAll("[data-testid='move-target']").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelectorAll("[data-testid='move-target']").forEach((other) => other.classList.remove("is-selected"));
    button.classList.add("is-selected");
  });
});

document.querySelector("[data-testid='move-submit']")?.addEventListener("click", async () => {
  const target = document.querySelector("[data-testid='move-target'].is-selected");
  if (!target) {
    showToast("Выберите папку", "error");
    return;
  }
  const folderId = target.dataset.folderId ? Number(target.dataset.folderId) : null;
  const payload = await apiJson("/api/admin/items/move", "POST", {
    file_ids: moveSelection.files,
    folder_ids: moveSelection.folders,
    folder_id: folderId,
  });
  if (payload) window.location.reload();
});

document.querySelectorAll("[data-testid='item-rename']").forEach((button) => {
  button.addEventListener("click", async () => {
    const row = button.closest("[data-kind]");
    if (!row) return;
    const current = row.dataset.name || "";
    const name = window.prompt("Новое имя", current);
    if (!name || name === current) return;
    const url = row.dataset.kind === "folder" ? `/api/admin/folders/${row.dataset.folderId}` : `/api/admin/files/${row.dataset.fileId}`;
    const payload = await apiJson(url, "PATCH", { name });
    if (payload) window.location.reload();
  });
});

async function removeRow(row) {
  if (!row) return;
  if (row.dataset.kind === "folder") {
    const files = row.dataset.filesCount || "0";
    const folders = row.dataset.foldersCount || "0";
    const name = row.dataset.name || "папку";
    if (!window.confirm(`Удалить папку «${name}»? Будут удалены файлы: ${files}, подпапки: ${folders}.`)) return;
    const payload = await apiJson(`/api/admin/folders/${row.dataset.folderId}`, "DELETE", {});
    if (payload) window.location.reload();
    return;
  }
  const name = row.dataset.name || "файл";
  if (!window.confirm(`Удалить «${name}»?`)) return;
  const payload = await apiJson(`/api/admin/files/${row.dataset.fileId}`, "DELETE", {});
  if (payload) window.location.reload();
}

document.querySelectorAll("[data-testid='item-delete'], [data-testid='file-delete']").forEach((button) => {
  button.addEventListener("click", () => removeRow(button.closest("[data-kind]")));
});

document.querySelector("[data-testid='bulk-delete']")?.addEventListener("click", async () => {
  const { files, folders } = selectedItems();
  if (!files.length && !folders.length) return;
  if (!window.confirm(`Удалить выбранное? Файлов: ${files.length}, папок: ${folders.length}. Папки удаляются вместе с содержимым.`)) return;
  for (const id of files) {
    const payload = await apiJson(`/api/admin/files/${id}`, "DELETE", {});
    if (!payload) return;
  }
  for (const id of folders) {
    const payload = await apiJson(`/api/admin/folders/${id}`, "DELETE", {});
    if (!payload) return;
  }
  window.location.reload();
});

document.querySelector("[data-testid='bulk-download']")?.addEventListener("click", async () => {
  const { files, folders } = selectedItems();
  const response = await fetch("/api/admin/items/download", {
    method: "POST",
    headers: {
      Accept: "application/zip",
      "Content-Type": "application/json",
      "X-CSRF-Token": filesCsrf(),
    },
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

document.querySelectorAll("[data-kind]").forEach((row) => {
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
    if (event.dataTransfer?.types?.includes("application/x-lot-items")) {
      event.preventDefault();
      target.classList.add("is-drop");
    }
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
