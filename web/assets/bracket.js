const responsiveViews = new WeakMap();

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function fixtureCard(match, teams, editScore, openSource) {
  const card = element("li", "bracket-fixture");
  card.dataset.matchId = match.id;
  card.dataset.status = match.status;
  card.tabIndex = -1;
  const header = element("div", "bracket-fixture-heading");
  header.append(element("strong", "", match.id), element("span", "muted small", `BO${match.best_of}`));
  const slots = element("ul", "bracket-slots");
  if (match.status === "not_required") {
    card.append(header, element("p", "muted small", "Повтор не понадобился."));
    return card;
  }
  for (const [index, slot] of match.slots.entries()) {
    const source = slot.outcome === "loser" ? "Проигравший" : "Победитель";
    const row = element("li");
    if (slot.team_id) {
      const link = element("a", "", teams.get(slot.team_id));
      link.href = `/teams/${slot.team_id}`;
      link.dataset.route = "";
      row.append(link);
    } else {
      row.className = "muted";
      const origin = element("button", "bracket-source", `${source} ${slot.match_id}`);
      origin.type = "button";
      origin.addEventListener("click", () => openSource(slot.match_id));
      row.append(origin);
    }
    if (match.result) {
      row.classList.add("scored-slot");
      if (slot.team_id === match.result.winner_id) row.classList.add("winning-slot");
      row.append(element("strong", "", index === 0 ? match.result.left_score : match.result.right_score));
    }
    slots.append(row);
  }
  card.append(header, slots);
  card.append(element("p", "bracket-match-state small", {
    ready: "Можно играть", completed: "Сыгран", waiting: "Ожидает результата",
  }[match.status] || ""));
  if (match.history?.length) {
    const history = element("details", "score-history");
    history.append(element("summary", "small", "История счёта"));
    const revisions = element("ul", "bracket-slots");
    for (const result of [match.result, ...match.history]) {
      const line = element("li", "small", `${result.left_score}:${result.right_score}`);
      if (result.reason) line.append(element("p", "muted small", result.reason));
      revisions.append(line);
    }
    history.append(revisions);
    card.append(history);
  }
  if (match.stage === "reset" && match.status === "waiting") {
    card.append(element("p", "muted small", "Если первый гранд-финал выиграет команда из нижней сетки."));
  }
  if (editScore && (match.status === "ready" || match.can_correct)) {
    const button = element("button", "button button-outline button-small score-action",
      match.can_correct ? "Исправить счёт" : "Внести счёт");
    button.type = "button";
    button.addEventListener("click", () => editScore(match, teams));
    card.append(button);
  }
  return card;
}

export function renderBracket(container, bracket, editScore) {
  responsiveViews.get(container)?.abort();
  const responsive = new AbortController();
  responsiveViews.set(container, responsive);
  const previous = new Map([...container.querySelectorAll(".bracket-band")]
    .map((band) => [band.dataset.stage, band.querySelector("select")?.value]));
  const teams = new Map(bracket.teams.map((team) => [team.team_id, team.team_name]));
  const double = bracket.bracket_format === "double_elimination";
  const bands = double ? [
    { title: "Верхняя сетка", stages: ["upper"] },
    { title: "Нижняя сетка", stages: ["lower"] },
    { title: "Финалы", stages: ["grand_final", "reset"] },
  ] : [{ title: "Основная сетка", stages: ["upper"] }];
  const destinations = new Map();
  const restore = [];
  const motion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";
  function openSource(id) {
    const target = destinations.get(id);
    if (!target) return;
    target.selectRound();
    target.card.focus({ preventScroll: true });
    target.card.scrollIntoView({ block: "center", inline: "nearest", behavior: motion() });
  }
  container.replaceChildren(...bands.map(({ title, stages }) => {
    const band = element("div", "bracket-band");
    band.dataset.stage = stages[0];
    const track = element("div", "bracket-rounds");
    track.tabIndex = 0;
    track.setAttribute("aria-label", title || "Раунды турнира");
    track.setAttribute("role", "region");
    const heading = element("div", "bracket-band-heading");
    heading.append(element("h3", "", title));
    const controls = element("div", "bracket-navigation");
    const select = element("select", "bracket-round-select");
    select.setAttribute("aria-label", `Раунд — ${title}`);
    const back = element("button", "button button-outline button-icon", "←");
    const forward = element("button", "button button-outline button-icon", "→");
    back.type = forward.type = "button";
    back.setAttribute("aria-label", `Предыдущий раунд — ${title}`);
    forward.setAttribute("aria-label", `Следующий раунд — ${title}`);
    controls.append(back, select, forward);
    heading.append(controls);
    band.append(heading);
    const rounds = new Map();
    function selectRound(value, scroll = true) {
      select.value = String(value);
      for (const [number, round] of rounds) round.classList.toggle("is-selected", String(number) === select.value);
      back.disabled = select.selectedIndex <= 0;
      forward.disabled = select.selectedIndex >= select.options.length - 1;
      if (scroll && window.matchMedia("(min-width: 701px)").matches) {
        track.scrollTo({ left: rounds.get(Number(select.value)).offsetLeft, behavior: motion() });
      }
    }
    for (const match of bracket.matches) {
      if (!stages.includes(match.stage)) continue;
      if (!rounds.has(match.round_number)) {
        const count = bracket.matches.filter((item) => item.stage === match.stage && item.round_number === match.round_number).length;
        const label = match.stage === "reset" ? "Повтор финала"
          : match.stage === "grand_final" ? "Гранд-финал"
          : match.stage === "lower" ? `Раунд ${match.round_number}`
          : count === 1 ? (double ? "Финал верхней сетки" : "Финал")
          : count === 2 ? "Полуфинал" : count === 4 ? "Четвертьфинал" : `1/${count} финала`;
        const round = element("div", "bracket-round");
        const fixtures = element("ul", "bracket-fixtures");
        round.append(element("h4", "", label), fixtures);
        track.append(round);
        rounds.set(match.round_number, round);
        select.add(new Option(label, String(match.round_number)));
      }
      const card = fixtureCard(match, teams, editScore, openSource);
      rounds.get(match.round_number).querySelector("ul").append(card);
      destinations.set(match.id, { card, selectRound: () => selectRound(match.round_number) });
    }
    select.addEventListener("change", () => selectRound(select.value));
    back.addEventListener("click", () => selectRound(select.options[select.selectedIndex - 1].value));
    forward.addEventListener("click", () => selectRound(select.options[select.selectedIndex + 1].value));
    const ready = bracket.matches.find((match) => stages.includes(match.stage) && match.status === "ready");
    const saved = previous.get(stages[0]);
    const lastPlayed = bracket.matches.filter((match) => stages.includes(match.stage) && match.status === "completed").at(-1);
    const initial = [...select.options].some((option) => option.value === saved) ? saved
      : (bracket.champion_id ? lastPlayed?.round_number : ready?.round_number) || select.options[0].value;
    selectRound(initial, false);
    restore.push(() => { if (track.isConnected) selectRound(select.value); });
    band.append(track);
    return band;
  }));
  for (const restoreRound of restore) restoreRound();
  window.matchMedia("(min-width: 701px)").addEventListener("change", () => {
    for (const restoreRound of restore) restoreRound();
  }, { signal: responsive.signal });
  if (bracket.champion_id) {
    const winner = element("p", "bracket-champion");
    const link = element("a", "invitation-team-link", teams.get(bracket.champion_id));
    link.href = `/teams/${bracket.champion_id}`;
    link.dataset.route = "";
    winner.append("Победитель турнира · ", link);
    container.prepend(winner);
  }
}
