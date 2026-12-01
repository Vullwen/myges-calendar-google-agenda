import re
import tempfile
import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from agenda_myges.google_calendar import Calendar, CalendarError, RESERVATION, reconcile
from agenda_myges.myges import Lesson, MygesError, read_lessons
from agenda_myges.storage import Snapshot, Store
from agenda_myges.web import create_app

LESSON = Lesson(
    "42", "Architecture logicielle", "2026-12-01T09:00:00+01:00", "2026-12-01T11:00:00+01:00",
    "A203", "Campus", "Mme Exemple", "", "",
)
SNAPSHOT = Snapshot(
    "test-account", "2026-12-01T08:30:00+01:00",
    "2026-11-28T00:00:00+01:00", "2026-12-04T00:00:00+01:00", [LESSON],
)


class FakeCalendar(Calendar):
    def __init__(self):
        self.id = "test-calendar"
        self.events = {"personal": {"id": "personal", "summary": "Personnel", "start": {"dateTime": LESSON.start}}}
        self.writes = []
        self.hide_managed_list_once = False

    def request(self, method, event_id="", *, params=None, body=None, etag=None):
        if method == "GET" and not event_id:
            if self.hide_managed_list_once:
                self.hide_managed_list_once = False
                return {"items": []}
            return {"items": deepcopy(list(self.events.values()))}
        if method == "GET":
            return deepcopy(self.events[event_id])
        self.writes.append(method)
        if method == "POST":
            if body["id"] in self.events:
                raise CalendarError("Exists", 409)
            self.events[body["id"]] = deepcopy(body)
        if method == "PATCH":
            self.events[event_id].update(body)
        if method == "DELETE":
            self.events[event_id] = {"id": event_id, "status": "cancelled"}


