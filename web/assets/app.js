import { ApiError, request } from "./api.js";
import { setupChat } from "./chat.js";
import { setupNotifications } from "./notifications.js";
import { setupTournaments } from "./tournaments.js";

const $ = (id) => document.getElementById(id);
const textLength = (value) => Array.from(value).length;
const state = {
  session: null, sessionStatus: "loading", games: [], gamesStatus: "loading",
  teams: [], teamsStatus: "idle", teamsError: "", filter: "all", card: null,
};
const gameLabels = { cs2: "CS2", dota2: "Dota 2", valorant: "VALORANT" };
const gameMedia = {
  cs2: { cover: "/assets/games/cs2-cover.jpg", logo: "/assets/games/cs2-logo.png" },
  dota2: { cover: "/assets/games/dota2-cover.jpg", logo: "/assets/games/dota2-logo.png" },
  valorant: { cover: "/assets/games/valorant-cover.png", logo: "/assets/games/valorant-logo.svg" },
};
let authMode = "login";
let pendingGame = null;
let afterLogin = false;
let pendingRoute = null;
let pendingDraft = null;
let pendingCreation = null;
let teamsVersion = 0;
let sessionVersion = 0;
let cardVersion = 0;
let inboxVersion = 0;
let inboxLoading = false;
let shownInvitations = null;
let pendingInvitations = 0;
let unreadNotifications = 0;
let sentVersion = 0;
let inviteFriendsVersion = 0;
const friendInviteButtons = new Map();
const friendInvitesInFlight = new Set();
let sentInvitations = [];
let friendsVersion = 0;
let friendsLoading = false;
let shownFriends = null;
let shownFriendRequests = null;
let noticeAction = null;
let toastTimeout;

function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function initials(value) {
  return Array.from(value.trim()).slice(0, 2).join("").toUpperCase();
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.classList.add("icon");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `/assets/icons.svg#${name}`);
  svg.append(use);
  return svg;
}

function toast(message) {
  clearTimeout(toastTimeout);
  $("toast").textContent = message;
  $("toast").hidden = false;
  toastTimeout = setTimeout(() => { $("toast").hidden = true; }, 5000);
}

function notice(message = "", retry = null) {
  $("global-notice").hidden = !message;
  $("global-notice").querySelector("p").textContent = message;
  $("notice-retry").hidden = !retry;
  noticeAction = retry;
}

function formMessage(id, message = "", info = false) {
  $(id).textContent = message;
  $(id).hidden = !message;
  $(id).classList.toggle("info-message", info);
}

function fieldErrors(form, errors = {}) {
  form.querySelectorAll("[data-field-error]").forEach((element) => {
    const field = element.dataset.fieldError;
    element.textContent = errors[field] || "";
    const input = form.elements.namedItem(field);
    if (input instanceof HTMLElement) input.setAttribute("aria-invalid", String(Boolean(errors[field])));
  });
  const first = Object.keys(errors)[0];
  const input = first && form.elements.namedItem(first);
  if (input instanceof HTMLElement) input.focus();
}

function busy(form, pending, label) {
  form.dataset.pending = String(pending);
  form.setAttribute("aria-busy", String(pending));
  form.querySelector("button[type=submit]").disabled = pending;
  form.querySelector("button[type=submit]").textContent = label;
  form.closest("dialog").querySelectorAll("[data-close], [data-auth-mode]").forEach((button) => { button.disabled = pending; });
}

function setSession(session, { signedOut = false } = {}) {
  sessionVersion += 1;
  const changed = state.session?.user.id !== session?.user.id;
  const resumeDraft = !session && !signedOut && $("create-dialog").open;
  state.session = session;
  state.sessionStatus = session ? "signed-in" : "guest";
  if (!session && $("create-dialog").open) {
    const game = $("create-form").querySelector("input[name=game_code]:checked")?.value;
    if (game) {
      pendingDraft = { name: $("team-name").value, game_code: game };
      pendingGame = game;
      afterLogin = true;
    }
    $("create-dialog").close();
  }
  if (signedOut) {
    pendingRoute = null;
    pendingGame = null;
    pendingDraft = null;
    pendingCreation = null;
    afterLogin = false;
    history.replaceState({}, "", "/");
  } else if (session && pendingRoute) {
    history.replaceState({}, "", pendingRoute);
    pendingRoute = null;
  }
  if (changed || !session) {
    chat.close();
    teamsVersion += 1;
    state.teams = [];
    state.teamsStatus = "idle";
    state.filter = "all";
    setInboxOpen(false);
    shownInvitations = null;
    shownFriends = null;
    shownFriendRequests = null;
    pendingInvitations = 0;
    notifications.reset();
    $("inbox-list").replaceChildren();
    $("friend-list").replaceChildren();
    $("friend-request-list").replaceChildren();
    $("friend-requests").hidden = true;
    $("friends-empty").hidden = true;
    $("friends-message").textContent = "";
    $("friend-form").reset();
    $("friend-form").querySelector("button").disabled = false;
    resetSentInvitations();
  }
  renderAccount();
  renderTeams();
  renderFilters();
  renderGames();
  $("own-nickname").textContent = session?.user.nickname || "";
  renderRoute();
  if (session) refreshInbox();
  if (resumeDraft) {
    openAuth("login");
    formMessage("auth-message", "Сессия завершилась. Войди снова — название команды и выбор игры сохранены.", true);
  }
  if (signedOut) $("guest-actions").querySelector('[data-auth="login"]').focus();
}

function renderAccount() {
  document.querySelectorAll("[data-members-only]").forEach((element) => {
    element.hidden = !state.session;
  });
  $("session-loading").hidden = state.sessionStatus !== "loading";
  $("guest-actions").hidden = state.sessionStatus === "loading" || Boolean(state.session);
  $("user-actions").hidden = !state.session;
  $("friends-panel").hidden = !state.session;
  $("friends-guest").hidden = state.sessionStatus !== "guest";
  if (state.session) {
    $("account-name").textContent = state.session.user.display_name;
    $("account-avatar").textContent = initials(state.session.user.display_name);
  } else {
    $("account-name").textContent = "";
    $("account-avatar").textContent = "";
  }
}

