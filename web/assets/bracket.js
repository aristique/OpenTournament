function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function fixtureCard(match, teams, editScore) {
  const card = element("li", "bracket-fixture");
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
      row.textContent = `${source} ${slot.match_id}`;
    }
    if (match.result) {
      row.classList.add("scored-slot");
      if (slot.team_id === match.result.winner_id) row.classList.add("winning-slot");
      row.append(element("strong", "", index === 0 ? match.result.left_score : match.result.right_score));
    }
    slots.append(row);
  }
  card.append(header, slots);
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
  const teams = new Map(bracket.teams.map((team) => [team.team_id, team.team_name]));
  const double = bracket.bracket_format === "double_elimination";
  const bands = double ? [
    { title: "Верхняя сетка", stages: ["upper"] },
    { title: "Нижняя сетка", stages: ["lower"] },
    { title: "Финалы", stages: ["grand_final", "reset"] },
  ] : [{ title: "", stages: ["upper"] }];
  const finalRound = Math.max(...bracket.matches.map((match) => match.round_number));
  container.replaceChildren(...bands.map(({ title, stages }) => {
    const band = element("div", "bracket-band");
    const track = element("div", "bracket-rounds");
    track.tabIndex = 0;
    track.setAttribute("aria-label", title || "Раунды турнира");
    track.setAttribute("role", "region");
    if (title) band.append(element("h3", "", title));
    const rounds = new Map();
    for (const match of bracket.matches) {
      if (!stages.includes(match.stage)) continue;
      if (!rounds.has(match.round_number)) {
        const heading = match.stage === "reset" ? "Повтор финала"
          : match.stage === "grand_final" ? "Гранд-финал"
          : !double && match.round_number === finalRound ? "Финал" : `Раунд ${match.round_number}`;
        const round = element("div", "bracket-round");
        const fixtures = element("ul", "bracket-fixtures");
        round.append(element("h4", "", heading), fixtures);
        track.append(round);
        rounds.set(match.round_number, fixtures);
      }
      rounds.get(match.round_number).append(fixtureCard(match, teams, editScore));
    }
    band.append(track);
    return band;
  }));
  if (bracket.champion_id) {
    const winner = element("p", "bracket-champion");
    const link = element("a", "invitation-team-link", teams.get(bracket.champion_id));
    link.href = `/teams/${bracket.champion_id}`;
    link.dataset.route = "";
    winner.append("Победитель турнира · ", link);
    container.prepend(winner);
  }
}
