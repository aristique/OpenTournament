import { request } from "./api.js";

const dateFormat = new Intl.DateTimeFormat("ru", { dateStyle: "short", timeStyle: "short" });

export function setupChat({ getSession, expireSession }) {
  const $ = (id) => document.getElementById(id);
  const dialog = $("chat-dialog");
  const list = $("chat-history");
  const input = $("chat-text");
  const status = $("chat-status");
  const older = $("chat-older");
  const latest = $("chat-latest");
  const send = $("chat-send");
  let active = null;

  const isOpen = (chat) => active === chat && dialog.open && getSession() === chat.session;

  function updateControls(chat) {
    input.disabled = !chat.ready || chat.expired;
    send.disabled = input.disabled || chat.sending || chat.reading || Boolean(chat.before);
    older.hidden = !chat.nextBefore || chat.expired;
    latest.hidden = !chat.before || chat.expired;
    older.disabled = latest.disabled = chat.reading;
  }

  function open(kind, title) {
    const session = getSession();
    if (!session || dialog.open) return null;
    const chat = { kind, session, records: [] };
    active = chat;
    $("chat-type").textContent = kind === "direct" ? "Личный чат" : "Командный чат";
    $("chat-title").textContent = title;
    $("chat-expiry").textContent = kind === "teams" ? "Сообщения хранятся 7 дней." : "";
    $("chat-form").reset();
    list.replaceChildren();
    status.textContent = "Загружаем переписку…";
    updateControls(chat);
    dialog.showModal();
    return chat;
  }

  function handleError(chat, error) {
    if (!isOpen(chat)) return;
    if (error.status === 401) {
      expireSession();
      return;
    }
    if (error.code === "chat_not_found") {
      chat.expired = true;
      list.replaceChildren();
      $("chat-expiry").textContent = "";
    }
    status.textContent = error.message;
    updateControls(chat);
  }

  function render(chat, page, forceScroll) {
    if (page.expires_at) {
      $("chat-expiry").textContent = `Доступен до ${dateFormat.format(new Date(page.expires_at))}`;
    }
    const records = page.messages;
    if (records.length === chat.records.length &&
        records.every((item, index) => item.id === chat.records[index].id)) return;

    const nearBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 28;
    const offset = list.scrollTop;
    list.replaceChildren(...records.map((item) => {
      const row = document.createElement("li");
      row.className = item.author_id === chat.session.user.id ? "chat-message own-message" : "chat-message";
      const meta = document.createElement("div");
      meta.className = "chat-message-meta";
      const name = document.createElement("strong");
      name.textContent = item.author_id === chat.session.user.id ? "Ты" : item.author_name;
      const time = document.createElement("time");
      time.dateTime = item.created_at;
      time.textContent = dateFormat.format(new Date(item.created_at));
      const text = document.createElement("p");
      text.textContent = item.text;
      meta.append(name, time);
      row.append(meta, text);
      return row;
    }));
    chat.records = records;
    list.scrollTop = forceScroll || nearBottom ? list.scrollHeight : offset;
  }

  async function refresh(chat, before = chat.before, forceScroll = false) {
    if (!isOpen(chat) || chat.reading || chat.expired || !chat.path) return;
    chat.reading = true;
    updateControls(chat);
    try {
      const page = await request(chat.path + (before ? `?before=${before}` : ""));
      if (!isOpen(chat)) return;
      chat.before = before;
      chat.nextBefore = page.next_before;
      chat.ready = true;
      render(chat, page, forceScroll);
      status.textContent = page.messages.length ? "" : "Сообщений пока нет.";
    } catch (error) {
      if (error.code === "message_cursor_missing" && isOpen(chat)) {
        chat.before = null;
        chat.reading = false;
        await refresh(chat, null, true);
      } else handleError(chat, error);
    } finally {
      chat.reading = false;
      if (isOpen(chat)) updateControls(chat);
    }
  }

  async function openDirect(friend) {
    const chat = open("direct", friend.display_name);
    if (!chat) return;
    try {
      const conversation = await request("/api/v1/chats/direct", {
        method: "POST", body: { friend_id: friend.id }, csrf: chat.session.csrf_token,
      });
      if (!isOpen(chat)) return;
      chat.path = `/api/v1/chats/direct/${conversation.id}/messages`;
      await refresh(chat);
    } catch (error) {
      handleError(chat, error);
    }
  }

  function openTeam(team) {
    const chat = open("teams", team.name);
    if (!chat) return;
    chat.path = `/api/v1/chats/teams/${team.id}/messages`;
    refresh(chat);
  }

  $("chat-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const chat = active;
    const text = input.value.trim();
    if (!chat || !chat.ready || chat.expired || chat.sending || chat.reading || chat.before || !text) return;
    chat.sending = true;
    updateControls(chat);
    try {
      await request(chat.path, {
        method: "POST", body: { text }, csrf: chat.session.csrf_token,
      });
      if (!isOpen(chat)) return;
      if (input.value.trim() === text) input.value = "";
      await refresh(chat, null, true);
    } catch (error) {
      handleError(chat, error);
    } finally {
      chat.sending = false;
      if (isOpen(chat)) updateControls(chat);
    }
  });

  older.addEventListener("click", () => refresh(active, active.nextBefore, true));
  latest.addEventListener("click", () => refresh(active, null, true));
  dialog.addEventListener("close", () => {
    if (!dialog.open) active = null;
  });
  function poll() {
    if (active && dialog.open && !active.sending && !document.hidden) refresh(active);
  }
  window.setInterval(poll, 5000);
  document.addEventListener("visibilitychange", poll);

  return { openDirect, openTeam, close: () => dialog.close() };
}