async function restoreSession() {
  const version = ++sessionVersion;
  try {
    const session = await request("/api/v1/auth/session");
    if (version !== sessionVersion) return;
    setSession(session);
    notice();
    await loadTeams();
  } catch (error) {
    if (version !== sessionVersion) return;
    if (error.status === 401) {
      setSession(null);
      notice();
    } else {
      state.sessionStatus = "unavailable";
      renderAccount();
      renderRoute();
      notice("Не удалось проверить вход. Попробуй ещё раз.", restoreSession);
      if (!state.session) {
        state.teamsStatus = "error";
        state.teamsError = "Сначала нужно восстановить соединение и проверить аккаунт.";
        renderTeams();
      }
    }
  }
}

async function loadGames() {
  state.gamesStatus = "loading";
  renderGames();
  renderTeams();
  try {
    const games = await request("/api/v1/games");
    if (!Array.isArray(games)) throw new Error("Invalid catalogue");
    state.games = games;
    state.gamesStatus = "ready";
  } catch {
    state.gamesStatus = "error";
  }
  renderGames();
  renderFilters();
  renderTeams();
  if ($("create-dialog").open) renderGameChoices();
  tournamentPages.updateGames();
}

async function loadTeams() {
  if (!state.session) return false;
  const userId = state.session.user.id;
  const version = ++teamsVersion;
  state.teamsStatus = "loading";
  renderTeams();
  renderGames();
  try {
    const teams = await request("/api/v1/me/teams");
    if (version !== teamsVersion || state.session?.user.id !== userId) return false;
    state.teams = teams;
    state.teamsStatus = "ready";
    state.teamsError = "";
    renderTeams();
    renderGames();
    return true;
  } catch (error) {
    if (version !== teamsVersion || state.session?.user.id !== userId) return false;
    if (error.status === 401) {
      setSession(null);
      notice("Сессия завершилась. Войди снова, чтобы продолжить.", () => openAuth("login"));
    } else {
      state.teamsStatus = "error";
      state.teamsError = "Не удалось загрузить составы. Твои команды остаются сохранены.";
      renderTeams();
    }
    return false;
  }
}

function teamForGame(code) {
  return state.teams.find((team) => team.game_code === code);
}

function canStartCreation() {
  return state.sessionStatus !== "loading" && state.sessionStatus !== "unavailable"
    && state.gamesStatus === "ready" && (!state.session || state.teamsStatus === "ready");
}

function renderFilters() {
  const filters = [{ code: "all", name: "Все игры" }, ...state.games.map((game) => ({ code: game.code, name: gameLabels[game.code] || game.name }))];
  $("game-filters").replaceChildren(...filters.map((filter) => {
    const button = node("button", "filter", filter.name);
    button.setAttribute("aria-pressed", String(state.filter === filter.code));
    button.addEventListener("click", () => { state.filter = filter.code; renderFilters(); renderTeams(); });
    return button;
  }));
}

function renderTeams() {
  const signedIn = Boolean(state.session);
  document.body.classList.toggle("guest-view", !signedIn);
  $("home-title").textContent = signedIn ? "Мои команды" : "Любительские турниры";
  $("create-team-button").hidden = !signedIn;
  const loading = state.teamsStatus === "loading" || state.sessionStatus === "loading";
  const error = state.teamsStatus === "error";
  const teams = signedIn ? state.teams.filter((team) => state.filter === "all" || team.game_code === state.filter) : [];
  $("intro-panel").hidden = signedIn;
  $("teams-toolbar").hidden = !signedIn;
  $("team-count").hidden = !signedIn || state.teamsStatus !== "ready";
  $("team-count").textContent = String(state.teams.length);
  $("teams-loading").hidden = !loading;
  $("teams-error").hidden = !error;
  $("teams-error-text").textContent = state.teamsError;
  $("teams-empty").hidden = !signedIn || loading || error || teams.length > 0;
  $("teams-grid").hidden = loading || error;
  $("empty-title").textContent = signedIn ? (state.filter === "all" ? "Твой состав начинается здесь" : "В этой игре команды пока нет") : "Здесь будут твои команды";
  $("empty-text").textContent = signedIn ? "Выбери игру и придумай название. Ты станешь капитаном." : "Войди в аккаунт или создай новый, чтобы начать.";
  const allOccupied = signedIn && state.games.length > 0 && state.games.every((game) => teamForGame(game.code));
  document.querySelectorAll("[data-create]").forEach((button) => {
    button.disabled = Boolean(allOccupied) || !canStartCreation();
  });
  $("create-team-button").title = allOccupied ? "У тебя уже есть команда в каждой игре" : "";
  $("teams-grid").replaceChildren(...teams.map((team) => {
    const card = $("team-card-template").content.firstElementChild.cloneNode(true);
    card.href = `/teams/${team.id}`;
    card.querySelector(".team-card-art").dataset.game = team.game_code;
    card.querySelector(".game-tag").textContent = gameLabels[team.game_code] || team.game_code;
    card.querySelector(".team-card-emblem").textContent = initials(team.name);
    card.querySelector("h3").textContent = team.name;
    card.querySelector(".member-count").textContent = `${team.member_ids.length} / 5 игроков`;
    card.querySelector(".captain-label").hidden = team.captain_id !== state.session.user.id;
    card.querySelectorAll(".member-track i").forEach((slot, index) => slot.classList.toggle("occupied", index < team.member_ids.length));
    return card;
  }));
}

