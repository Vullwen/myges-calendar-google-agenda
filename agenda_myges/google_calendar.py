import hashlib
import html
from datetime import datetime
from urllib.parse import quote

from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import AuthorizedSession
from google.oauth2.service_account import Credentials
from requests import RequestException

SOURCE = "mygesCalendarSource"
RESERVATION = "mygesReservationId"


class CalendarError(RuntimeError):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def event_fields(lesson):
    details = [
        f"Intervenant : {lesson.teacher}" if lesson.teacher else "",
        f"Modalité : {lesson.modality}" if lesson.modality else "",
        lesson.comment,
    ]
    return {
        "summary": lesson.title,
        "location": " · ".join(filter(None, (lesson.room, lesson.campus))),
        "description": html.escape("\n".join(filter(None, details)), quote=False),
        "start": {"dateTime": lesson.start, "timeZone": "Europe/Paris"},
        "end": {"dateTime": lesson.end, "timeZone": "Europe/Paris"},
    }


def event_date(event, key):
    raw = event.get(key, {}).get("dateTime")
    if not raw:
        return None
    try:
        date = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None
    return date if date.tzinfo else None


def fields_changed(event, fields):
    return (
        any(event.get(key, "") != fields[key] for key in ("summary", "location", "description"))
        or any(event_date(event, key) != datetime.fromisoformat(fields[key]["dateTime"]) for key in ("start", "end"))
    )


def properties(event):
    return event.get("extendedProperties", {}).get("private", {})


class Calendar:
    def __init__(self, calendar_id, key_file):
        self.id = calendar_id
        self.url = f"https://www.googleapis.com/calendar/v3/calendars/{quote(calendar_id, safe='')}/events"
        try:
            credentials = Credentials.from_service_account_file(
                key_file, scopes=["https://www.googleapis.com/auth/calendar.events"]
            )
        except (OSError, ValueError, GoogleAuthError):
            raise CalendarError("Impossible de lire la clé JSON du compte de service Google.") from None
        self.session = AuthorizedSession(credentials, refresh_timeout=20)

    def request(self, method, event_id="", *, params=None, body=None, etag=None):
        url = f"{self.url}/{quote(event_id, safe='')}" if event_id else self.url
        headers = {"If-Match": etag} if etag else None
        try:
            response = self.session.request(
                method, url, params=params, json=body, headers=headers,
                timeout=(10, 25), allow_redirects=False,
            )
        except (RequestException, GoogleAuthError):
            raise CalendarError("Connexion ou authentification Google Calendar impossible.") from None
        if not response.ok or response.is_redirect:
            raise CalendarError(f"Google Calendar {method} a répondu HTTP {response.status_code}.", response.status_code)
        if response.status_code == 204:
            return None
        try:
            return response.json()
        except ValueError:
            raise CalendarError("Réponse Google Calendar illisible.") from None

    def managed_events(self, account):
        params = {"privateExtendedProperty": f"{SOURCE}={account}", "maxResults": 2500, "showDeleted": "false"}
        existing = {}
        while True:
            page = self.request("GET", params=params)
            if not isinstance(page, dict):
                raise CalendarError("Liste d’événements Google Calendar illisible.")
            events = page.get("items", [])
            if not isinstance(events, list) or any(not isinstance(event, dict) for event in events):
                raise CalendarError("Liste d’événements Google Calendar illisible.")
            for event in events:
                tags = properties(event)
                source_id = tags.get(RESERVATION)
                if tags.get(SOURCE) != account or not source_id or event.get("status") == "cancelled":
                    continue
                if source_id in existing:
                    raise CalendarError("Deux événements Google portent le même identifiant MyGES.")
                existing[source_id] = event
            token = page.get("nextPageToken")
            if not token:
                return existing
            params["pageToken"] = token

    def patch_if_changed(self, event, fields):
        if not fields_changed(event, fields):
            return False
        self.request("PATCH", event["id"], body=fields, etag=event.get("etag"))
        return True

    def insert(self, account, lesson_id, fields, store):
        tags = {SOURCE: account, RESERVATION: lesson_id}
        # A previously deleted ID may still be reserved by Google. Keep the same
        # ID across retries, advancing only after a known deletion.
        for generation in range(100):
            # Hexadecimal characters are within Google's base32hex alphabet.
            event_id = hashlib.sha256(f"{account}:{lesson_id}:{generation}".encode()).hexdigest()
            if store.retired(self.id, event_id):
                continue
            body = {**fields, "id": event_id, "extendedProperties": {"private": tags}}
            try:
                self.request("POST", body=body)
                return "inserted"
            except CalendarError as error:
                if error.status != 409:
                    raise
            try:
                existing = self.request("GET", event_id)
            except CalendarError as error:
                if error.status != 410:
                    raise
            else:
                if existing.get("status") != "cancelled":
                    if any(properties(existing).get(key) != value for key, value in tags.items()):
                        raise CalendarError("L’identifiant Google est déjà utilisé par un autre événement.")
                    return "updated" if self.patch_if_changed(existing, fields) else "unchanged"
            store.retire(self.id, event_id)
        raise CalendarError("Aucun identifiant disponible pour un créneau MyGES.")

    def remove(self, event, store):
        store.retire(self.id, event["id"])
        try:
            self.request("DELETE", event["id"], etag=event.get("etag"))
        except CalendarError as error:
            if error.status not in (404, 410):
                raise


def reconcile(calendar, store, current, previous):
    existing = calendar.managed_events(current.account)
    counts = dict.fromkeys(("inserted", "updated", "unchanged", "removed"), 0)
    for lesson in current.lessons:
        fields = event_fields(lesson)
        event = existing.pop(lesson.id, None)
        if event is None:
            action = calendar.insert(current.account, lesson.id, fields, store)
        else:
            action = "updated" if calendar.patch_if_changed(event, fields) else "unchanged"
        counts[action] += 1

    # Delete only when both successful reads covered the old start time.
    if previous and previous.account == current.account:
        previous_ids = {lesson.id for lesson in previous.lessons}
        for source_id, event in existing.items():
            date = event_date(event, "start")
            if date and current.covers(date) and previous.covers(date) and source_id not in previous_ids:
                calendar.remove(event, store)
                counts["removed"] += 1
    return counts
