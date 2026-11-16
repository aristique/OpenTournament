import { request } from "./api.js";

const $ = (id) => document.getElementById(id);
const decisionLabels = {
  accept: "Заявка принята",
  reject: "Заявка отклонена",
  revoke: "Допуск отозван",
};

export function setupNotifications({ getSession, onCount, onError }) {
  const list = $("notification-list");
  const message = $("notification-message");
  const older = $("notification-older");
  let version = 0;
  let before = null;
  let unread = 0;
  const pendingReads = new Map();

  function reset() {
    version += 1;
    list.replaceChildren();
    before = null;
    unread = 0;
    pendingReads.clear();
    onCount(0);
    message.textContent = "";
    older.hidden = true;
  }

  function row(item) {
    const entry = document.createElement("li");
    entry.className = "notification-row";
    entry.dataset.notificationId = item.id;
    const link = document.createElement("a");
    link.href = `/tournaments/${item.tournament_id}`;
    link.dataset.route = "";
    link.className = "invitation-team-link";
    link.textContent = item.tournament_name;
    const summary = document.createElement("p");
    summary.className = "muted small";
    const decision = item.entry_decision;
    summary.textContent = decision
      ? `${decisionLabels[decision.decision]} · ${decision.team_name}`
      : (item.champion_name ? `Победитель — ${item.champion_name}` : "Турнир завершён.");
    entry.append(link, summary);
    if (decision?.reason) {
      const reason = document.createElement("p");
      reason.className = "muted small";
      reason.textContent = decision.reason;
      entry.append(reason);
    }
    if (!item.read_at) {
      entry.classList.add("notification-unread");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "button button-quiet button-small";
      button.textContent = "Отметить прочитанным";
      button.addEventListener("click", async () => {
        const session = getSession();
        if (!session || pendingReads.has(item.id)) return;
        pendingReads.set(item.id, session);
        button.disabled = true;
        try {
          await request(`/api/v1/notifications/${item.id}/read`, {
            method: "PUT", body: {}, csrf: session.csrf_token,
          });
          if (getSession() !== session) return;
          // Invalidate any read of the inbox that started before the mark was saved.
          version += 1;
          const displayed = list.querySelector(`[data-notification-id="${CSS.escape(item.id)}"]`);
          if (displayed?.classList.contains("notification-unread")) {
            const hadFocus = displayed.contains(document.activeElement);
            displayed.querySelector("button").remove();
            displayed.classList.remove("notification-unread");
            if (hadFocus) displayed.querySelector("a").focus();
            unread = Math.max(0, unread - 1);
            onCount(unread);
          } else if (!displayed) {
            await load({ quiet: true });
          }
          older.disabled = false;
          message.textContent = "";
        } catch (error) {
          if (getSession() === session) onError(error, "notification-message");
        } finally {
          if (pendingReads.get(item.id) === session) pendingReads.delete(item.id);
          button.disabled = false;
        }
      });
      entry.append(button);
    }
    return entry;
  }

  async function load({ earlier = false, quiet = false } = {}) {
    const session = getSession();
    if (!session || (earlier && !before)) return;
    const current = ++version;
    const path = "/api/v1/notifications" + (earlier ? `?before=${before}` : "");
    if (!quiet) message.textContent = "Загружаем уведомления…";
    older.disabled = true;
    try {
      const page = await request(path);
      if (getSession() !== session || current !== version) return;
      unread = page.unread_count;
      onCount(unread);
      before = page.next_before;
      const entries = page.items.map(row);
      if (earlier) list.append(...entries);
      else list.replaceChildren(...entries);
      older.hidden = !before;
      message.textContent = list.childElementCount ? "" : "Уведомлений пока нет.";
    } catch (error) {
      if (getSession() === session && current === version && (!quiet || error.status === 401)) {
        onError(error, "notification-message");
      }
    } finally {
      if (current === version) older.disabled = false;
    }
  }

  function poll() {
    if (!document.hidden && $("inbox").hidden) load({ quiet: true });
  }
  older.addEventListener("click", () => load({ earlier: true }));
  document.addEventListener("visibilitychange", poll);
  window.setInterval(poll, 15000);

  return { load, reset };
}