function renderGames() {
  for (const target of ["home-games", "all-games"]) {
    $(target).replaceChildren(...state.games.map((game) => {
      const card = $("game-card-template").content.firstElementChild.cloneNode(true);
      card.querySelector(".game-card-art").dataset.game = game.code;
      const cover = card.querySelector(".game-cover");
      cover.hidden = !gameMedia[game.code];
      if (gameMedia[game.code]) cover.src = gameMedia[game.code].cover;
      card.querySelector("h3").textContent = game.name;
      const own = state.session && teamForGame(game.code);
      card.querySelector("p").textContent = own ? "Твоя команда уже здесь" : `${game.team_size} игроков в составе`;
      const button = card.querySelector("button");
      button.disabled = !own && !canStartCreation();
      button.setAttribute("aria-label", own ? `Открыть команду ${own.name}` : `Создать команду для ${game.name}`);
      button.addEventListener("click", () => own ? go(`/teams/${own.id}`) : startCreate(game.code));
      return card;
    }));
  }
  $("games-notice").hidden = state.gamesStatus !== "error";
  $("games-page-error").hidden = state.gamesStatus !== "error";
  $("home-games-loading").hidden = state.gamesStatus !== "loading";
  $("games-page-loading").hidden = state.gamesStatus !== "loading";
}

function setAuthMode(mode) {
  authMode = mode;
  const register = mode === "register";
  $("display-name-field").hidden = !register;
  $("password-hint").hidden = !register;
  $("auth-password").autocomplete = register ? "new-password" : "current-password";
  $("auth-password").value = "";
  $("auth-password").type = "password";
  $("password-toggle").setAttribute("aria-pressed", "false");
  $("password-toggle").setAttribute("aria-label", "Показать пароль");
  $("auth-title").textContent = register ? "Начнём с аккаунта." : "С возвращением.";
  $("auth-description").textContent = register ? "Создай аккаунт и начни свою команду." : "Твоя команда ждёт тебя.";
  $("auth-submit").textContent = register ? "Создать аккаунт" : "Войти";
  document.querySelectorAll("[data-auth-mode]").forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.authMode === mode)));
  fieldErrors($("auth-form"));
  formMessage("auth-message");
}

function openAuth(mode) {
  setAuthMode(mode);
  if (!$("auth-dialog").open) $("auth-dialog").showModal();
  $("auth-email").focus();
}

async function submitAuth(event) {
  event.preventDefault();
  const form = $("auth-form");
  if (form.dataset.pending === "true") return;
  const email = $("auth-email").value.trim().toLowerCase();
  const password = $("auth-password").value;
  const displayName = $("auth-display-name").value.trim();
  const errors = {};
  if (!email || textLength(email) > 254 || $("auth-email").validity.typeMismatch || !email.split("@")[1]?.includes(".")) errors.email = "Введи адрес почты, например you@example.com.";
  if (!password || textLength(password) > 128 || (authMode === "register" && textLength(password) < 6)) errors.password = authMode === "register" ? "Нужно от 6 до 128 символов." : "Введи пароль.";
  if (authMode === "register" && !isNickname(displayName)) errors.display_name = "От 2 до 32 символов: буквы, цифры, дефис или подчёркивание.";
  fieldErrors(form, errors);
  formMessage("auth-message");
  if (Object.keys(errors).length) return;
  const registering = authMode === "register";
  let accountCreated = false;
  busy(form, true, registering ? "Создаём аккаунт…" : "Входим…");
  try {
    if (registering) {
      await request("/api/v1/auth/register", { method: "POST", protection: true, body: { email, password, display_name: displayName, nickname: displayName } });
      accountCreated = true;
    }
    const session = await request("/api/v1/auth/login", { method: "POST", protection: true, body: { email, password } });
    setSession(session);
    $("auth-password").value = "";
    $("auth-dialog").close();
    notice();
    await loadTeams();
    toast(registering ? "Аккаунт создан. Добро пожаловать!" : "Ты вошёл в аккаунт.");
    if (afterLogin && state.session) {
      if (state.teamsStatus === "ready") resumeCreationAfterLogin();
      else notice("Перед продолжением нужно проверить твои команды.", retryTeamsAndCreation);
    }
  } catch (error) {
    if (accountCreated) {
      setAuthMode("login");
      formMessage("auth-message", "Аккаунт создан. Войти автоматически не получилось — введи пароль и попробуй войти.", true);
    } else {
      if (error.code === "nickname_taken" || error.details?.nickname) {
        fieldErrors(form, { display_name: error.code === "nickname_taken" ? "Этот никнейм уже занят." : "Проверь никнейм." });
      } else formMessage("auth-message", error.code === "email_taken" ? "Эта почта уже используется. Войди в свой аккаунт." : error.message);
    }
  } finally {
    busy(form, false, authMode === "register" ? "Создать аккаунт" : "Войти");
  }
}

function startCreate(game = state.filter === "all" ? null : state.filter) {
  if (!canStartCreation()) return;
  pendingGame = game;
  if (!state.session) {
    afterLogin = true;
    openAuth("register");
  } else {
    openCreate(game);
  }
}

function renderGameChoices(preferred, preserveSelection = false) {
  const previous = $("create-form").querySelector("input[name=game_code]:checked")?.value;
  const available = state.games.filter((game) => !teamForGame(game.code));
  const desired = preferred || previous;
  const selected = preserveSelection ? desired : available.find((game) => game.code === desired)?.code || available[0]?.code;
  $("create-game-options").replaceChildren(...state.games.map((game) => {
    const label = node("label", "game-choice");
    label.dataset.game = game.code;
    const radio = node("input");
    radio.type = "radio";
    radio.name = "game_code";
    radio.value = game.code;
    radio.disabled = Boolean(teamForGame(game.code));
    radio.checked = game.code === selected;
    radio.setAttribute("aria-describedby", "game-code-error");
    const artwork = node("span", "game-choice-art");
    if (gameMedia[game.code]) {
      const image = node("img");
      image.src = gameMedia[game.code].cover;
      image.alt = "";
      artwork.append(image);
    } else artwork.textContent = initials(game.name);
    label.append(radio, artwork, node("span", "game-choice-name", game.name));
    if (radio.disabled) label.append(node("span", "game-choice-note", "Команда уже есть"));
    return label;
  }));
  updateCreateSubmit();
  if (!available.length && state.gamesStatus === "ready") formMessage("create-message", "У тебя уже есть команда в каждой игре.", true);
  if (state.gamesStatus !== "ready") formMessage("create-message", "Список игр недоступен. Закрой окно и обнови игры.", true);
}

