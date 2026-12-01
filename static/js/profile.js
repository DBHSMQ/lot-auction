function initialsOf(name) {
  const parts = String(name || "").split(/\s+/).filter(Boolean);
  if (!parts.length) return "?";
  return (parts[0][0] + (parts[1] ? parts[1][0] : "")).toUpperCase();
}

function paintAvatar(url, name) {
  const preview = document.querySelector("[data-testid='profile-avatar-preview']");
  if (preview) {
    preview.replaceChildren();
    if (url) {
      const img = document.createElement("img");
      img.className = "avatar avatar-lg";
      img.alt = "";
      img.src = `${url}${url.includes("?") ? "&" : "?"}v=${Date.now()}`;
      preview.append(img);
    } else {
      const fallback = document.createElement("span");
      fallback.className = "avatar avatar-lg";
      fallback.setAttribute("aria-hidden", "true");
      fallback.textContent = initialsOf(name);
      preview.append(fallback);
    }
    preview.dataset.hasAvatar = url ? "true" : "false";
  }
  const nav = document.querySelector("[data-testid='nav-avatar']");
  if (nav && nav.parentNode) {
    const next = url ? document.createElement("img") : document.createElement("span");
    next.className = "avatar";
    next.dataset.testid = "nav-avatar";
    if (url) {
      next.alt = "";
      next.src = `${url}?v=${Date.now()}`;
    } else {
      next.setAttribute("aria-hidden", "true");
      next.textContent = initialsOf(name);
    }
    nav.parentNode.replaceChild(next, nav);
  }
  const button = document.querySelector("[data-testid='profile-avatar-delete']");
  if (button) button.hidden = !url;
}

function showFieldError(form, field, message) {
  let node = form.querySelector(`[data-testid='error-${field}']`);
  const anchor = form.querySelector(`[name='${field}']`);
  if (!node) {
    node = document.createElement("p");
    node.className = "field-error";
    node.dataset.testid = `error-${field}`;
    if (anchor) anchor.closest("label")?.insertAdjacentElement("afterend", node) || anchor.insertAdjacentElement("afterend", node);
    else form.prepend(node);
  }
  node.textContent = message;
}

document.querySelector("[data-testid='profile-avatar-input']")?.addEventListener("change", (event) => {
  const file = event.currentTarget.files && event.currentTarget.files[0];
  const preview = document.querySelector("[data-testid='profile-avatar-preview']");
  if (!file || !preview) return;
  const reader = new FileReader();
  reader.onload = () => {
    preview.replaceChildren();
    const img = document.createElement("img");
    img.className = "avatar avatar-lg";
    img.alt = "";
    img.src = String(reader.result || "");
    preview.append(img);
    preview.dataset.hasAvatar = "true";
  };
  reader.readAsDataURL(file);
});

document.querySelector("[data-testid='profile-avatar-delete']")?.addEventListener("click", async () => {
  const response = await fetch("/api/me/avatar", {
    method: "DELETE",
    headers: { Accept: "application/json", "X-CSRF-Token": csrfToken() },
  });
  const payload = await response.json();
  if (!response.ok) {
    showToast(payload.detail || "Не удалось удалить аватар", "error");
    return;
  }
  paintAvatar(null, payload.user.display_name);
  const input = document.querySelector("[data-testid='profile-avatar-input']");
  if (input) input.value = "";
  showToast("Аватар удалён", "success");
});

document.querySelector("[data-testid='profile-form']")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  form.querySelectorAll(".field-error, [data-testid='form-error']").forEach((node) => node.remove());
  const spinner = form.querySelector("[data-testid='profile-spinner']");
  if (spinner) spinner.hidden = false;
  form.dataset.saving = "true";
  const fileInput = form.querySelector("[name='avatar']");
  const file = fileInput && fileInput.files ? fileInput.files[0] : null;
  if (file) {
    const body = new FormData();
    body.append("avatar", file);
    body.append("csrf_token", csrfToken());
    const uploaded = await fetch("/api/me/avatar", {
      method: "POST",
      headers: { Accept: "application/json", "X-CSRF-Token": csrfToken() },
      body,
    });
    const uploadedPayload = await uploaded.json();
    if (!uploaded.ok) {
      if (spinner) spinner.hidden = true;
      form.dataset.saving = "false";
      const fields = uploadedPayload.fields || {};
      if (Object.keys(fields).length) {
        for (const [field, message] of Object.entries(fields)) showFieldError(form, field, message);
      } else {
        showToast(uploadedPayload.detail || "Аватар не сохранился", "error");
      }
      return;
    }
    paintAvatar(uploadedPayload.user.avatar_url, uploadedPayload.user.display_name);
    fileInput.value = "";
  }
  const response = await fetch("/api/me", {
    method: "PATCH",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
      "X-CSRF-Token": csrfToken(),
    },
    body: JSON.stringify({
      display_name: form.querySelector("[name='display_name']").value,
      phone: form.querySelector("[name='phone']").value,
      email: form.querySelector("[name='email']").value,
      contact_email: form.querySelector("[name='contact_email']").value,
      current_password: form.querySelector("[name='current_password']").value,
      new_password: form.querySelector("[name='new_password']").value,
    }),
  });
  const payload = await response.json();
  if (spinner) spinner.hidden = true;
  form.dataset.saving = "false";
  if (!response.ok) {
    showToast(payload.detail || "Не сохранилось", "error");
    const fields = payload.fields || {};
    if (!Object.keys(fields).length) {
      let box = form.querySelector("[data-testid='form-error']");
      if (!box) {
        box = document.createElement("p");
        box.className = "form-error";
        box.dataset.testid = "form-error";
        form.prepend(box);
      }
      box.textContent = payload.detail || "";
    }
    for (const [field, message] of Object.entries(fields)) showFieldError(form, field, message);
    return;
  }
  const user = payload.user;
  form.querySelector("[name='display_name']").value = user.display_name;
  form.querySelector("[name='phone']").value = user.phone || "";
  form.querySelector("[name='email']").value = user.email;
  form.querySelector("[name='contact_email']").value = user.contact_email || "";
  form.querySelector("[name='current_password']").value = "";
  form.querySelector("[name='new_password']").value = "";
  const nav = document.querySelector("[data-testid='nav-user']");
  if (nav) nav.textContent = user.display_name;
  paintAvatar(user.avatar_url, user.display_name);
  showToast("Профиль сохранён", "success");
});
