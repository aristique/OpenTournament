function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function fixtureCard(match, teams) {
  const card = element("li", "bracket-fixture");
  const header = element("div", "bracket-fixture-heading");
  header.append(element("strong", "", match.id), element("span", "muted small", `BO${match.best_of}`));
  const slots = element("ul", "bracket-slots");
  for (const slot of match.slots) {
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
    slots.append(row);
  }
  card.append(header, slots);
  if (match.stage === "reset") {
    card.append(element("p", "muted small", "Если первый гранд-финал выиграет команда из нижней сетки."));
  }
  return card;
}

export function renderBracket(container, bracket) {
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
      rounds.get(match.round_number).append(fixtureCard(match, teams));
    }
    band.append(track);
    return band;
  }));
}