function openCreate(game) {
  if (pendingCreation && state.teamsStatus === "ready") {
    const attempted = pendingCreation;
    pendingCreation = null;
    if (showExistingCreation(attempted)) return;
    if (!pendingDraft) pendingDraft = attempted;
  }
  const draft = pendingDraft || pendingCreation;
  $("create-form").reset();
  fieldErrors($("create-form"));
  formMessage("create-message");
  renderGameChoices(draft?.game_code || game, Boolean(draft));
  if (draft) {
    $("team-name").value = draft.name;
    pendingDraft = null;
  }
  $("create-recheck").hidden = !pendingCreation;
  if (pendingCreation) formMessage("create-message", "Сначала проверь результат предыдущей отправки.", true);
  if (!$("create-dialog").open) $("create-dialog").showModal();
  $("team-name").focus();
}

function updateCreateSubmit() {
  $("create-submit").disabled = $("create-form").dataset.pending === "true"
    || Boolean(pendingCreation)
    || !state.session || state.teamsStatus !== "ready"
    || !$("create-form").querySelector("input[name=game_code]:checked:not(:disabled)")
    || state.gamesStatus !== "ready";
}

function reauthenticateDraft(draft) {
  pendingDraft = { ...draft };
  pendingGame = draft.game_code;
  afterLogin = true;
  setSession(null);
  $("create-dialog").close();
  openAuth("login");
  formMessage("auth-message", "Сессия завершилась. Войди снова — название команды и выбор игры сохранены.", true);
}

function showExistingCreation(draft) {
  const existing = teamForGame(draft.game_code);
  if (!existing || existing.name !== draft.name) return false;
  pendingCreation = null;
  pendingDraft = null;
  afterLogin = false;
  $("create-dialog").close();
  go(`/teams/${existing.id}`);
  toast("Команда найдена в твоём списке.");
  return true;
}

function resumeCreationAfterLogin() {
  if (!afterLogin || !state.session || state.teamsStatus !== "ready") return;
  const draft = pendingDraft || pendingCreation;
  pendingCreation = null;
  afterLogin = false;
  if (!draft || !showExistingCreation(draft)) openCreate(pendingGame);
}

async function retryTeamsAndCreation() {
  if (await loadTeams()) {
    notice();
    resumeCreationAfterLogin();
  }
}

async function reconcileCreation() {
  const attempted = pendingCreation;
  if (!attempted) return;
  const restored = await loadTeams();
  if (!restored) {
    if (!state.session) reauthenticateDraft(attempted);
    else {
      $("create-recheck").hidden = false;
      formMessage("create-message", "Не удалось проверить результат. Проверь его перед повторной отправкой.", true);
    }
    return;
  }
  pendingCreation = null;
  $("create-recheck").hidden = true;
  if (showExistingCreation(attempted)) return;
  renderGameChoices(undefined, true);
  formMessage("create-message", teamForGame(attempted.game_code)
    ? "В этой игре уже есть команда. Открой её в списке или выбери другую игру."
    : "Команда не найдена в твоём списке. Теперь можно повторить создание.", true);
}

async function recheckCreation() {
  const form = $("create-form");
  if (form.dataset.pending === "true" || !pendingCreation) return;
  busy(form, true, "Проверяем результат…");
  $("create-recheck").disabled = true;
  try { await reconcileCreation(); }
  finally {
    busy(form, false, "Создать команду");
    $("create-recheck").disabled = false;
    updateCreateSubmit();
  }
}

async function submitCreate(event) {
  event.preventDefault();
  const form = $("create-form");
  if (form.dataset.pending === "true") return;
  if (pendingCreation) { await recheckCreation(); return; }
  const name = $("team-name").value.trim();
  const code = form.querySelector("input[name=game_code]:checked:not(:disabled)")?.value;
  const errors = {};
  if (textLength(name) < 2 || textLength(name) > 80) errors.name = "Нужно от 2 до 80 символов.";
  if (!code) errors.game_code = "Выбери доступную игру.";
  fieldErrors(form, errors);
  formMessage("create-message");
  if (Object.keys(errors).length) return;
  if (!state.session) { reauthenticateDraft({ name, game_code: code }); return; }
  busy(form, true, "Создаём команду…");
  try {
    const team = await request("/api/v1/teams", { method: "POST", csrf: state.session.csrf_token, body: { name, game_code: code } });
    $("create-dialog").close();
    await loadTeams();
    go(`/teams/${team.id}`);
    toast("Команда создана. Ты — капитан.");
  } catch (error) {
    if (error.status === 401) {
      reauthenticateDraft({ name, game_code: code });
    } else {
      // A failed response can arrive after a commit. Check saved teams before retrying.
      if (error.status === 0 || error.status >= 500 || error.status === 409) {
        pendingCreation = { name, game_code: code };
        await reconcileCreation();
        return;
      }
      if (error.status === 409) renderGameChoices(code, true);
      formMessage("create-message", error.status === 409 ? "В этой игре у тебя уже есть команда. Закрой окно и открой её в списке." : error.message);
    }
  } finally {
    busy(form, false, "Создать команду");
    updateCreateSubmit();
  }
}

async function logout() {
  if (!state.session) return;
  $("logout-button").disabled = true;
  try {
    await request("/api/v1/auth/logout", { method: "POST", csrf: state.session.csrf_token });
    setSession(null, { signedOut: true });
    notice();
    toast("Ты вышел из аккаунта.");
  } catch (error) {
    if (error.status === 401) { setSession(null, { signedOut: true }); notice(); }
    else notice("Не удалось подтвердить выход. Попробуй ещё раз.", logout);
  } finally {
    $("logout-button").disabled = false;
  }
}

function invitationRow(title, subtitle, actions) {
  const text = node("div", "invitation-copy");
  text.append(title, node("p", "muted small", subtitle));
  const row = node("li", "invitation-row");
  row.append(text);
  if (actions) row.append(actions);
  return row;
}

