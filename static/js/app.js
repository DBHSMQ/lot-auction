function csrfToken() {
  const match = document.cookie.match(/(?:^|; )lot_csrf=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : "";
}

function showToast(message, variant) {
  const container = document.querySelector("[data-testid='toast-container']");
  if (!container) return;
  const toast = document.createElement("div");
  toast.className = "toast";
  toast.dataset.testid = "toast";
  toast.dataset.variant = variant || "info";
  toast.setAttribute("role", "status");
  toast.textContent = message;
  container.append(toast);
}

document.querySelector("[data-testid='nav-toggle']")?.addEventListener("click", (event) => {
  const nav = document.querySelector("[data-testid='nav']");
  const open = nav.classList.toggle("is-open");
  event.currentTarget.setAttribute("aria-expanded", open ? "true" : "false");
});

document.querySelectorAll("details.header-menu").forEach((menu) => {
  const summary = menu.querySelector("summary");
  menu.addEventListener("toggle", () => {
    if (menu.open) {
      document.querySelectorAll("details.header-menu").forEach((other) => {
        if (other !== menu) other.open = false;
      });
    }
    if (summary) summary.setAttribute("aria-expanded", menu.open ? "true" : "false");
  });
});

document.addEventListener("click", (event) => {
  if (event.target.closest("details.header-menu")) return;
  document.querySelectorAll("details.header-menu[open]").forEach((menu) => {
    menu.open = false;
  });
});

document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  const open = document.querySelector("details.header-menu[open]");
  if (!open) return;
  open.open = false;
  open.querySelector("summary")?.focus();
});

document.querySelectorAll("[data-watch-form]").forEach((form) => {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const lotId = form.dataset.lotId;
    const response = await fetch(`/api/watchlist/${lotId}/toggle`, {
      method: "POST",
      headers: { "X-CSRF-Token": csrfToken(), Accept: "application/json" },
    });
    if (response.status === 401) {
      window.location.href = `/login?next=${encodeURIComponent(window.location.pathname)}`;
      return;
    }
    const payload = await response.json();
    if (!response.ok) {
      showToast(payload.detail || "Не получилось", "error");
      return;
    }
    const button = form.querySelector("[data-testid='watch-toggle']");
    button.dataset.watching = payload.watching ? "true" : "false";
    button.textContent = payload.watching ? "В избранном" : "В избранное";
    showToast(payload.watching ? "Добавлено в избранное" : "Убрано из избранного", "success");
  });
});

document.querySelectorAll("[data-favorite-form]").forEach((form) => {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const listingId = form.dataset.listingId;
    const response = await fetch(`/api/favorites/${listingId}/toggle`, {
      method: "POST",
      headers: { "X-CSRF-Token": csrfToken(), Accept: "application/json" },
    });
    if (response.status === 401) {
      window.location.href = `/login?next=${encodeURIComponent(window.location.pathname + window.location.search)}`;
      return;
    }
    const payload = await response.json();
    if (!response.ok) {
      showToast(payload.detail || "Не получилось", "error");
      return;
    }
    const button = form.querySelector("[data-testid='favorite-toggle']");
    button.dataset.favorited = payload.favorited ? "true" : "false";
    button.textContent = payload.favorited ? "В избранном" : "В избранное";
    showToast(payload.favorited ? "Объявление в избранном" : "Убрано из избранного", "success");
  });
});
