document.querySelector("[data-testid='profile-form']")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const spinner = form.querySelector("[data-testid='profile-spinner']");
  if (spinner) spinner.hidden = false;
  form.dataset.saving = "true";
  const body = {
    display_name: form.querySelector("[name='display_name']").value,
    current_password: form.querySelector("[name='current_password']").value,
    new_password: form.querySelector("[name='new_password']").value,
  };
  const response = await fetch("/api/users/me", {
    method: "PATCH",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
      "X-CSRF-Token": csrfToken(),
    },
    body: JSON.stringify(body),
  });
  const payload = await response.json();
  if (spinner) spinner.hidden = true;
  form.dataset.saving = "false";
  if (!response.ok) {
    showToast(payload.detail || "Не сохранилось", "error");
    let box = form.querySelector("[data-testid='form-error']");
    if (!payload.fields || !Object.keys(payload.fields).length) {
      if (!box) {
        box = document.createElement("p");
        box.className = "form-error";
        box.dataset.testid = "form-error";
        form.prepend(box);
      }
      box.textContent = payload.detail || "";
    }
    for (const [field, message] of Object.entries(payload.fields || {})) {
      let node = form.querySelector(`[data-testid='error-${field}']`);
      if (!node) {
        node = document.createElement("p");
        node.className = "field-error";
        node.dataset.testid = `error-${field}`;
        form.querySelector(`[name='${field}']`)?.insertAdjacentElement("afterend", node);
      }
      node.textContent = message;
    }
    return;
  }
  const nav = document.querySelector("[data-testid='nav-user']");
  if (nav) nav.textContent = payload.user.display_name;
  showToast("Профиль сохранён", "success");
});
