import { request } from "./api.js";

const $ = (id) => document.getElementById(id);
const statuses = {
  pending: "На рассмотрении",
  accepted: "Принята",
  rejected: "Отклонена",
  withdrawn: "Отозвана",
};

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function actionButton(text, style = "outline") {
  const button = element("button", `button button-${style} button-small`, text);
  button.type = "button";
  return button;
}

export function setupTournamentEntries(getSession) {
  let tournament = null;
  let version = 0;
  const submissions = new Set();

  const basePath = () => `/api/v1/tournaments/${tournament.id}/entries`;
  const isOpen = () => tournament.status === "registration_open"
    && Date.parse(tournament.registration_deadline) > Date.now();

  function clear() {
    version += 1;
    tournament = null;
    $("tournament-entries").hidden = true;
    $("entry-form").hidden = true;
    for (const id of [
      "accepted-teams-count", "accepted-teams-message", "entry-action-message", "entry-form-hint",
      "my-entries-message", "entries-review-message", "manage-entries-message",
    ]) $(id).textContent = "";
    for (const id of ["accepted-teams-list", "my-entries-list", "manage-entries-list"]) {
      $(id).replaceChildren();
    }
  }

  function show(item) {
    clear();
    if (item.status === "draft") return;
    tournament = item;
    $("tournament-entries").hidden = false;
    refresh();
  }

  function renderAccepted(result) {
    $("accepted-teams-count").textContent = `${result.accepted_teams.length} / ${result.capacity}`;
    $("accepted-teams-list").replaceChildren(...result.accepted_teams.map((team) => {
      const row = element("li", "entry-row");
      const link = element("a", "invitation-team-link", team.team_name);
      link.href = `/teams/${team.team_id}`;
      link.dataset.route = "";
      row.append(link);
      return row;
    }));
    return result.accepted_teams.length ? "" : "Пока никого не приняли.";
  }

  function renderTeamChoices(teams, ownEntries) {
    const session = getSession();
    const ownTeams = teams.filter((team) => team.captain_id === session.user.id && team.game_code === tournament.game_code);
    const activeTeams = new Set(ownEntries.filter((entry) => entry.status === "pending" || entry.status === "accepted")
      .map((entry) => entry.team_id));
    const eligible = ownTeams.filter((team) => team.member_ids.length === 5 && !activeTeams.has(team.id));
    $("entry-team").replaceChildren(...eligible.map((team) => new Option(team.name, team.id)));
    $("entry-form").hidden = !isOpen() || eligible.length === 0;
    if (!isOpen()) return "Срок подачи заявок истёк.";
    return eligible.length || activeTeams.size ? ""
      : "Подать заявку может капитан команды из пяти игроков в этой дисциплине.";
  }

  function snapshotView(snapshot) {
    const details = element("details", "entry-snapshot");
    details.append(element("summary", "", "Состав на момент допуска"));
    const players = element("ul");
    for (const player of snapshot.players) {
      const identity = player.display_name === player.nickname
        ? player.nickname : `${player.display_name} · ${player.nickname}`;
      const role = player.id === snapshot.captain_id ? " (капитан)" : "";
      players.append(element("li", "", identity + role));
    }
    details.append(players);
    return details;
  }

  function decisionForm(entry, decision, label) {
    const details = element("details", "entry-reason");
    details.append(element("summary", "button button-outline button-small", label));
    const form = element("form");
    form.method = "post";
    const wrapper = element("label", "field");
    const input = element("textarea");
    input.name = "reason";
    input.maxLength = 500;
    input.rows = 2;
    input.required = true;
    wrapper.append(element("span", "", "Причина"), input);
    const button = actionButton("Подтвердить");
    button.type = "submit";
    form.append(wrapper, button);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const reason = input.value.trim();
      if (!reason) {
        $("entries-review-message").textContent = "Укажи причину.";
        input.focus();
        return;
      }
      mutate(`/${entry.id}/decision`, { decision, reason }, button, "entries-review-message", "Решение сохранено.");
    });
    details.append(form);
    return details;
  }

  function entryRow(entry, organiser) {
    const row = element("li", "entry-row");
    const label = element("div", "invitation-heading");
    const status = tournament.status === "registration_closed" && entry.status === "pending"
      ? "Не допущена" : statuses[entry.status];
    label.append(element("strong", "", entry.team_name), element("span", "entry-status", status));
    row.append(label);
    if (entry.reason) row.append(element("p", "muted small entry-rejection", entry.reason));
    if (entry.roster_snapshot) row.append(snapshotView(entry.roster_snapshot));
    if (!isOpen()) return row;
    const actions = element("div", "entry-actions");
    if (organiser && entry.status === "pending") {
      const accept = actionButton("Принять", "primary");
      accept.addEventListener("click", () => mutate(
        `/${entry.id}/decision`, { decision: "accept" }, accept, "entries-review-message", "Команда принята.",
      ));
      actions.append(accept, decisionForm(entry, "reject", "Отклонить"));
    } else if (organiser && entry.status === "accepted") {
      actions.append(decisionForm(entry, "revoke", "Отозвать допуск"));
    } else if (!organiser && ["pending", "accepted"].includes(entry.status)) {
      const button = actionButton("Отозвать заявку");
      button.addEventListener("click", () => mutate(
        `/${entry.id}/withdraw`, {}, button, "entry-action-message", "Заявка отозвана.",
      ));
      actions.append(button);
    }
    if (actions.childElementCount) row.append(actions);
    return row;
  }

  async function load(result, messageId, render, activeVersion) {
    const message = $(messageId);
    message.textContent = "Загрузка…";
    try {
      const data = await result;
      if (activeVersion === version) message.textContent = render(data);
    } catch (error) {
      if (activeVersion === version) message.textContent = error.message;
    }
  }

  function refresh() {
    if (!tournament) return;
    const activeVersion = ++version;
    const session = getSession();
    const path = basePath();
    const isOwner = session?.user.id === tournament.owner_id;
    $("tournament-my-entries").hidden = !session;
    $("tournament-manage-entries").hidden = !isOwner;
    const loads = [load(request(path), "accepted-teams-message", renderAccepted, activeVersion)];
    if (session) {
      const mine = request(`${path}/mine`);
      loads.push(load(mine, "my-entries-message", (ownEntries) => {
        $("my-entries-list").replaceChildren(...ownEntries.map((entry) => entryRow(entry, false)));
        return ownEntries.length ? "" : "Заявок пока нет.";
      }, activeVersion));
      if (tournament.status === "registration_open") {
        loads.push(load(Promise.all([mine, request("/api/v1/me/teams")]), "entry-form-hint", ([ownEntries, teams]) =>
          renderTeamChoices(teams, ownEntries), activeVersion));
      }
    }
    if (isOwner) {
      loads.push(load(request(`${path}/manage`), "manage-entries-message", (entries) => {
        $("manage-entries-list").replaceChildren(...entries.map((entry) => entryRow(entry, true)));
        return entries.length ? "" : "Заявок пока нет.";
      }, activeVersion));
    }
    return Promise.all(loads);
  }

  async function mutate(suffix, body, button, messageId, success) {
    const session = getSession();
    const item = tournament;
    if (!session || !item) return;
    const path = basePath() + suffix;
    if (submissions.has(path)) return;
    submissions.add(path);
    button.disabled = true;
    $(messageId).textContent = "";
    try {
      await request(path, { method: "POST", csrf: session.csrf_token, body });
      if (tournament === item && getSession() === session) {
        $(messageId).textContent = success;
        await refresh();
      }
    } catch (error) {
      if (tournament === item && getSession() === session) $(messageId).textContent = error.message;
    } finally {
      submissions.delete(path);
      button.disabled = false;
    }
  }

  $("refresh-entries").addEventListener("click", refresh);
  $("entry-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const team_id = $("entry-team").value;
    if (team_id) mutate("", { team_id }, event.currentTarget.querySelector("button"), "entry-action-message", "Заявка подана.");
  });

  return { show, clear };
}
