"use strict";

const zone = "Europe/Paris";
const dateKeyFormat = new Intl.DateTimeFormat("sv-SE", { timeZone: zone });
const timeFormat = new Intl.DateTimeFormat("fr-FR", {
  timeZone: zone, hour: "2-digit", minute: "2-digit",
});
const shortDay = new Intl.DateTimeFormat("fr-FR", { timeZone: "UTC", weekday: "short" });
const longDay = new Intl.DateTimeFormat("fr-FR", {
  timeZone: "UTC", weekday: "long", day: "numeric", month: "long",
});
const dayMonth = new Intl.DateTimeFormat("fr-FR", { timeZone: "UTC", day: "numeric", month: "long" });
const dayYear = new Intl.DateTimeFormat("fr-FR", {
  timeZone: "UTC", day: "numeric", month: "long", year: "numeric",
});
const byId = (id) => document.getElementById(id);
const make = (tag, text, className = "") => {
  const element = document.createElement(tag);
  element.textContent = text;
  element.className = className;
  return element;
};
const todayKey = () => dateKeyFormat.format(new Date());
const asDay = (key) => new Date(key + "T12:00:00Z");
const moveDay = (key, amount) => {
  const date = asDay(key);
  date.setUTCDate(date.getUTCDate() + amount);
  return date.toISOString().slice(0, 10);
};
const keyOf = (timestamp) => dateKeyFormat.format(new Date(timestamp));
const clock = (timestamp) => timeFormat.format(new Date(timestamp));

let selected = todayKey();
let snapshot;
let requestFailed = false;
let loading = false;

function rangeTitle(monday, sunday) {
  const first = asDay(monday);
  const last = asDay(sunday);
  if (first.getUTCFullYear() !== last.getUTCFullYear()) {
    return dayYear.format(first) + " – " + dayYear.format(last);
  }
  const start = first.getUTCMonth() === last.getUTCMonth() ? first.getUTCDate() : dayMonth.format(first);
  return start + " – " + dayYear.format(last);
}

function showLesson(lesson) {
  const card = byId("lesson-template").content.cloneNode(true);
  const start = card.querySelector(".lesson-start");
  const end = card.querySelector(".lesson-end");
  start.dateTime = lesson.start;
  start.textContent = clock(lesson.start);
  end.dateTime = lesson.end;
  end.textContent = clock(lesson.end);
  card.querySelector("h3").textContent = lesson.title;

  const location = card.querySelector(".lesson-location");
  location.textContent = [lesson.room, lesson.campus].filter(Boolean).join(" · ");
  location.hidden = !location.textContent;
  const meta = card.querySelector(".lesson-meta");
  meta.textContent = [lesson.teacher, modalityLabel(lesson.modality)].filter(Boolean).join(" · ");
  meta.hidden = !meta.textContent;
  const details = card.querySelector(".lesson-details");
  details.querySelector("p").textContent = lesson.comment;
  details.hidden = !lesson.comment;
  return card;
}

function modalityLabel(value) {
  const labels = {
    PRESENTIEL: "Présentiel", DISTANCIEL: "À distance", HYBRIDE: "Hybride",
    IN_PERSON: "Présentiel", REMOTE: "À distance", ONLINE: "À distance",
  };
  return labels[value] ?? value.replaceAll("_", " ");
}

function showUpcoming(lessons) {
  const panel = byId("upcoming");
  panel.replaceChildren();
  const now = Date.now();
  const upcoming = lessons.find((lesson) => new Date(lesson.end).getTime() > now);
  if (!upcoming) {
    panel.append(make("p", snapshot?.fetched_at ? "Aucun autre créneau connu." : "En attente du planning.", "next-empty"));
    return;
  }
  const active = new Date(upcoming.start).getTime() <= now;
  const date = longDay.format(asDay(keyOf(upcoming.start)));
  const when = active ? "En cours · jusqu’à " + clock(upcoming.end) : date + " · " + clock(upcoming.start);
  const button = make("button", "Voir le créneau", "next-link");
  button.type = "button";
  button.addEventListener("click", () => {
    selected = keyOf(upcoming.start);
    render();
    const heading = byId("day-heading");
    heading.tabIndex = -1;
    heading.focus();
  });
  panel.append(make("p", when, "next-time"), make("h3", upcoming.title), button);
}

