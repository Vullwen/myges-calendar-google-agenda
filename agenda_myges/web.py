import hashlib
import hmac
import os
import secrets
from dataclasses import asdict
from datetime import timedelta

from flask import Flask, abort, jsonify, redirect, render_template, request, session, url_for
from werkzeug.exceptions import NotFound
from werkzeug.middleware.dispatcher import DispatcherMiddleware
from werkzeug.middleware.proxy_fix import ProxyFix

from .storage import Store


def create_app(*, db_path=None, password=None, secure_cookie=True, prefix=None):
    password = password if password is not None else os.getenv("APP_PASSWORD", "")
    if not password:
        raise RuntimeError("Définis APP_PASSWORD avant de démarrer l’app.")
    prefix = (prefix if prefix is not None else os.getenv("APP_PREFIX", "")).strip("/")
    prefix = f"/{prefix}" if prefix else ""
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=hashlib.sha256(b"agenda-myges/session/" + password.encode()).digest(),
        SESSION_COOKIE_NAME="agenda_session",
        SESSION_COOKIE_PATH=prefix or "/",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SECURE=secure_cookie,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
        SESSION_REFRESH_EACH_REQUEST=False,
        MAX_CONTENT_LENGTH=4096,
    )
    if prefix:
        mounted = DispatcherMiddleware(NotFound(), {prefix: app.wsgi_app})
        app.wsgi_app = ProxyFix(mounted, x_proto=1)
    store = Store(db_path or os.getenv("AGENDA_DB", "data/agenda.sqlite3"))
    store.init()

    @app.after_request
    def protect(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; base-uri 'none'; "
            "frame-ancestors 'none'; form-action 'self'"
        )
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "private, no-store"
        return response

    def csrf_token():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(24)
        return session["csrf"]

    def check_csrf():
        supplied = request.form.get("csrf", "").encode()
        expected = session.get("csrf", "").encode()
        if not expected or not hmac.compare_digest(supplied, expected):
            abort(400)

    @app.get("/")
    def index():
        if not session.get("authenticated"):
            return render_template("login.html", error="", csrf=csrf_token())
        session.modified = True
        return render_template("agenda.html", csrf=csrf_token())

    @app.post("/connexion")
    def login():
        check_csrf()
        if not hmac.compare_digest(request.form.get("password", "").encode(), password.encode()):
            return render_template("login.html", error="Mot de passe incorrect.", csrf=csrf_token()), 401
        session.clear()
        session["authenticated"] = True
        session.permanent = True
        return redirect(url_for("index"), code=303)

    @app.post("/deconnexion")
    def logout():
        check_csrf()
        session.clear()
        return redirect(url_for("index"), code=303)

    @app.get("/api/planning")
    def planning():
        if not session.get("authenticated"):
            return jsonify(error="Connexion requise"), 401
        session.modified = True
        snapshot = store.latest()
        if snapshot is None:
            return jsonify(fetched_at=None, start=None, end=None, lessons=[])
        data = asdict(snapshot)
        del data["account"]
        return jsonify(data)

    @app.get("/manifest.webmanifest")
    def manifest():
        root = url_for("index")
        response = jsonify({
            "id": root,
            "name": "Agenda MyGES",
            "short_name": "Agenda",
            "description": "L’emploi du temps MyGES sur ton téléphone.",
            "lang": "fr",
            "start_url": root,
            "scope": root,
            "display": "standalone",
            "background_color": "#f5f4ee",
            "theme_color": "#f5f4ee",
            "icons": [
                {"src": url_for("static", filename="icon-192.png"), "sizes": "192x192",
                 "type": "image/png", "purpose": "any"},
                {"src": url_for("static", filename="icon-512.png"), "sizes": "512x512",
                 "type": "image/png", "purpose": "any maskable"},
            ],
        })
        response.mimetype = "application/manifest+json"
        return response

    return app
