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

function uploadFiles(fileList) {
  const files = Array.from(fileList || []).filter(Boolean);
  if (!files.length) return;
  const body = new FormData();
  body.append("csrf_token", filesCsrf());
  files.forEach((file) => body.append("files", file));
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

const dropzone = document.querySelector("[data-testid='files-dropzone']");
const input = document.querySelector("[data-testid='files-input']");

dropzone?.addEventListener("submit", (event) => {
  event.preventDefault();
  uploadFiles(input?.files);
});

input?.addEventListener("change", () => {
  if (input.files && input.files.length) uploadFiles(input.files);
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
    dropzone.classList.remove("is-over");
  });
});

dropzone?.addEventListener("drop", (event) => {
  uploadFiles(event.dataTransfer?.files);
});

document.querySelectorAll("[data-testid='file-delete']").forEach((button) => {
  button.addEventListener("click", async () => {
    const name = button.dataset.fileName || "файл";
    if (!window.confirm(`Удалить «${name}»?`)) return;
    const response = await fetch(`/api/admin/files/${button.dataset.fileId}`, {
      method: "DELETE",
      headers: { Accept: "application/json", "X-CSRF-Token": filesCsrf() },
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      showToast(payload.detail || "Не удалось удалить", "error");
      return;
    }
    button.closest("[data-testid='file-item']")?.remove();
    if (payload.total_bytes != null) paintQuota(payload.total_bytes, payload.quota_bytes);
    const list = document.querySelector("[data-testid='files-list']");
    if (list && !list.querySelector("[data-testid='file-item']")) {
      const empty = document.createElement("p");
      empty.className = "empty";
      empty.dataset.testid = "files-empty";
      empty.textContent = "Файлов пока нет.";
      list.append(empty);
    }
    showToast("Файл удалён", "success");
  });
});