function onPrivateActionError(error, messageId) {
  if (error.status === 401) {
    setSession(null);
    notice("Сессия завершилась. Войди снова, чтобы продолжить.", () => openAuth("login"));
  } else {
    $(messageId).textContent = error.message;
  }
}

function isNickname(value) {
  const normalized = value.normalize("NFKC");
  const length = textLength(normalized);
  return length >= 2 && length <= 32
    && /^[\p{L}\p{N}_-]+$/u.test(normalized) && /[\p{L}\p{N}]/u.test(normalized);
}

function playerRow(player, subtitle, actions) {
  const nick = player.nickname;
  const name = player.display_name;
  const title = node("strong", "", name === nick ? nick : `${name} · ${nick}`);
  return invitationRow(title, subtitle, actions);
}

function friendRequestRow(item) {
  if (item.direction === "outgoing") return playerRow(item.player, "Ожидает ответа");
  const actions = node("div", "invitation-actions");
  for (const [decision, text, style] of [
    ["accept", "Принять", "primary"], ["decline", "Отклонить", "outline"],
  ]) {
    const button = node("button", `button button-${style} button-small`, text);
    button.addEventListener("click", () => answerFriendRequest(item, decision, actions));
    actions.append(button);
  }
  return playerRow(item.player, "Входящий запрос", actions);
}

async function loadFriends(feedback = "", { quiet = false } = {}) {
  const session = state.session;
  if (!session || (quiet && friendsLoading)) return;
  const version = ++friendsVersion;
  friendsLoading = true;
  if (!quiet) $("friends-message").textContent = "Загружаем друзей…";
  try {
    const [friends, requests] = await Promise.all([
      request("/api/v1/me/friends"), request("/api/v1/me/friend-requests"),
    ]);
    if (state.session !== session || friendsVersion !== version) return;
    const friendsSnapshot = JSON.stringify(friends);
    if (friendsSnapshot !== shownFriends) {
      shownFriends = friendsSnapshot;
      $("friend-list").replaceChildren(...friends.map((friend) => {
        const button = node("button", "button button-outline button-small", "Написать");
        button.type = "button";
        button.setAttribute("aria-label", `Написать: ${friend.display_name}`);
        button.addEventListener("click", () => chat.openDirect(friend));
        return playerRow(friend, "", button);
      }));
      $("friends-empty").hidden = friends.length > 0;
    }
    const requestsSnapshot = JSON.stringify(requests);
    if (requestsSnapshot !== shownFriendRequests) {
      shownFriendRequests = requestsSnapshot;
      $("friend-request-list").replaceChildren(...requests.map(friendRequestRow));
      $("friend-requests").hidden = requests.length === 0;
    }
    if (!quiet) $("friends-message").textContent = feedback;
  } catch (error) {
    if (state.session === session && friendsVersion === version && (!quiet || error.status === 401)) {
      onPrivateActionError(error, "friends-message");
    }
  } finally {
    if (friendsVersion === version) friendsLoading = false;
  }
}

async function addFriend(event) {
  event.preventDefault();
  const session = state.session;
  const button = event.currentTarget.querySelector("button");
  if (!session || button.disabled) return;
  const input = $("friend-nickname");
  const nickname = input.value.trim();
  if (!isNickname(nickname)) {
    $("friends-message").textContent = "Введи никнейм игрока.";
    return;
  }
  button.disabled = true;
  try {
    await request("/api/v1/me/friend-requests", {
      method: "POST", csrf: session.csrf_token, body: { nickname },
    });
    if (state.session !== session) return;
    if (input.value.trim() === nickname) input.value = "";
    await loadFriends("Запрос отправлен.");
  } catch (error) {
    if (state.session === session) onPrivateActionError(error, "friends-message");
  } finally {
    if (state.session === session) button.disabled = false;
  }
}

async function answerFriendRequest(item, decision, actions) {
  const session = state.session;
  if (!session) return;
  for (const button of actions.children) button.disabled = true;
  try {
    await request(`/api/v1/me/friend-requests/${item.id}/decision`, {
      method: "POST", csrf: session.csrf_token, body: { decision },
    });
    if (state.session !== session) return;
    await loadFriends(decision === "accept" ? "Друг добавлен." : "Запрос отклонён.");
  } catch (error) {
    if (state.session !== session) return;
    if (error.status === 404 || error.code === "already_friends") {
      await loadFriends("Запрос уже обработан.");
    } else onPrivateActionError(error, "friends-message");
  } finally {
    for (const button of actions.children) button.disabled = false;
  }
}

function setInboxOpen(open) {
  if ($("inbox").hidden === !open) return;
  $("inbox").hidden = !open;
  $("inbox-toggle").setAttribute("aria-expanded", String(open));
}

function renderInboxCount() {
  const count = pendingInvitations + unreadNotifications;
  const badge = $("inbox-count");
  const label = count > 9 ? "9+" : String(count);
  const toggle = $("inbox-toggle");
  const accessibleLabel = count ? `Уведомления (${count})` : "Уведомления";
  badge.hidden = count === 0;
  if (badge.textContent !== label) badge.textContent = label;
  if (toggle.getAttribute("aria-label") !== accessibleLabel) toggle.setAttribute("aria-label", accessibleLabel);
}

function refreshInbox({ quiet = false } = {}) {
  return Promise.all([loadInbox("", { quiet }), notifications.load({ quiet })]);
}

function refreshLiveLists() {
  if (!state.session || document.hidden) return;
  refreshInbox({ quiet: true });
  if (location.pathname === "/friends") loadFriends("", { quiet: true });
}

