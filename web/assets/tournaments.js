import { request } from "./api.js";
import { renderBracket } from "./bracket.js";
import { setupScore } from "./score.js";
import { setupTournamentEntries } from "./tournament-entries.js";

const bracketLabels = {
  single_elimination: "Выбывание после поражения",
  double_elimination: "Верхняя и нижняя сетки",
};
const dateFormat = new Intl.DateTimeFormat("ru-RU", { dateStyle: "medium", timeStyle: "short" });
const $ = (id) => document.getElementById(id);

function localDateInput(instant) {
  const date = new Date(instant);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

function tournamentStatus(tournament) {
  if (tournament.status === "draft") return "Черновик";
  if (tournament.status === "cancelled") return "Турнир отменён";
  if (tournament.status === "cancelling") return "Отмена ожидает подтверждения";
  if (tournament.status === "completed") return "Турнир завершён";
  if (tournament.status === "starting") return "Запуск турнира";
  if (tournament.status === "in_progress") return "Турнир идёт";
  if (tournament.status === "registration_closed") return "Приём заявок закрыт";
  return Date.parse(tournament.registration_deadline) <= Date.now() ? "Срок регистрации истёк" : "Опубликован";
}

export function setupTournaments({ getSession, getGames, go, signIn, gameLabels }) {
  const entries = setupTournamentEntries(getSession);
  const score = setupScore({
    getSession,
    onSaved: (tournament) => {
      if (current === tournament) return loadBracket(tournament);
    },
  });
  const form = $("tournament-form");
  const submitButton = form.querySelector("button[type=submit]");
  let version = 0;
  let current = null;
  let editId = null;

  function updateGames() {
    const select = $("tournament-game");
    const previous = select.value || (editId && current?.game_code);
    const games = getGames();
    select.replaceChildren(...games.map((game) => new Option(game.name, game.code)));
    if (games.some((game) => game.code === previous)) select.value = previous;
    submitButton.disabled = games.length === 0 || form.getAttribute("aria-busy") === "true";
  }

  function renderCard(tournament) {
    const link = document.createElement("a");
    link.className = "tournament-card";
    link.href = `/tournaments/${tournament.id}`;
    link.dataset.route = "";
    link.dataset.status = tournament.status;
    const discipline = document.createElement("span");
    discipline.className = "tournament-card-game";
    const icon = document.createElement("img");
    icon.src = `/assets/games/${tournament.game_code}-logo.${tournament.game_code === "valorant" ? "svg" : "png"}`;
    icon.alt = "";
    discipline.append(icon, gameLabels[tournament.game_code] || tournament.game_code);
    const badge = document.createElement("span");
    badge.className = "tournament-status";
    badge.textContent = tournamentStatus(tournament);
    const title = document.createElement("h3");
    title.textContent = tournament.name;
    const details = document.createElement("p");
    details.className = "muted";
    details.textContent = `${tournament.team_capacity} команд · ${dateFormat.format(new Date(tournament.starts_at))}`;
    const rules = document.createElement("p");
    rules.className = "muted";
    rules.textContent = `${tournament.bracket_format === "double_elimination" ? "Верхняя и нижняя сетки" : "Выбывание после поражения"} · BO${tournament.match_best_of} / финал BO${tournament.final_best_of}`;
    link.append(discipline, title, badge, details, rules);
    return link;
  }

  async function loadList({ path, elementId, messageId, emptyMessage, drafts = false }, activeVersion) {
    const list = $(elementId);
    const message = $(messageId);
    list.replaceChildren();
    message.textContent = "Загрузка…";
    try {
      const tournaments = await request(path);
      if (activeVersion !== version) return;
      const visible = drafts ? tournaments.filter((item) => item.status === "draft") : tournaments;
      list.replaceChildren(...visible.map(renderCard));
      message.textContent = visible.length ? "" : emptyMessage;
    } catch (error) {
      if (activeVersion !== version) return;
      message.textContent = error.message;
    }
  }

  function showTournament(tournament) {
    current = tournament;
    $("tournament-message").textContent = "";
    $("tournament-content").hidden = false;
    $("tournament-name").textContent = tournament.name;
    $("tournament-status").textContent = tournamentStatus(tournament);
    $("tournament-status").dataset.status = tournament.status;
    $("jump-to-bracket").hidden = !["in_progress", "completed"].includes(tournament.status);
    $("jump-to-entries").hidden = tournament.status === "draft";
    $("tournament-description").textContent = tournament.description;
    $("tournament-description").hidden = !tournament.description;
    $("tournament-cancellation-reason").hidden = !tournament.cancellation_reason;
    $("tournament-cancellation-reason").textContent = tournament.cancellation_reason
      ? `Причина отмены: ${tournament.cancellation_reason}` : "";
    document.title = `${tournament.name} — OpenTournament`;
    const details = [
      ["Игра", gameLabels[tournament.game_code] || tournament.game_code],
      ["Формат сетки", bracketLabels[tournament.bracket_format]],
      ["Число команд", tournament.team_capacity],
      ["Обычные встречи", `BO${tournament.match_best_of}`],
      ["Финал", `BO${tournament.final_best_of}`],
      [`Регистрация до · ${dateFormat.resolvedOptions().timeZone}`, dateFormat.format(new Date(tournament.registration_deadline))],
      ["Плановое начало", dateFormat.format(new Date(tournament.starts_at))],
    ];
    $("tournament-settings").replaceChildren(...details.map(([label, value]) => {
      const block = document.createElement("div");
      const name = document.createElement("dt");
      const content = document.createElement("dd");
      name.textContent = label;
      content.textContent = value;
      block.append(name, content);
      return block;
    }));
    const isOwner = tournament.owner_id === getSession()?.user.id;
    $("registration-schedule").hidden = !isOwner || tournament.status !== "registration_open";
    $("registration-schedule-form").hidden = true;
    $("edit-registration-schedule").setAttribute("aria-expanded", "false");
    $("registration-schedule-message").textContent = "";
    const cancellation = $("tournament-cancellation");
    cancellation.hidden = !isOwner || !["registration_open", "registration_closed", "cancelling"].includes(tournament.status);
    cancellation.open = tournament.status === "cancelling";
    $("tournament-cancellation-input").value = tournament.cancellation_reason || "";
    $("tournament-cancellation-input").readOnly = tournament.status === "cancelling";
    $("cancel-published-tournament").textContent = tournament.status === "cancelling" ? "Завершить отмену" : "Да, отменить турнир";
    $("tournament-cancellation-message").textContent = tournament.status === "cancelling"
      ? "Запуск заблокирован. Повтори отмену, чтобы подтвердить закрытие заявок." : "";
    $("tournament-controls").hidden = tournament.status !== "draft" || !isOwner;
    $("close-registration").hidden = tournament.status !== "registration_open" || !isOwner;
    $("close-registration").disabled = false;
    $("close-registration-message").textContent = "";
    const start = $("start-tournament");
    start.hidden = !isOwner || !["registration_closed", "starting"].includes(tournament.status);
    start.disabled = false;
    start.textContent = tournament.status === "starting" ? "Повторить запуск" : "Запустить турнир";
    $("start-tournament-message").textContent = "";
    const hasBracket = ["in_progress", "completed"].includes(tournament.status);
    $("tournament-bracket-view").hidden = !hasBracket;
    $("bracket-content").replaceChildren();
    if (hasBracket) loadBracket(tournament);
    entries.show(tournament);
  }

  async function loadBracket(tournament) {
    const message = $("bracket-message");
    const refresh = $("bracket-refresh");
    refresh.hidden = false;
    refresh.disabled = true;
    message.textContent = "Загружаем сетку…";
    try {
      const bracket = await request(`/api/v1/tournaments/${tournament.id}/bracket`);
      if (current !== tournament) return;
      const edit = getSession()?.user.id === tournament.owner_id
        ? (match, teams) => score.open(tournament, bracket, match, teams)
        : null;
      renderBracket($("bracket-content"), bracket, edit);
      $("tournament-status").textContent = bracket.champion_id ? "Турнир завершён" : tournamentStatus(tournament);
      message.textContent = "";
    } catch (error) {
      if (current !== tournament) return;
      message.textContent = error.message;
    } finally {
      if (current === tournament) refresh.disabled = false;
    }
  }

  async function loadTournament(id, activeVersion) {
    const message = $("tournament-message");
    message.textContent = "Загружаем турнир…";
    $("tournament-content").hidden = true;
    try {
      let tournament;
      try {
        tournament = await request(`/api/v1/tournaments/${id}`);
      } catch (error) {
        if (error.status !== 404 || !getSession() || activeVersion !== version) throw error;
        tournament = await request(`/api/v1/me/tournaments/${id}`);
      }
      if (activeVersion === version) showTournament(tournament);
    } catch (error) {
      if (activeVersion === version) message.textContent = error.message;
    }
  }

  function render(path) {
    score.close();
    entries.clear();
    const activeVersion = ++version;
    current = null;
    editId = null;
    const match = path.match(/^\/tournaments\/([0-9a-f-]{36})$/i);
    const listPage = path === "/tournaments";
    $("tournaments-page").hidden = !listPage;
    $("tournament-page").hidden = !match;
    $("tournament-editor").hidden = true;
    $("publish-tournament").disabled = false;
    $("edit-tournament").disabled = false;
    if (match) loadTournament(match[1], activeVersion);
    if (listPage) {
      $("my-tournaments").hidden = !getSession();
      loadList({
        path: "/api/v1/tournaments", elementId: "tournament-list", messageId: "tournaments-message",
        emptyMessage: "Опубликованных турниров пока нет.",
      }, activeVersion);
      if (getSession()) loadList({
        path: "/api/v1/me/tournaments", elementId: "my-tournament-list", messageId: "my-tournaments-message",
        emptyMessage: "Черновиков пока нет.", drafts: true,
      }, activeVersion);
    }
  }

  function openEditor(tournament = null) {
    if (!getSession()) {
      signIn();
      return;
    }
    editId = tournament?.id || null;
    form.reset();
    form.removeAttribute("aria-busy");
    $("cancel-tournament-edit").disabled = false;
    $("tournament-editor-title").textContent = tournament ? "Редактировать турнир" : "Новый турнир";
    $("tournament-time-zone").textContent = `Часовой пояс: ${dateFormat.resolvedOptions().timeZone}`;
    $("tournament-form-message").hidden = true;
    updateGames();
    if (tournament) {
      for (const input of form.elements) {
        const value = tournament[input.name];
        if (value === undefined) continue;
        input.value = input.type === "datetime-local" ? localDateInput(value) : value;
      }
    }
    $("tournaments-page").hidden = true;
    $("tournament-page").hidden = true;
    $("tournament-editor").hidden = false;
    $("tournament-form-name").focus();
  }

  function showFormError(message) {
    const formMessage = $("tournament-form-message");
    formMessage.textContent = message;
    formMessage.hidden = false;
  }

  async function save(event) {
    event.preventDefault();
    const session = getSession();
    if (!session || submitButton.disabled) return;
    const activeVersion = version;
    const editing = editId;
    const data = Object.fromEntries(new FormData(form));
    const deadline = new Date(data.registration_deadline);
    const start = new Date(data.starts_at);
    if (!(deadline < start)) {
      showFormError("Регистрация должна завершиться раньше начала турнира.");
      return;
    }
    if (localDateInput(deadline) !== data.registration_deadline || localDateInput(start) !== data.starts_at) {
      showFormError("Такого местного времени нет в выбранном часовом поясе. Укажи другое время.");
      return;
    }
    const body = {
      ...data, team_capacity: Number(data.team_capacity), match_best_of: Number(data.match_best_of),
      final_best_of: Number(data.final_best_of), registration_deadline: deadline.toISOString(),
      starts_at: start.toISOString(),
    };
    $("tournament-form-message").hidden = true;
    form.setAttribute("aria-busy", "true");
    submitButton.disabled = true;
    $("cancel-tournament-edit").disabled = true;
    try {
      const path = editing ? `/api/v1/me/tournaments/${editing}` : "/api/v1/tournaments";
      const draft = await request(path, { method: editing ? "PUT" : "POST", body, csrf: session.csrf_token });
      if (activeVersion === version) go(`/tournaments/${draft.id}`);
    } catch (error) {
      if (activeVersion === version) showFormError(error.message);
    } finally {
      if (activeVersion === version) {
        form.removeAttribute("aria-busy");
        $("cancel-tournament-edit").disabled = false;
        updateGames();
      }
    }
  }

  async function publish() {
    const session = getSession();
    if (!current || !session) return;
    const activeVersion = version;
    const button = $("publish-tournament");
    button.disabled = true;
    $("edit-tournament").disabled = true;
    $("tournament-message").textContent = "";
    try {
      const tournament = await request(`/api/v1/me/tournaments/${current.id}/publish`, {
        method: "POST", body: {}, csrf: session.csrf_token,
      });
      if (activeVersion === version) showTournament(tournament);
    } catch (error) {
      if (activeVersion === version) $("tournament-message").textContent = error.message;
    } finally {
      if (activeVersion === version) {
        button.disabled = false;
        $("edit-tournament").disabled = false;
      }
    }
  }

  async function closeRegistration() {
    const session = getSession();
    if (current?.status !== "registration_open" || !session) return;
    const activeVersion = version;
    const button = $("close-registration");
    const message = $("close-registration-message");
    button.disabled = true;
    message.textContent = "";
    try {
      const tournament = await request(`/api/v1/me/tournaments/${current.id}/close-registration`, {
        method: "POST", body: {}, csrf: session.csrf_token,
      });
      if (activeVersion === version) {
        showTournament(tournament);
        message.textContent = "Приём закрыт. Список участников зафиксирован.";
      }
    } catch (error) {
      if (activeVersion === version) {
        message.textContent = error.status === 503
          ? "Не удалось подтвердить закрытие. Попробуй ещё раз." : error.message;
      }
    } finally {
      if (activeVersion === version) button.disabled = false;
    }
  }

  async function startTournament() {
    const session = getSession();
    const tournament = current;
    if (!tournament || !session) return;
    const activeVersion = version;
    const button = $("start-tournament");
    const message = $("start-tournament-message");
    button.disabled = true;
    message.textContent = "Запускаем турнир…";
    try {
      const started = await request(`/api/v1/me/tournaments/${tournament.id}/start`, {
        method: "POST", body: {}, csrf: session.csrf_token,
      });
      if (activeVersion === version) showTournament(started);
    } catch (error) {
      if (activeVersion !== version) return;
      try {
        const latest = await request(`/api/v1/tournaments/${tournament.id}`);
        if (activeVersion !== version) return;
        showTournament(latest);
      } catch {
        if (activeVersion !== version) return;
      }
      if (current?.status !== "in_progress") {
        message.textContent = error.status === 503
          ? "Запуск пока не подтверждён. Попробуй ещё раз." : error.message;
      }
    } finally {
      if (activeVersion === version) button.disabled = false;
    }
  }

  $("edit-registration-schedule").addEventListener("click", () => {
    if (!current) return;
    const schedule = $("registration-schedule-form");
    schedule.hidden = !schedule.hidden;
    $("edit-registration-schedule").setAttribute("aria-expanded", String(!schedule.hidden));
    if (!schedule.hidden) {
      $("extended-deadline").value = localDateInput(current.registration_deadline);
      $("rescheduled-start").value = localDateInput(current.starts_at);
      $("registration-schedule-zone").textContent = `Часовой пояс: ${dateFormat.resolvedOptions().timeZone}`;
      $("extended-deadline").focus();
    }
  });
  $("registration-schedule-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const session = getSession();
    if (!current || !session) return;
    const activeVersion = version;
    const schedule = event.currentTarget;
    const button = schedule.querySelector("button[type=submit]");
    if (button.disabled) return;
    const message = $("registration-schedule-message");
    const deadline = new Date($("extended-deadline").value);
    const start = new Date($("rescheduled-start").value);
    if (!(deadline < start) || localDateInput(deadline) !== $("extended-deadline").value
        || localDateInput(start) !== $("rescheduled-start").value) {
      message.textContent = "Проверь даты. Регистрация должна закончиться раньше начала турнира.";
      return;
    }
    button.disabled = true;
    message.textContent = "Сохраняем сроки…";
    try {
      const updated = await request(`/api/v1/me/tournaments/${current.id}/extend-registration`, {
        method: "POST", csrf: session.csrf_token,
        body: {
          registration_deadline: $("extended-deadline").value === localDateInput(current.registration_deadline)
            ? current.registration_deadline : deadline.toISOString(),
          starts_at: $("rescheduled-start").value === localDateInput(current.starts_at)
            ? current.starts_at : start.toISOString(),
        },
      });
      if (activeVersion === version) {
        showTournament(updated);
        message.textContent = "Срок регистрации продлён.";
        $("edit-registration-schedule").focus();
      }
    } catch (error) {
      if (activeVersion === version) message.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });

  $("tournament-cancellation-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const session = getSession();
    if (!current || !session) return;
    const activeVersion = version;
    const button = $("cancel-published-tournament");
    if (button.disabled) return;
    button.disabled = true;
    const id = current.id;
    const reason = $("tournament-cancellation-input").value.trim();
    try {
      const cancelled = await request(`/api/v1/me/tournaments/${id}/cancel`, {
        method: "POST", body: { reason }, csrf: session.csrf_token,
      });
      if (activeVersion === version) {
        showTournament(cancelled);
        $("tournament-status").setAttribute("tabindex", "-1");
        $("tournament-status").focus();
      }
    } catch (error) {
      if (activeVersion !== version) return;
      try {
        const latest = await request(`/api/v1/tournaments/${id}`);
        if (activeVersion !== version) return;
        showTournament(latest);
        if (!latest.cancellation_reason) $("tournament-cancellation-input").value = reason;
      } catch {
        if (activeVersion !== version) return;
      }
      if (current?.status !== "cancelled") {
        $("tournament-cancellation").open = true;
        $("tournament-cancellation-message").textContent = error.message;
      }
    } finally {
      button.disabled = false;
    }
  });

  $("new-tournament").addEventListener("click", () => openEditor());
  $("edit-tournament").addEventListener("click", () => { if (current) openEditor(current); });
  $("publish-tournament").addEventListener("click", publish);
  $("close-registration").addEventListener("click", closeRegistration);
  $("start-tournament").addEventListener("click", startTournament);
  $("bracket-refresh").addEventListener("click", () => { if (current) loadBracket(current); });
  $("cancel-tournament-edit").addEventListener("click", () => {
    $("tournament-editor").hidden = true;
    $("tournaments-page").hidden = Boolean(editId);
    $("tournament-page").hidden = !editId;
    $(editId ? "edit-tournament" : "new-tournament").focus();
    editId = null;
  });
  form.addEventListener("submit", save);

  return { render, updateGames };
}
