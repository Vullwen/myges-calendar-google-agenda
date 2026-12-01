# Agenda MyGES → Google Calendar

Synchronise ton emploi du temps MyGES avec un agenda Google dédié. Le projet fournit aussi une application web privée, installable sur iPhone et Android, pour consulter tes cours, salles et horaires.

La synchronisation tourne toutes les 15 minutes par défaut et couvre les 14 derniers jours et les 120 jours à venir, en heure de Paris. Les changements de salle ou d’horaire mettent à jour le même événement. Un cours supprimé disparaît de Google après deux relevés réussis qui couvrent sa date et où il est absent ou annulé.

## Démarrage avec Docker

Il faut Docker avec Compose v2, un compte MyGES et un domaine qui pointe vers ton serveur.

```sh
git clone https://github.com/Vullwen/myges-calendar-google-agenda.git
cd myges-calendar-google-agenda
install -m 600 .env.example .env
chmod 700 .
mkdir -p -m 755 secrets
docker run --rm python:3.13-slim python -c 'import secrets; print(secrets.token_urlsafe(32))'
```

Dans `.env`, renseigne `APP_DOMAIN`, `MYGES_USERNAME` et `MYGES_PASSWORD`. Colle le mot de passe généré dans `APP_PASSWORD` pour protéger l’accès web. Laisse `GOOGLE_CALENDAR_ID` vide pour commencer avec l’application seule.

```sh
docker compose build
docker compose run --rm --no-deps worker python -m agenda_myges probe
```

Démarre les services avec le proxy HTTPS adapté à ton serveur.

- **Caddy** si les ports 80 et 443 sont libres. Lance `docker compose --profile caddy up -d` et ouvre `https://<ton-domaine>/`.
- **Traefik existant** si ton serveur possède déjà le réseau Docker `traefik`, le point d’entrée `websecure` et le résolveur TLS `myresolver`. Ajoute `COMPOSE_FILE=compose.yaml:compose.traefik.yaml` dans `.env`, lance `docker compose up -d web worker` et ouvre `https://<ton-domaine>/myges/`.

Connecte-toi avec `APP_PASSWORD`. Pour installer l’app, utilise **Partager → Sur l’écran d’accueil** dans Safari ou **Installer l’application** dans Chrome sur Android.

## Activer Google Calendar

1. Crée un agenda Google secondaire et relève son **ID de l’agenda** sous **Intégrer l’agenda**.
2. Dans Google Cloud, [active l’API Google Calendar](https://console.cloud.google.com/apis/library/calendar-json.googleapis.com). Crée un [compte de service](https://docs.cloud.google.com/iam/docs/service-accounts-create) et une [clé JSON](https://docs.cloud.google.com/iam/docs/keys-create-delete).
3. Partage l’agenda secondaire avec l’adresse `client_email` de la clé et accorde **Modifier les événements**. Place la clé dans `secrets/google-service-account.json`.
4. Renseigne `GOOGLE_CALENDAR_ID` dans `.env`, puis redémarre la synchronisation.

```sh
chmod 644 secrets/google-service-account.json
docker compose up -d --force-recreate worker
docker compose logs --tail 30 worker
```

Le worker lit la clé via un montage en lecture seule. Le répertoire du projet, protégé par `chmod 700 .`, limite l’accès à la clé sur le serveur. Les journaux indiquent séparément le nombre de cours récupérés et les changements envoyés à Google.

## Tests

```sh
python3.13 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests
```

Les tests utilisent des données fictives et tournent sans identifiants MyGES ou Google.