async function loadInbox(feedback = "", { quiet = false } = {}) {
  const session = state.session;
  if (!session || (quiet && inboxLoading)) return;
  const version = ++inboxVersion;
  inboxLoading = true;
  if (!quiet) $("inbox-message").textContent = "Загружаем приглашения…";
  try {
    const invitations = await request("/api/v1/me/invitations");
    if (state.session !== session || version !== inboxVersion) return;
    pendingInvitations = invitations.length;
    renderInboxCount();
    const snapshot = JSON.stringify(invitations);
    const changed = snapshot !== shownInvitations;
    if (!quiet || changed) {
      $("inbox-message").textContent = feedback || (invitations.length ? "" : "Нет новых приглашений.");
    }
    if (!changed) return;
    shownInvitations = snapshot;
    const restoreFocus = $("inbox-list").contains(document.activeElement);
    $("inbox-list").replaceChildren(...invitations.map((invitation) => {
      const teamLink = node("a", "invitation-team-link", invitation.team_name);
      teamLink.href = `/teams/${invitation.team_id}`;
      teamLink.dataset.route = "";
      const accept = node("button", "button button-primary button-small", "Принять");
      const decline = node("button", "button button-outline button-small", "Отклонить");
      const actions = node("div", "invitation-actions");
      actions.append(accept, decline);
      accept.addEventListener("click", () => answerInvitation(invitation, "accept", actions));
      decline.addEventListener("click", () => answerInvitation(invitation, "decline", actions));
      return invitationRow(teamLink, gameLabels[invitation.game_code] || invitation.game_code, actions);
    }));
    if (restoreFocus) $("inbox-refresh").focus();
  } catch (error) {
    if (state.session === session && version === inboxVersion && (!quiet || error.status === 401)) {
      onPrivateActionError(error, "inbox-message");
    }
  } finally {
    if (version === inboxVersion) inboxLoading = false;
  }
}

async function answerInvitation(invitation, decision, actions) {
  const session = state.session;
  if (!session) return;
  for (const button of actions.children) button.disabled = true;
  $("inbox-message").textContent = "";
  try {
    await request(`/api/v1/invitations/${invitation.id}/decision`, {
      method: "POST", csrf: session.csrf_token, body: { decision },
    });
    if (state.session !== session) return;
    const message = decision === "accept" ? `Ты вступил в команду «${invitation.team_name}».` : "Приглашение отклонено.";
    await Promise.all([loadInbox(message), decision === "accept" && loadTeams()]);
  } catch (error) {
    if (state.session !== session) return;
    if (error.code === "invitation_resolved" || error.code === "invitation_not_found") {
      await loadInbox("Приглашение уже обработано или недоступно.");
    } else onPrivateActionError(error, "inbox-message");
  } finally {
    for (const button of actions.children) button.disabled = false;
  }
}

function resetSentInvitations() {
  sentVersion += 1;
  inviteFriendsVersion += 1;
  sentInvitations = [];
  friendInviteButtons.clear();
  friendInvitesInFlight.clear();
  $("sent-invitations").hidden = true;
  $("sent-list").replaceChildren();
  $("invite-friend-list").replaceChildren();
  $("invite-friend-list").hidden = true;
  $("invite-friends-message").textContent = "";
  $("sent-message").textContent = "";
  $("invite-message").textContent = "";
  $("invite-form").reset();
  $("invite-form").querySelector("button").disabled = false;
}

async function loadSentInvitations() {
  const team = state.card;
  const session = state.session;
  if (!team || team.captain_id !== session?.user.id) return;
  const version = ++sentVersion;
  $("sent-message").textContent = "Загружаем приглашения…";
  try {
    const invitations = await request(`/api/v1/teams/${team.id}/invitations`);
    if (state.card !== team || state.session !== session || version !== sentVersion) return;
    sentInvitations = invitations;
    updateFriendInviteButtons();
    const labels = { pending: "Ожидает ответа", accepted: "Принято", declined: "Отклонено" };
    $("sent-list").replaceChildren(...invitations.map((invitation) =>
      invitationRow(node("strong", "", invitation.recipient_name), labels[invitation.status])
    ));
    $("sent-message").textContent = invitations.length ? "" : "Приглашений пока нет.";
  } catch (error) {
    if (state.card !== team || state.session !== session || version !== sentVersion) return;
    onPrivateActionError(error, "sent-message");
  }
}

function updateFriendInviteButtons() {
  const members = new Set(state.card?.member_ids);
  const invited = new Set();
  for (const invitation of sentInvitations) {
    if (invitation.status === "accepted") members.add(invitation.recipient_id);
    if (invitation.status === "pending") invited.add(invitation.recipient_id);
  }
  for (const [id, { button, nickname }] of friendInviteButtons) {
    const pending = friendInvitesInFlight.has(id);
    const status = members.has(id) ? "В команде" : invited.has(id) ? "Приглашение отправлено" : "";
    const label = status ? `${nickname}: ${status}`
      : pending ? `Приглашаем ${nickname}` : `Пригласить ${nickname}`;
    button.classList.toggle("is-invited", Boolean(status));
    button.disabled = Boolean(status) || pending;
    button.title = label;
    button.setAttribute("aria-label", label);
  }
}

function renderInviteFriends(friends) {
  friendInviteButtons.clear();
  const list = $("invite-friend-list");
  list.replaceChildren(...friends.map((friend) => {
    const avatar = node("span", "friend-invite-avatar", initials(friend.display_name));
    avatar.setAttribute("aria-hidden", "true");
    const profile = node("div", "friend-invite-profile");
    profile.append(node("strong", "", friend.display_name));
    if (friend.nickname !== friend.display_name) {
      profile.append(node("span", "muted small", friend.nickname));
    }
    const button = node("button", "friend-invite-action");
    button.type = "button";
    const plus = icon("plus");
    const check = icon("check");
    plus.classList.add("invite-action-plus");
    check.classList.add("invite-action-check");
    button.append(plus, check);
    button.addEventListener("click", () => inviteFriend(friend));
    friendInviteButtons.set(friend.id, { button, nickname: friend.nickname });
    const row = node("li", "friend-invite-row");
    row.append(avatar, profile, button);
    return row;
  }));
  updateFriendInviteButtons();
  list.hidden = friends.length === 0;
  $("invite-friends-message").textContent = friends.length ? "" : "Друзей пока нет.";
}

