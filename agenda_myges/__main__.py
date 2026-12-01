import argparse
import hashlib
import logging
import os
import time
from datetime import datetime, timedelta
from datetime import time as clock_time
from getpass import getpass

from .myges import PARIS, Myges, MygesError
from .storage import Snapshot, Store

LOG = logging.getLogger("agenda-myges")


def window():
    today = datetime.now(PARIS).date()
    past = int(os.getenv("MYGES_PAST_DAYS", "14"))
    future = int(os.getenv("MYGES_FUTURE_DAYS", "120"))
    if past < 0 or future < 1:
        raise ValueError("La période MyGES doit inclure au moins la journée en cours.")
    return (
        datetime.combine(today - timedelta(days=past), clock_time.min, tzinfo=PARIS),
        datetime.combine(today + timedelta(days=future), clock_time.min, tzinfo=PARIS),
    )


def cycle(client, store, account, calendar_config):
    from .google_calendar import Calendar, reconcile

    with store.worker_lock() as locked:
        if not locked:
            LOG.info("Une synchronisation est déjà en cours.")
            return
        start, end = window()
        lessons = client.agenda(start, end)
        current = Snapshot(account, datetime.now(PARIS).isoformat(), start.isoformat(), end.isoformat(), lessons)
        previous = store.latest()
        store.save(current)
        LOG.info("MyGES : %s créneau(x) chargé(s).", len(lessons))
        if calendar_config:
            calendar = Calendar(*calendar_config)
            with calendar.session:
                counts = reconcile(calendar, store, current, previous)
            LOG.info(
                "Google Calendar : %s ajouté(s), %s modifié(s), %s inchangé(s), %s supprimé(s).",
                counts["inserted"], counts["updated"], counts["unchanged"], counts["removed"],
            )


def main():
    parser = argparse.ArgumentParser(description="Agenda MyGES")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("probe", help="Vérifier l’accès MyGES sans enregistrer le planning")
    sync = commands.add_parser("sync", help="Récupérer le planning et synchroniser Google Calendar")
    sync.add_argument("--once", action="store_true", help="Effectuer un seul passage")
    sync.add_argument("--myges-only", action="store_true", help="Mettre à jour uniquement l’app mobile")
    web = commands.add_parser("web", help="Démarrer le serveur de développement local")
    web.add_argument("--port", type=int, default=8787)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    if args.command == "web":
        from .web import create_app

        create_app(secure_cookie=False).run(host="127.0.0.1", port=args.port)
        return 0

    from .google_calendar import CalendarError

    username = os.getenv("MYGES_USERNAME", "").strip()
    password = os.getenv("MYGES_PASSWORD", "")
    if args.command == "probe":
        username = username or input("Identifiant MyGES : ").strip()
        password = password or getpass("Mot de passe MyGES : ")
    if not username or not password:
        LOG.error("Renseigne MYGES_USERNAME et MYGES_PASSWORD.")
        return 2
    client = Myges(username, password)
    try:
        if args.command == "probe":
            start, end = window()
            lessons = client.agenda(start, end)
            LOG.info("Accès MyGES confirmé : %s créneau(x) entre le %s et le %s.", len(lessons), start.date(), end.date())
            return 0

        calendar_config = None
        calendar_id = os.getenv("GOOGLE_CALENDAR_ID", "").strip()
        if not args.myges_only and calendar_id:
            key_file = os.getenv("GOOGLE_KEY_FILE", "").strip()
            if not key_file:
                raise ValueError("Renseigne GOOGLE_KEY_FILE ou utilise --myges-only.")
            if calendar_id.lower() == "primary":
                raise ValueError("Renseigne l’identifiant du calendrier dédié, visible dans Google Calendar.")
            calendar_config = (calendar_id, key_file)
        else:
            LOG.info("Synchronisation MyGES seule. Google Calendar est désactivé.")
        interval = int(os.getenv("SYNC_INTERVAL_MINUTES", "15"))
        if interval < 1:
            raise ValueError("SYNC_INTERVAL_MINUTES doit être au moins égal à 1.")
        window()
        store = Store(os.getenv("AGENDA_DB", "data/agenda.sqlite3"))
        store.init()
        account = hashlib.sha256(username.casefold().encode()).hexdigest()
        while True:
            try:
                cycle(client, store, account, calendar_config)
            except (MygesError, CalendarError) as error:
                LOG.error("%s", error)
                if args.once:
                    return 1
            if args.once:
                return 0
            time.sleep(interval * 60)
    except (ValueError, MygesError) as error:
        LOG.error("%s", error)
        return 2
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
