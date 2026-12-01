import base64
import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")
AUTH_URL = "https://authentication.kordis.fr/oauth/authorize"
AGENDA_URL = "https://api.kordis.fr/me/agenda"
CANCELLED = {"CANCELLED", "CANCELED", "DELETED", "UNPUBLISHED"}


class MygesError(RuntimeError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass(frozen=True)
class Lesson:
    id: str
    title: str
    start: str
    end: str
    room: str
    campus: str
    teacher: str
    modality: str
    comment: str


def text(value):
    return value.strip() if isinstance(value, str) else ""


def paris_timestamp(milliseconds):
    if isinstance(milliseconds, bool) or not isinstance(milliseconds, (int, float)):
        raise ValueError
    return datetime.fromtimestamp(milliseconds / 1000, tz=timezone.utc).astimezone(PARIS)


def read_lessons(payload):
    if not isinstance(payload, dict) or payload.get("response_code") != 0:
        raise MygesError("Réponse agenda MyGES invalide.")
    rows = payload.get("result")
    if not isinstance(rows, list):
        raise MygesError("La liste des créneaux MyGES est absente.")

    active = {}
    cancelled = set()
    for row in rows:
        if not isinstance(row, dict):
            raise MygesError("Créneau MyGES invalide.")
        raw_id = row.get("reservation_id")
        if isinstance(raw_id, bool) or not isinstance(raw_id, (int, str)) or not str(raw_id).strip():
            raise MygesError("Identifiant de réservation MyGES manquant.")
        source_id = str(raw_id).strip()
        if text(row.get("state")).upper() in CANCELLED:
            cancelled.add(source_id)
            continue
        try:
            start = paris_timestamp(row["start_date"])
            end = paris_timestamp(row["end_date"])
            if end.timestamp() <= start.timestamp():
                raise ValueError
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            raise MygesError("Horaires d’un créneau MyGES invalides.") from None

        rooms = row.get("rooms")
        if rooms is None:
            rooms = []
        if not isinstance(rooms, list) or any(not isinstance(room, dict) for room in rooms):
            raise MygesError("Salles d’un créneau MyGES invalides.")
        names = dict.fromkeys(name for room in rooms if (name := text(room.get("name"))))
        campuses = dict.fromkeys(campus for room in rooms if (campus := text(room.get("campus"))))
        discipline = row.get("discipline")
        discipline = discipline if isinstance(discipline, dict) else {}
        kind = text(row.get("type"))
        lesson = Lesson(
            id=source_id,
            title=text(row.get("name")) or text(discipline.get("name")) or kind or "Cours",
            start=start.isoformat(),
            end=end.isoformat(),
            room=" · ".join(names),
            campus=" · ".join(campuses),
            teacher=text(row.get("teacher")) or text(discipline.get("teacher")),
            modality=text(row.get("modality")),
            comment=text(row.get("comment")),
        )
        if source_id in active and active[source_id] != lesson:
            raise MygesError("Deux créneaux MyGES différents ont le même identifiant.")
        active[source_id] = lesson
    if cancelled.intersection(active):
        raise MygesError("Un créneau MyGES est à la fois publié et annulé.")
    return sorted(active.values(), key=lambda lesson: datetime.fromisoformat(lesson.start))


class Myges:
    def __init__(self, username, password):
        self.credentials = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
        self.opener = build_opener(NoRedirect())
        self.token = None
        self.expires = 0

    def _get(self, url, authorization):
        request = Request(url, headers={
            "Authorization": authorization,
            "User-Agent": "agenda-myges/1.0",
            "Accept": "application/json",
        })
        try:
            return self.opener.open(request, timeout=20)
        except HTTPError as error:
            return error
        except (URLError, OSError, HTTPException):
            raise MygesError("Connexion à MyGES impossible.") from None

    def _authenticate(self):
        query = urlencode({"response_type": "token", "client_id": "skolae-app"})
        with self._get(f"{AUTH_URL}?{query}", f"Basic {self.credentials}") as response:
            if response.code in (401, 403):
                raise MygesError(f"Authentification MyGES refusée (HTTP {response.code}).")
            redirected = urlsplit(response.headers.get("Location", ""))
            if response.code != 302 or redirected.scheme != "comreseaugesskolae":
                raise MygesError(f"Réponse d’authentification MyGES inattendue (HTTP {response.code}).")
            params = parse_qs(redirected.fragment)
            self.token = params.get("access_token", [None])[0]
            if not self.token:
                raise MygesError("Jeton absent de la réponse MyGES.")
            expires_in = params.get("expires_in", [""])[0]
            self.expires = time.monotonic() + (int(expires_in) if expires_in.isdecimal() else 3600)

    def agenda(self, start, end):
        query = urlencode({"start": int(start.timestamp() * 1000), "end": int(end.timestamp() * 1000) - 1})
        for attempt in range(2):
            if not self.token or time.monotonic() >= self.expires:
                self._authenticate()
            with self._get(f"{AGENDA_URL}?{query}", f"Bearer {self.token}") as response:
                if response.code == 401 and attempt == 0:
                    self.token = None
                    continue
                if response.code == 204:
                    return []
                if response.code != 200:
                    raise MygesError(f"Lecture du planning MyGES impossible (HTTP {response.code}).")
                try:
                    payload = json.load(response)
                except (ValueError, OSError, HTTPException):
                    raise MygesError("Le planning MyGES ne contient pas de JSON lisible.") from None
                return read_lessons(payload)