async function loadInviteFriends() {
  const team = state.card;
  const session = state.session;
  if (!team || team.captain_id !== session?.user.id) return;
  const version = ++inviteFriendsVersion;
  $("invite-friends-message").textContent = "Загружаем друзей…";
  try {
    const friends = await request("/api/v1/me/friends");
    if (state.card === team && state.session === session && version === inviteFriendsVersion) {
      renderInviteFriends(friends);
    }
  } catch (error) {
    if (state.card !== team || state.session !== session || version !== inviteFriendsVersion) return;
    if (error.status === 401) onPrivateActionError(error, "invite-friends-message");
    else $("invite-friends-message").textContent = "Не удалось загрузить друзей.";
  }
}

function refreshTeamInvitations() {
  loadSentInvitations();
  loadInviteFriends();
}

async function sendTeamInvitation(team, session, nickname) {
  $("invite-message").textContent = "";
  try {
    const invitation = await request(`/api/v1/teams/${team.id}/invitations`, {
      method: "POST", csrf: session.csrf_token, body: { nickname },
    });
    if (state.card !== team || state.session !== session) return false;
    sentInvitations = [...sentInvitations.filter((item) => item.id !== invitation.id), invitation];
    updateFriendInviteButtons();
    $("invite-message").textContent = `Приглашение отправлено игроку ${nickname}.`;
    loadSentInvitations();
    return true;
  } catch (error) {
    if (state.card === team && state.session === session) onPrivateActionError(error, "invite-message");
    return false;
  }
}

async function inviteFriend(friend) {
  const team = state.card;
  const session = state.session;
  const action = friendInviteButtons.get(friend.id);
  if (!team || team.captain_id !== session?.user.id || !action || action.button.disabled) return;
  friendInvitesInFlight.add(friend.id);
  updateFriendInviteButtons();
  await sendTeamInvitation(team, session, friend.nickname);
  if (state.card !== team || state.session !== session) return;
  friendInvitesInFlight.delete(friend.id);
  updateFriendInviteButtons();
}

async function invitePlayer(event) {
  event.preventDefault();
  const team = state.card;
  const session = state.session;
  const button = event.currentTarget.querySelector("button");
  if (!team || team.captain_id !== session?.user.id || button.disabled) return;
  const input = $("invite-nickname");
  const nickname = input.value.trim();
  if (!isNickname(nickname)) {
    $("invite-message").textContent = "Проверь никнейм игрока.";
    return;
  }
  button.disabled = true;
  const sent = await sendTeamInvitation(team, session, nickname);
  if (state.card !== team || state.session !== session) return;
  if (sent && input.value.trim() === nickname) input.value = "";
  button.disabled = false;
}

function renderCard(team) {
  state.card = team;
  $("team-banner").dataset.game = team.game_code;
  $("card-game").textContent = gameLabels[team.game_code] || team.game_code;
  $("card-name").textContent = team.name;
  $("card-emblem").textContent = initials(team.name);
  $("roster-count").textContent = `${team.member_ids.length} из 5 мест занято`;
  $("captain-badge").hidden = state.session?.user.id !== team.captain_id;
  $("team-chat").hidden = !team.member_ids.includes(state.session?.user.id);
  const slots = [];
  for (let index = 0; index < 5; index += 1) {
    const id = team.member_ids[index];
    const slot = node("article", `roster-slot${id ? "" : " free-slot"}`);
    const avatar = node("div", "player-avatar");
    const own = state.session?.user.id === id;
    const name = id ? (own ? state.session.user.display_name : (id === team.captain_id ? "Капитан команды" : "Игрок команды")) : "Свободное место";
    avatar.setAttribute("aria-hidden", "true");
    if (id) avatar.textContent = own ? initials(name) : "К";
    else avatar.append(icon("plus"));
    slot.append(avatar, node("h3", "", name), node("p", "", id ? (id === team.captain_id ? "Капитан" : "Участник") : `Слот ${index + 1}`));
    slots.push(slot);
  }
  $("roster").replaceChildren(...slots);
  const isCaptain = state.session?.user.id === team.captain_id;
  $("sent-invitations").hidden = !isCaptain;
  if (isCaptain) refreshTeamInvitations();
  document.title = `${team.name} — OpenTournament`;
}

async function loadCard(id) {
  const version = ++cardVersion;
  state.card = null;
  $("card-loading").hidden = false;
  $("card-error").hidden = true;
  $("card-content").hidden = true;
  try {
    const team = await request(`/api/v1/teams/${id}`);
    if (version !== cardVersion) return;
    renderCard(team);
    $("card-content").hidden = false;
  } catch (error) {
    if (version !== cardVersion) return;
    $("card-error").hidden = false;
    $("card-error-title").textContent = error.status === 404 ? "Команда не найдена" : "Не удалось открыть команду";
    $("card-error-text").textContent = error.status === 404 ? "Проверь ссылку или вернись к своим командам." : "Попробуй открыть карточку ещё раз.";
    $("card-retry").hidden = error.status === 404;
  } finally {
    if (version === cardVersion) $("card-loading").hidden = true;
  }
}

function revealHeader() {
  document.documentElement.classList.remove("header-hidden");
}

function setupScrollHeader() {
  const topbar = document.querySelector(".topbar");
  const sidebar = document.querySelector(".sidebar");
  let previousY = Math.max(0, window.scrollY);
  let downwardDistance = 0;
  let hideAfter;

  function updateBounds() {
    hideAfter = topbar.offsetHeight + (window.matchMedia("(max-width:850px)").matches ? sidebar.offsetHeight : 0);
    previousY = Math.max(0, window.scrollY);
    downwardDistance = 0;
    revealHeader();
  }

  window.addEventListener("scroll", () => {
    // Clamp elastic overscroll so a bounce is not mistaken for a change of direction.
    const bottom = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
    const y = Math.min(bottom, Math.max(0, window.scrollY));
    const movement = y - previousY;
    previousY = y;
    if (document.querySelector("dialog[open]")) return;
    if (y <= hideAfter || movement < 0 || topbar.querySelector(":focus-visible") || sidebar.querySelector(":focus-visible")) {
      downwardDistance = 0;
      revealHeader();
    } else if (movement > 0) {
      downwardDistance += movement;
      if (downwardDistance >= 8) {
        setInboxOpen(false);
        document.documentElement.classList.add("header-hidden");
      }
    }
  }, { passive: true });
  topbar.addEventListener("focusin", revealHeader);
  sidebar.addEventListener("focusin", revealHeader);
  window.addEventListener("resize", updateBounds);
  updateBounds();
}