function render(focusDay = false) {
  const today = todayKey();
  const weekday = (asDay(selected).getUTCDay() + 6) % 7;
  const monday = moveDay(selected, -weekday);
  const sunday = moveDay(monday, 6);
  const lessons = snapshot?.lessons ?? [];
  const counts = new Map();
  for (const lesson of lessons) {
    const key = keyOf(lesson.start);
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }

  byId("today-label").textContent = longDay.format(asDay(today));
  byId("week-range").textContent = rangeTitle(monday, sunday);
  const strip = byId("week-days");
  strip.replaceChildren();
  for (let offset = 0; offset < 7; offset += 1) {
    const key = moveDay(monday, offset);
    const date = asDay(key);
    const count = counts.get(key) ?? 0;
    const button = make("button", "", "day-button");
    button.type = "button";
    button.dataset.day = key;
    button.setAttribute("aria-pressed", String(key === selected));
    button.setAttribute("aria-label", longDay.format(date) + ", " + count + (count > 1 ? " créneaux" : " créneau"));
    if (key === today) button.setAttribute("aria-current", "date");
    if (count) button.classList.add("has-lessons");
    button.append(make("span", shortDay.format(date), "day-name"), make("strong", date.getUTCDate(), "day-number"));
    strip.append(button);
    if (focusDay && key === selected) button.focus();
  }

  byId("day-heading").textContent = longDay.format(asDay(selected));
  const dayLessons = lessons.filter((lesson) => keyOf(lesson.start) === selected);
  const covered = snapshot?.fetched_at && selected >= keyOf(snapshot.start) && selected < keyOf(snapshot.end);
  byId("day-count").textContent = covered
    ? dayLessons.length + (dayLessons.length > 1 ? " créneaux" : " créneau") : "";
  byId("lesson-list").replaceChildren(...dayLessons.map(showLesson));

  const empty = byId("empty-state");
  empty.hidden = dayLessons.length > 0;
  if (!empty.hidden) {
    if (covered) empty.textContent = "Aucun cours prévu ce jour.";
    else if (snapshot?.fetched_at) empty.textContent = "Ce jour est hors de la période synchronisée.";
    else if (requestFailed) empty.textContent = "Impossible de charger le planning. Réessaie dans un instant.";
    else if (snapshot) empty.textContent = "Le planning apparaîtra après la première synchronisation MyGES.";
    else empty.textContent = "Chargement…";
  }

  const status = byId("sync-status");
  status.classList.toggle("status-warning", requestFailed);
  if (snapshot?.fetched_at) {
    const since = dayMonth.format(asDay(keyOf(snapshot.fetched_at))) + " à " + clock(snapshot.fetched_at);
    status.textContent = (requestFailed ? "Connexion interrompue · dernière mise à jour le " : "Synchronisé avec MyGES le ") + since;
  } else {
    status.textContent = requestFailed ? "Connexion au serveur indisponible" : "En attente de la synchronisation MyGES";
  }
  showUpcoming(lessons);
}

async function load() {
  if (loading) return;
  loading = true;
  try {
    const response = await fetch(byId("agenda").dataset.planningUrl, { cache: "no-store" });
    if (response.status === 401) {
      window.location.replace(byId("agenda-home").href);
      return;
    }
    if (!response.ok) throw new Error("Échec du chargement");
    snapshot = await response.json();
    requestFailed = false;
  } catch {
    requestFailed = true;
  } finally {
    loading = false;
    render();
  }
}

byId("week-days").addEventListener("click", (event) => {
  const button = event.target.closest("[data-day]");
  if (!button) return;
  selected = button.dataset.day;
  render(true);
});
byId("previous").addEventListener("click", () => { selected = moveDay(selected, -7); render(); });
byId("next").addEventListener("click", () => { selected = moveDay(selected, 7); render(); });
byId("today").addEventListener("click", () => { selected = todayKey(); render(); load(); });
document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
window.addEventListener("online", load);
window.setInterval(() => { if (!document.hidden) load(); }, 120_000);
render();
load();
