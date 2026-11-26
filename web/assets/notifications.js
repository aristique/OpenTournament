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
  let loading = false;
  let before = null;
  let unread = 0;
  const pendingReads = new Map();

  function reset() {
    version += 1;
    loading = false;
    list.replaceChildren();
    before = null;
    unread = 0;
    pendingReads.clear();
    onCount(0);
    message.textContent = "";
    older.hidden = true;
    older.disabled = false;
  }

  function markDisplayedRead(entry) {
    const button = entry.querySelector("button");
    const hadFocus = entry.contains(document.activeElement);
    button.remove();
    entry.classList.remove("notification-unread");
    if (hadFocus) entry.querySelector("a").focus();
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
    const correction = item.match_correction;
    const match = item.match_ready || correction;
    if (correction) {
      summary.textContent = `Счёт исправлен · ${match.match_id} · BO${match.best_of}`;
    } else if (match) {
      summary.textContent = `Матч готов · ${match.match_id} · BO${match.best_of}`;
    } else {
      summary.textContent = decision
        ? `${decisionLabels[decision.decision]} · ${decision.team_name}`
        : (item.champion_name ? `Победитель — ${item.champion_name}` : "Турнир завершён.");
    }
    entry.append(link, summary);
    if (match) {
      entry.append(Object.assign(document.createElement("p"), {
        className: "muted small",
        textContent: `${match.left_team_name} — ${match.right_team_name}`,
      }));
    }
    if (correction) {
      const before = correction.previous_result;
      const after = correction.result;
      const score = document.createElement("p");
      score.className = "muted small";
      score.textContent = `${before.left_score}:${before.right_score} → ${after.left_score}:${after.right_score}`;
      entry.append(score);
    }
    const reasonText = correction?.result.reason || decision?.reason;
    if (reasonText) {
      const reason = document.createElement("p");
      reason.className = "muted small";
      reason.textContent = reasonText;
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
          loading = false;
          const displayed = list.querySelector(`[data-notification-id="${CSS.escape(item.id)}"]`);
          if (displayed?.classList.contains("notification-unread")) {
            markDisplayedRead(displayed);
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

  function renderPage(page, earlier) {
    const displayed = new Map(Array.from(list.children, (entry) => [entry.dataset.notificationId, entry]));
    if (earlier) {
      for (const item of page.items) {
        if (!displayed.has(item.id)) list.append(row(item));
      }
      before = page.next_before;
      return;
    }

    // Keep the loaded older pages when the latest page still overlaps them.
    // If the entire page is new, start paging from it to avoid skipping entries.
    const lastMatch = page.items.findLast((item) => displayed.has(item.id));
    if (!lastMatch) {
      list.replaceChildren(...page.items.map(row));
      before = page.next_before;
      return;
    }

    let next = displayed.get(lastMatch.id).nextElementSibling;
    for (const item of page.items.toReversed()) {
      const entry = displayed.get(item.id);
      if (entry) {
        if (item.read_at && entry.classList.contains("notification-unread")) markDisplayedRead(entry);
        next = entry;
      } else {
        next = list.insertBefore(row(item), next);
      }
    }
  }

  async function load({ earlier = false, quiet = false } = {}) {
    const session = getSession();
    if (!session || (earlier && !before) || (quiet && loading)) return;
    const current = ++version;
    loading = true;
    const path = "/api/v1/notifications" + (earlier ? `?before=${before}` : "");
    if (!quiet) {
      message.textContent = "Загружаем уведомления…";
      older.disabled = true;
    }
    try {
      const page = await request(path);
      if (getSession() !== session || current !== version) return;
      unread = page.unread_count;
      onCount(unread);
      const hadItems = list.childElementCount > 0;
      renderPage(page, earlier);
      older.hidden = !before;
      const hasItems = list.childElementCount > 0;
      if (!quiet || hadItems !== hasItems) {
        const status = hasItems ? "" : "Уведомлений пока нет.";
        if (message.textContent !== status) message.textContent = status;
      }
    } catch (error) {
      if (getSession() === session && current === version && (!quiet || error.status === 401)) {
        onError(error, "notification-message");
      }
    } finally {
      if (current === version) {
        loading = false;
        older.disabled = false;
      }
    }
  }

  older.addEventListener("click", () => load({ earlier: true }));

  return { load, reset };
}