function isTournamentPath(path) {
  return path === "/tournaments" || path.startsWith("/tournaments/");
}

function renderRoute() {
  revealHeader();
  chat.close();
  setInboxOpen(false);
  cardVersion += 1;
  resetSentInvitations();
  const requested = location.pathname;
  const path = state.session || requested === "/" ? requested : "/";
  if (requested !== "/" && !state.session && state.sessionStatus === "guest") {
    pendingRoute = location.pathname + location.search + location.hash;
    history.replaceState({}, "", "/");
    openAuth("login");
    formMessage("auth-message", "Войди, чтобы открыть страницу.", true);
  }
  const match = path.match(/^\/teams\/([0-9a-f-]{36})$/i);
  if (!match) state.card = null;
  $("teams-page").hidden = path !== "/";
  $("games-page").hidden = path !== "/games";
  $("friends-page").hidden = path !== "/friends";
  $("team-page").hidden = !match;
  const activeNav = isTournamentPath(path) ? "tournaments" : ({ "/games": "games", "/friends": "friends" }[path] || "teams");
  document.querySelectorAll("[data-nav]").forEach((link) => {
    if (link.dataset.nav === activeNav) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
  const title = state.session
    ? { teams: "Мои команды", games: "Игры", tournaments: "Турниры", friends: "Друзья" }[activeNav]
    : "Любительские турниры";
  const section = { teams: "Командная площадка", games: "Каталог дисциплин", tournaments: "Турниры", friends: "Друзья" }[activeNav];
  $("topbar-section").textContent = state.session ? (match ? "Команда / Состав" : section) : "Любительские турниры";
  document.title = `${title} — OpenTournament`;
  tournamentPages.render(path);
  if (match) loadCard(match[1]);
  if (path === "/friends") loadFriends();
}

function go(path) {
  history.pushState({}, "", path);
  renderRoute();
  window.scrollTo({ top: 0 });
  $("main").focus({ preventScroll: true });
}

document.addEventListener("click", (event) => {
  if (!event.target.closest("#inbox, #inbox-toggle")) setInboxOpen(false);
  const link = event.target.closest("a[data-route]");
  if (link && !event.ctrlKey && !event.metaKey && !event.shiftKey && event.button === 0) {
    event.preventDefault();
    go(new URL(link.href).pathname);
  }
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !$("inbox").hidden && !document.querySelector("dialog[open]")) {
    setInboxOpen(false);
    $("inbox-toggle").focus();
  }
});
document.querySelectorAll("[data-auth]").forEach((button) => button.addEventListener("click", () => { afterLogin = false; openAuth(button.dataset.auth); }));
document.querySelectorAll("[data-auth-mode]").forEach((button) => button.addEventListener("click", () => setAuthMode(button.dataset.authMode)));
$("auth-dialog").addEventListener("close", () => {
  if (!state.session) pendingRoute = null;
});
document.querySelectorAll("[data-create]").forEach((button) => button.addEventListener("click", () => startCreate()));
document.querySelectorAll("[data-close]").forEach((button) => button.addEventListener("click", () => $(button.dataset.close).close()));
document.querySelectorAll("dialog").forEach((dialog) => dialog.addEventListener("cancel", (event) => { if (dialog.querySelector("form").dataset.pending === "true") event.preventDefault(); }));
document.querySelectorAll("[data-reload-games]").forEach((button) => button.addEventListener("click", loadGames));
$("auth-form").addEventListener("submit", submitAuth);
$("create-form").addEventListener("submit", submitCreate);
$("create-recheck").addEventListener("click", recheckCreation);
$("create-game-options").addEventListener("change", updateCreateSubmit);
$("logout-button").addEventListener("click", logout);
$("team-chat").addEventListener("click", () => {
  if (state.card) chat.openTeam(state.card);
});
$("teams-retry").addEventListener("click", () => state.session ? retryTeamsAndCreation() : restoreSession());
$("notice-retry").addEventListener("click", () => noticeAction?.());
$("card-retry").addEventListener("click", renderRoute);
$("inbox-toggle").addEventListener("click", () => {
  const open = $("inbox").hidden;
  setInboxOpen(open);
  if (open) refreshInbox();
});
$("inbox-refresh").addEventListener("click", () => refreshInbox());
$("sent-refresh").addEventListener("click", refreshTeamInvitations);
$("invite-form").addEventListener("submit", invitePlayer);
$("friends-refresh").addEventListener("click", () => loadFriends());
$("friend-form").addEventListener("submit", addFriend);
$("password-toggle").addEventListener("click", () => {
  const showing = $("auth-password").type === "password";
  $("auth-password").type = showing ? "text" : "password";
  $("password-toggle").setAttribute("aria-label", showing ? "Скрыть пароль" : "Показать пароль");
  $("password-toggle").setAttribute("aria-pressed", String(showing));
});
window.addEventListener("popstate", renderRoute);
const chat = setupChat({ getSession: () => state.session, expireSession: () => setSession(null) });
const notifications = setupNotifications({
  getSession: () => state.session,
  onCount: (count) => { unreadNotifications = count; renderInboxCount(); },
  onError: onPrivateActionError,
});
const tournamentPages = setupTournaments({
  getSession: () => state.session,
  getGames: () => state.games,
  go,
  signIn: () => { afterLogin = false; openAuth("login"); },
  gameLabels,
});
document.addEventListener("visibilitychange", refreshLiveLists);
window.setInterval(refreshLiveLists, 5000);
setupScrollHeader();
renderRoute();
renderFilters();
renderAccount();
renderTeams();
renderGames();
restoreSession();
loadGames();