class MygesTests(unittest.TestCase):
    def test_winter_and_summer_offsets_and_explicit_cancellation(self):
        rows = [
            {"reservation_id": 1, "state": "PUBLISHED", "name": "Hiver", "start_date": 1796112000000,
             "end_date": 1796115600000, "rooms": [{"name": "B12", "campus": "Paris"}]},
            {"reservation_id": 2, "name": "Été", "start_date": 1785571200000, "end_date": 1785574800000,
             "discipline": {"teacher": "Mme Exemple"}, "rooms": None},
            {"reservation_id": 3, "state": "CANCELLED"},
        ]
        summer, winter = read_lessons({"response_code": 0, "result": rows})
        self.assertTrue(summer.start.endswith("+02:00"))
        self.assertEqual(summer.teacher, "Mme Exemple")
        self.assertTrue(winter.start.endswith("+01:00"))
        self.assertEqual(winter.room, "B12")

    def test_invalid_result_is_not_treated_as_an_empty_agenda(self):
        for result in (None, {}, [{"name": "Incomplet"}]):
            with self.subTest(result=result), self.assertRaises(MygesError):
                read_lessons({"response_code": 0, "result": result})


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "agenda.sqlite3")
        self.store.init()

    def test_worker_lock_is_exclusive_and_can_be_reacquired(self):
        with self.store.worker_lock() as locked:
            self.assertTrue(locked)
            with self.store.worker_lock() as also_locked:
                self.assertFalse(also_locked)
        with self.store.worker_lock() as locked:
            self.assertTrue(locked)

    def test_move_updates_same_event_and_replay_writes_nothing(self):
        calendar = FakeCalendar()
        initial = reconcile(calendar, self.store, SNAPSHOT, None)
        event_id = next(key for key in calendar.events if key != "personal")
        self.assertRegex(event_id, r"^[0-9a-v]{5,1024}\Z")
        moved = replace(
            SNAPSHOT, lessons=[replace(LESSON, room="B97", start="2026-12-02T09:00:00+01:00",
                                     end="2026-12-02T11:00:00+01:00")],
        )
        self.assertEqual(initial["inserted"], 1)
        self.assertEqual(reconcile(calendar, self.store, moved, SNAPSHOT)["updated"], 1)
        self.assertEqual(reconcile(calendar, self.store, moved, moved)["unchanged"], 1)
        self.assertEqual(calendar.writes, ["POST", "PATCH"])
        self.assertEqual(calendar.events[event_id]["start"]["dateTime"], moved.lessons[0].start)
        self.assertIn("B97", calendar.events[event_id]["location"])

    def test_missing_lesson_needs_two_covered_reads_and_can_be_restored(self):
        calendar = FakeCalendar()
        reconcile(calendar, self.store, SNAPSHOT, None)
        empty = replace(SNAPSHOT, lessons=[])
        out_of_range = replace(empty, start="2026-12-02T00:00:00+01:00")
        self.assertEqual(reconcile(calendar, self.store, out_of_range, empty)["removed"], 0)
        self.assertEqual(reconcile(calendar, self.store, empty, SNAPSHOT)["removed"], 0)
        self.assertEqual(reconcile(calendar, self.store, empty, empty)["removed"], 1)
        self.assertEqual(reconcile(calendar, self.store, SNAPSHOT, empty)["inserted"], 1)
        managed = calendar.managed_events(SNAPSHOT.account)
        self.assertEqual(len(managed), 1)
        self.assertEqual(managed["42"]["extendedProperties"]["private"][RESERVATION], "42")
        self.assertEqual(calendar.events["personal"]["summary"], "Personnel")

    def test_insert_conflict_reuses_an_owned_event(self):
        calendar = FakeCalendar()
        reconcile(calendar, self.store, SNAPSHOT, None)
        calendar.hide_managed_list_once = True
        self.assertEqual(reconcile(calendar, self.store, SNAPSHOT, None)["unchanged"], 1)
        self.assertEqual(len(calendar.managed_events(SNAPSHOT.account)), 1)

    def test_planning_is_private_and_logout_revokes_current_session(self):
        self.store.save(SNAPSHOT)
        app = create_app(db_path=self.store.path, password="mot-de-passe-de-test")
        client = app.test_client()
        self.assertEqual(client.get("/api/planning").status_code, 401)
        self.assertEqual(client.post("/connexion", data={"password": "mot-de-passe-de-test"}).status_code, 400)
        token = re.search(rb'name="csrf" value="([^"]+)"', client.get("/").data)[1].decode()
        logged_in = client.post("/connexion", data={"csrf": token, "password": "mot-de-passe-de-test"})
        self.assertEqual(logged_in.status_code, 303)
        self.assertIn("Secure", logged_in.headers["Set-Cookie"])
        response = client.get("/api/planning")
        self.assertEqual(response.json["lessons"][0]["id"], LESSON.id)
        self.assertNotIn("account", response.json)
        self.assertEqual(response.headers["Cache-Control"], "private, no-store")
        logout_token = re.search(rb'name="csrf" value="([^"]+)"', client.get("/").data)[1].decode()
        self.assertEqual(client.post("/deconnexion", data={"csrf": logout_token}).status_code, 303)
        self.assertEqual(client.get("/api/planning").status_code, 401)

    def test_consulting_the_agenda_renews_the_session_for_thirty_days(self):
        app = create_app(db_path=self.store.path, password="mot-de-passe-de-test")
        client = app.test_client()
        login_time = datetime(2026, 12, 1, tzinfo=timezone.utc)
        expiry = timedelta(days=30)
        with (
            patch("flask.sessions.datetime", wraps=datetime) as clock,
            patch("itsdangerous.timed.TimestampSigner.get_timestamp") as timestamp,
        ):
            clock.now.return_value = login_time
            timestamp.return_value = int(login_time.timestamp())
            token = re.search(rb'name="csrf" value="([^"]+)"', client.get("/").data)[1].decode()
            client.post("/connexion", data={"csrf": token, "password": "mot-de-passe-de-test"})
            self.assertEqual(client.get_cookie("agenda_session").expires, login_time + expiry)
            client.get("/")

            for days, route in ((10, "/"), (35, "/api/planning")):
                consultation = login_time + timedelta(days=days)
                clock.now.return_value = consultation
                timestamp.return_value = int(consultation.timestamp())
                self.assertEqual(client.get(route).status_code, 200)
                self.assertEqual(client.get_cookie("agenda_session").expires, consultation + expiry)

            after_expiry = login_time + timedelta(days=66)
            clock.now.return_value = after_expiry
            timestamp.return_value = int(after_expiry.timestamp())
            self.assertEqual(client.get("/api/planning").status_code, 401)

    def test_mobile_app_works_under_a_reverse_proxy_path(self):
        app = create_app(db_path=self.store.path, password="mot-de-passe-de-test", prefix="/myges")
        client = app.test_client()
        self.assertEqual(client.get("/").status_code, 404)
        response = client.get("/myges", headers={"X-Forwarded-Proto": "https"})
        self.assertEqual(response.headers["Location"], "https://localhost/myges/")
        response = client.get("/myges/")
        self.assertIn(b'action="/myges/connexion"', response.data)
        self.assertIn("Path=/myges", response.headers["Set-Cookie"])
        token = re.search(rb'name="csrf" value="([^"]+)"', response.data)[1].decode()
        response = client.post("/myges/connexion", data={"csrf": token, "password": "mot-de-passe-de-test"})
        self.assertEqual(response.headers["Location"], "/myges/")
        self.assertIn(b'data-planning-url="/myges/api/planning"', client.get("/myges/").data)
        self.assertEqual(client.get("/myges/api/planning").status_code, 200)
        manifest = client.get("/myges/manifest.webmanifest")
        self.assertEqual(manifest.json["scope"], "/myges/")
        self.assertEqual(manifest.json["start_url"], "/myges/")
        for icon in manifest.json["icons"]:
            self.assertTrue(icon["src"].startswith("/myges/static/"))
            response = client.get(icon["src"])
            self.assertEqual(response.status_code, 200)
            response.close()


if __name__ == "__main__":
    unittest.main()
