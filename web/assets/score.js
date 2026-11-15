import { request } from "./api.js";

const $ = (id) => document.getElementById(id);

export function setupScore({ getSession, onSaved }) {
  const dialog = $("score-dialog");
  const form = $("score-form");
  const left = $("score-left");
  const right = $("score-right");
  const reason = $("score-reason");
  const submit = $("score-submit");
  let active = null;

  function preview() {
    if (!active) return false;
    const a = left.valueAsNumber;
    const b = right.valueAsNumber;
    const required = Math.floor(active.match.best_of / 2) + 1;
    const valid = [a, b].every((value) => Number.isInteger(value) && value >= 0)
      && Math.max(a, b) === required && Math.min(a, b) < required;
    const previous = active.match.result;
    const correctionReady = !previous || (reason.value.trim() && (
      a !== previous.left_score || b !== previous.right_score
    ));
    submit.disabled = !valid || !correctionReady || form.dataset.pending === "true";
    $("score-preview").textContent = "";
    if (!valid) return false;
    const { match, bracket, teams } = active;
    const winner = match.slots[a > b ? 0 : 1].team_id;
    const next = bracket.matches.filter((candidate) => candidate.stage !== "reset"
      && candidate.slots.some((slot) => slot.match_id === match.id && slot.outcome === "winner"));
    const drop = bracket.matches.find((candidate) => candidate.stage === "lower"
      && candidate.slots.some((slot) => slot.match_id === match.id && slot.outcome === "loser"));
    const advance = match.stage === "grand_final" && b > a ? "Понадобится повтор гранд-финала."
      : next.length ? `Следующая встреча — ${next.map(({ id }) => id).join(", ")}.`
        : "Этот результат определит чемпиона.";
    $("score-preview").textContent = `Победитель — ${teams.get(winner)}. ${advance}${drop ? ` Проигравший перейдёт в ${drop.id}.` : ""}`;
    return Boolean(correctionReady);
  }

  function open(tournament, bracket, match, teams) {
    if (!getSession() || dialog.open || form.dataset.pending === "true") return;
    active = { tournament, bracket, match, teams };
    form.reset();
    $("score-error").textContent = "";
    $("score-title").textContent = match.result
      ? `Исправить счёт ${match.id}` : `Счёт встречи ${match.id}`;
    $("score-format").textContent = `BO${match.best_of} · до ${Math.floor(match.best_of / 2) + 1} побед`;
    $("score-left-team").textContent = teams.get(match.slots[0].team_id);
    $("score-right-team").textContent = teams.get(match.slots[1].team_id);
    left.max = right.max = Math.floor(match.best_of / 2) + 1;
    $("score-reason-field").hidden = !match.result;
    reason.required = Boolean(match.result);
    if (match.result) {
      left.value = match.result.left_score;
      right.value = match.result.right_score;
    }
    preview();
    dialog.showModal();
    left.focus();
  }

  form.addEventListener("input", preview);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const session = getSession();
    const context = active;
    if (!context || !session || form.dataset.pending === "true" || !preview()) return;
    const { match, tournament } = context;
    const editing = Boolean(match.result);
    const body = {
      left_score: left.valueAsNumber, right_score: right.valueAsNumber,
      expected_version: match.result?.version ?? 0,
      ...(editing ? { reason: reason.value.trim() } : {}),
    };
    form.dataset.pending = "true";
    $("score-error").textContent = "";
    submit.disabled = left.disabled = right.disabled = reason.disabled = true;
    dialog.querySelector("[data-close]").disabled = true;
    try {
      await request(`/api/v1/me/tournaments/${tournament.id}/matches/${match.id}/${editing ? "corrections" : "result"}`, {
        method: editing ? "POST" : "PUT", body, csrf: session.csrf_token,
      });
      if (active === context) {
        dialog.close();
        await onSaved(tournament);
      }
    } catch (error) {
      if (active === context) $("score-error").textContent = error.message;
    } finally {
      delete form.dataset.pending;
      left.disabled = right.disabled = reason.disabled = false;
      dialog.querySelector("[data-close]").disabled = false;
      preview();
    }
  });
  return { open, close: () => { active = null; dialog.close(); } };
}
