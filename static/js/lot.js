const root = document.querySelector("[data-testid='app']");
const lotId = root?.dataset.lotId;
const pollMs = Number(root?.dataset.pollMs || 2000);
let endsAt = Date.parse(root?.dataset.endsAt || "");

function setText(selector, value) {
  const node = document.querySelector(selector);
  if (node && value != null) node.textContent = value;
  return node;
}

function renderCountdown() {
  const node = document.querySelector("[data-testid='lot-countdown']");
  if (!node || Number.isNaN(endsAt)) return;
  const seconds = Math.max(0, Math.floor((endsAt - Date.now()) / 1000));
  node.dataset.secondsLeft = String(seconds);
  node.textContent = formatRemaining(seconds);
}

function formatRemaining(seconds) {
  if (seconds <= 0) return "Завершён";
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const secs = seconds % 60;
  if (days > 0) return `${days} д ${hours} ч`;
  if (hours > 0) return `${hours} ч ${minutes} мин`;
  if (minutes > 0) return `${minutes} мин ${secs} с`;
  return `${secs} с`;
}

function renderBids(bids) {
  const list = document.querySelector("[data-testid='bids-list']");
  if (!list) return;
  list.replaceChildren();
  for (const bid of bids || []) {
    const item = document.createElement("li");
    item.dataset.testid = "bid-item";
    item.dataset.bidId = String(bid.id);
    item.dataset.mine = bid.is_mine ? "true" : "false";
    const name = document.createElement("span");
    name.dataset.testid = "bid-bidder";
    name.textContent = bid.bidder_name;
    const amount = document.createElement("span");
    amount.dataset.testid = "bid-amount";
    amount.dataset.amount = String(bid.amount);
    amount.textContent = bid.amount_display;
    const time = document.createElement("time");
    time.dataset.testid = "bid-time";
    time.dateTime = bid.created_at;
    time.textContent = bid.created_at_display;
    item.append(name, amount, time);
    list.append(item);
  }
  const empty = document.querySelector("[data-testid='bids-empty']");
  if (empty) empty.hidden = Boolean(bids && bids.length);
}

function applyLot(lot) {
  const price = setText("[data-testid='current-price']", lot.current_price_display);
  if (price) price.dataset.amount = String(lot.current_price);
  const minBid = setText("[data-testid='min-bid']", lot.min_bid_display);
  if (minBid) minBid.dataset.amount = String(lot.min_bid);
  setText("[data-testid='price-label']", lot.price_label);
  const status = document.querySelector("[data-testid='lot-status']");
  if (status) {
    status.dataset.status = lot.status;
    status.textContent = lot.status_label;
  }
  const leader = document.querySelector("[data-testid='lot-leader']");
  if (leader) {
    leader.dataset.leaderId = lot.leader_id || "";
    leader.textContent = lot.leader_name || "Лидер ещё не определился";
  }
  const winner = document.querySelector("[data-testid='lot-winner']");
  if (winner) {
    winner.dataset.winnerId = lot.leader_id || "";
    winner.hidden = lot.status !== "finished";
    winner.textContent = lot.leader_name ? `Победитель: ${lot.leader_name}` : "Нет ставок";
  }
  const closed = document.querySelector("[data-testid='bid-closed']");
  if (closed) closed.hidden = lot.status !== "finished";
  if (lot.status === "finished") {
    document.querySelector("[data-testid='bid-form']")?.remove();
  }
  if (lot.ends_at) {
    endsAt = Date.parse(lot.ends_at);
    root.dataset.endsAt = lot.ends_at;
  }
  renderBids(lot.bids);
  renderCountdown();
}

async function poll() {
  if (!lotId) return;
  const status = document.querySelector("[data-testid='live-status']");
  try {
    const response = await fetch(`/api/lots/${lotId}/live`, { headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error("live");
    applyLot(await response.json());
    if (status) {
      status.dataset.state = "live";
      status.textContent = "Обновлено только что";
    }
  } catch (_error) {
    if (status) {
      status.dataset.state = "error";
      status.textContent = "Нет связи";
    }
  }
}

document.querySelector("[data-testid='bid-form']")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const spinner = form.querySelector("[data-testid='bid-spinner']");
  const error = form.querySelector("[data-testid='bid-error']");
  if (spinner) spinner.hidden = false;
  form.dataset.saving = "true";
  const amount = form.querySelector("[data-testid='bid-amount']").value;
  const response = await fetch(`/api/lots/${lotId}/bids`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
      "X-CSRF-Token": csrfToken(),
    },
    body: JSON.stringify({ amount }),
  });
  const payload = await response.json();
  if (spinner) spinner.hidden = true;
  form.dataset.saving = "false";
  if (!response.ok) {
    if (error) {
      error.hidden = false;
      error.textContent = payload.detail || "Ставка не принята";
    }
    if (payload.fields && payload.fields.amount) {
      let field = form.querySelector("[data-testid='error-amount']");
      if (!field) {
        field = document.createElement("p");
        field.className = "field-error";
        field.dataset.testid = "error-amount";
        form.querySelector("[data-testid='bid-amount']").insertAdjacentElement("afterend", field);
      }
      field.textContent = payload.fields.amount;
    }
    showToast(payload.detail || "Ставка не принята", "error");
    return;
  }
  if (error) error.hidden = true;
  applyLot(payload.lot);
  showToast("Ставка принята", "success");
});

renderCountdown();
setInterval(renderCountdown, 1000);
if (lotId) {
  poll();
  setInterval(poll, pollMs);
}
