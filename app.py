from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from flask import Flask, jsonify, redirect, render_template, request, send_file, session, url_for

app = Flask(__name__)

# ==== CONFIG ====
API_KEY = os.getenv("API_KEY", "ozoginai-tucson")
_DB_ENV = os.getenv("DB_PATH", "").strip()
if _DB_ENV:
    DB_PATH = _DB_ENV
else:
    _data_dir = Path("/data")
    try:
        _data_dir.mkdir(parents=True, exist_ok=True)
        DB_PATH = str(_data_dir / "exam.db") if os.access(_data_dir, os.W_OK) else "/tmp/exam.db"
    except Exception:
        DB_PATH = "/tmp/exam.db"

DISCORD_CLIENT_ID = os.getenv("DISCORD_CLIENT_ID", "").strip()
DISCORD_CLIENT_SECRET = os.getenv("DISCORD_CLIENT_SECRET", "").strip()
DISCORD_REDIRECT_URI = os.getenv("DISCORD_REDIRECT_URI", "").strip().rstrip("/")
GUILD_ID = os.getenv("GUILD_ID", "").strip()
OWNER_ID = os.getenv("OWNER_ID", "1111662423439593483").strip()
SECRET_KEY = os.getenv("SECRET_KEY", "change-me-please")
SESSION_DAYS = 30

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)

ROLE_LABELS = {
    "founder": "Основатель",
    "deputy": "Зам основателя",
    "admin": "Админ",
    "examiner": "Экзаменатор",
    "user": "Пользователь",
}
ROLE_RANK = {"founder": 5, "deputy": 4, "admin": 3, "examiner": 2, "user": 1}

app.config["SECRET_KEY"] = SECRET_KEY
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=SESSION_DAYS)
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SECURE"] = DISCORD_REDIRECT_URI.startswith("https://")


def db() -> sqlite3.Connection:
    try:
        Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE IF NOT EXISTS exams (
            id TEXT PRIMARY KEY,
            data TEXT NOT NULL,
            created_at REAL NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            exam_id TEXT NOT NULL,
            score INTEGER NOT NULL,
            total INTEGER NOT NULL,
            created_at REAL NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            discord_id TEXT PRIMARY KEY,
            username TEXT,
            global_name TEXT,
            avatar TEXT,
            site_role TEXT DEFAULT 'user',
            first_seen REAL,
            last_seen REAL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS user_roles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            discord_id TEXT NOT NULL,
            role_name TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS visits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            discord_id TEXT NOT NULL,
            day TEXT NOT NULL,
            UNIQUE(discord_id, day)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS blacklist (
            discord_id TEXT PRIMARY KEY,
            username TEXT,
            reason TEXT,
            added_by TEXT,
            added_at REAL
        )
    """)
    conn.commit()
    return conn


def check_api_key() -> bool:
    return request.headers.get("X-API-Key", "") == API_KEY


def resolve_redirect_uri() -> str:
    if DISCORD_REDIRECT_URI:
        return DISCORD_REDIRECT_URI
    return url_for("auth_callback", _external=True).rstrip("/")


# ==================== СТРАНИЦЫ ====================
@app.route("/health")
def health():
    return jsonify({"ok": True, "db": DB_PATH}), 200


@app.route("/")
def index():
    user = current_user()
    return render_template("index.html", user=user)


@app.route("/privacy")
def privacy_page():
    return render_template("privacy.html")


@app.route("/terms")
def terms_page():
    return render_template("terms.html")


@app.route("/avatar/<kind>")
def avatar(kind: str):
    root = Path(app.root_path)
    preferred = {
        "ai": ["avatar_ai.png", "avatar_ai.jpg", "avatar_ai.jpeg", "avatar_ai.webp"],
        "bogdan": ["avatar_bogdan.png", "avatar_bogdan.jpg", "avatar_bogdan.jpeg", "avatar_bogdan.webp"],
    }.get(kind, [])
    for name in preferred:
        p = root / name
        if p.exists():
            return send_file(p, mimetype=f"image/{p.suffix.lstrip('.').lower()}")
    base = "avatar_ai" if kind == "ai" else "avatar_bogdan"
    for p in root.glob(f"{base}*"):
        if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
            return send_file(p, mimetype=f"image/{p.suffix.lstrip('.').lower()}")
    return "", 404


# ==================== AUTH DISCORD ====================
def current_user() -> dict[str, Any] | None:
    uid = session.get("discord_id")
    if not uid:
        return None
    conn = db()
    row = conn.execute("SELECT * FROM users WHERE discord_id = ?", (uid,)).fetchone()
    if not row:
        conn.close()
        return None
    roles = [r["role_name"] for r in conn.execute("SELECT role_name FROM user_roles WHERE discord_id = ?", (uid,)).fetchall()]
    conn.close()
    site_role = row["site_role"]
    if str(row["discord_id"]) == OWNER_ID:
        site_role = "founder"
    return {
        "discord_id": row["discord_id"],
        "username": row["username"],
        "global_name": row["global_name"],
        "avatar": row["avatar"],
        "site_role": site_role,
        "site_role_label": ROLE_LABELS.get(site_role, "Пользователь"),
        "roles": roles,
        "first_seen": row["first_seen"],
        "last_seen": row["last_seen"],
        "can_manage_roles": site_role in ("founder", "deputy"),
        "can_manage_blacklist": site_role in ("founder", "deputy", "admin"),
        "is_founder": site_role == "founder",
    }


@app.route("/login")
def login():
    redirect_uri = resolve_redirect_uri()
    if not DISCORD_CLIENT_ID or not redirect_uri:
        return "OAuth2 не настроен (нет DISCORD_CLIENT_ID/REDIRECT_URI)", 500
    params = {
        "client_id": DISCORD_CLIENT_ID,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "identify guilds.members.read",
    }
    url = "https://discord.com/oauth2/authorize?" + urlencode(params)
    print(f"[OAUTH] /login -> authorize, redirect_uri={redirect_uri}", flush=True)
    return redirect(url)


@app.route("/auth/callback")
def auth_callback():
    code = request.args.get("code")
    if not code:
        return "Нет кода авторизации", 400
    if not DISCORD_CLIENT_ID or not DISCORD_CLIENT_SECRET:
        return "OAuth2 не настроен: нет DISCORD_CLIENT_ID/DISCORD_CLIENT_SECRET", 500

    redirect_uri = resolve_redirect_uri()
    print(f"[OAUTH] /auth/callback: client_id={DISCORD_CLIENT_ID}, redirect_uri={redirect_uri}", flush=True)

    import urllib.error
    import urllib.request

    data = urlencode({
        "client_id": DISCORD_CLIENT_ID,
        "client_secret": DISCORD_CLIENT_SECRET,
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
    }).encode()
    req = urllib.request.Request(
        "https://discord.com/api/oauth2/token",
        data=data,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "User-Agent": BROWSER_UA,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            token_data = json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="ignore")
        print(f"[OAUTH] token HTTPError {e.code}: {body}", flush=True)
        return f"Discord token error {e.code}: {body}", 500
    except Exception as e:
        print(f"[OAUTH] token error: {e}", flush=True)
        return f"Ошибка обмена токена: {e}", 500

    access_token = token_data.get("access_token")
    if not access_token:
        print(f"[OAUTH] no access_token: {token_data}", flush=True)
        return f"Не получен access_token: {token_data}", 500

    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json",
        "User-Agent": BROWSER_UA,
    }

    try:
        req = urllib.request.Request("https://discord.com/api/users/@me", headers=headers)
        with urllib.request.urlopen(req, timeout=15) as resp:
            me = json.loads(resp.read().decode())
    except Exception as e:
        return f"Ошибка получения профиля: {e}", 500

    discord_id = str(me.get("id"))
    username = me.get("username") or ""
    global_name = me.get("global_name") or ""
    avatar_hash = me.get("avatar")
    avatar_url = f"https://cdn.discordapp.com/avatars/{discord_id}/{avatar_hash}.png" if avatar_hash else None

    roles: list[str] = []
    if GUILD_ID:
        req = urllib.request.Request(f"https://discord.com/api/users/@me/guilds/{GUILD_ID}/member", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                member = json.loads(resp.read().decode())
                role_ids = member.get("roles", [])
                roles = [str(r) for r in role_ids]
        except Exception:
            roles = []

    conn = db()
    now = time.time()
    is_owner = (discord_id == OWNER_ID)
    default_role = "founder" if is_owner else "user"
    row = conn.execute("SELECT * FROM users WHERE discord_id = ?", (discord_id,)).fetchone()
    if row:
        conn.execute(
            "UPDATE users SET username=?, global_name=?, avatar=?, last_seen=?, site_role=CASE WHEN ? THEN 'founder' ELSE site_role END WHERE discord_id=?",
            (username, global_name, avatar_url, now, is_owner, discord_id),
        )
    else:
        conn.execute(
            "INSERT INTO users (discord_id, username, global_name, avatar, site_role, first_seen, last_seen) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (discord_id, username, global_name, avatar_url, default_role, now, now),
        )
    conn.execute("DELETE FROM user_roles WHERE discord_id = ?", (discord_id,))
    for r in roles:
        conn.execute("INSERT INTO user_roles (discord_id, role_name) VALUES (?, ?)", (discord_id, r))
    day = time.strftime("%Y-%m-%d")
    conn.execute("INSERT OR IGNORE INTO visits (discord_id, day) VALUES (?, ?)", (discord_id, day))
    conn.commit()
    conn.close()

    session.permanent = True
    session["discord_id"] = discord_id
    session.modified = True
    return redirect(url_for("index"))


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


@app.route("/profile")
def profile():
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    conn = db()
    days = conn.execute("SELECT COUNT(*) AS c FROM visits WHERE discord_id = ?", (user["discord_id"],)).fetchone()["c"]
    conn.close()
    user["days"] = days
    return render_template("profile.html", user=user)


@app.route("/users")
def users_page():
    user = current_user()
    if not user or user["site_role"] not in ("founder", "deputy", "admin", "examiner"):
        return "Доступ запрещён", 403
    conn = db()
    rows = conn.execute("""
        SELECT u.discord_id, u.username, u.global_name, u.avatar, u.site_role, u.first_seen, u.last_seen,
               (SELECT COUNT(*) FROM visits v WHERE v.discord_id = u.discord_id) AS days
        FROM users u ORDER BY u.last_seen DESC LIMIT 200
    """).fetchall()
    conn.close()
    return render_template("users.html", users=rows, user=user, labels=ROLE_LABELS)


@app.route("/admin/roles", methods=["GET", "POST"])
def admin_roles():
    user = current_user()
    if not user or not user["can_manage_roles"]:
        return "Доступ запрещён", 403
    conn = db()
    if request.method == "POST":
        target = request.form.get("discord_id", "").strip()
        role = request.form.get("role", "user")
        row = conn.execute("SELECT site_role FROM users WHERE discord_id = ?", (target,)).fetchone()
        if row and target != OWNER_ID and role in ("user", "examiner", "admin", "deputy"):
            my_rank = ROLE_RANK.get(user["site_role"], 0)
            # Менять можно только тех, кто ниже по рангу; зама назначает только основатель.
            if (
                ROLE_RANK.get(row["site_role"], 0) < my_rank
                and ROLE_RANK[role] <= my_rank
                and (role != "deputy" or user["is_founder"])
            ):
                conn.execute("UPDATE users SET site_role = ? WHERE discord_id = ?", (role, target))
                conn.commit()
        conn.close()
        return redirect(url_for("admin_roles"))
    rows = conn.execute("SELECT discord_id, username, global_name, avatar, site_role FROM users ORDER BY last_seen DESC LIMIT 300").fetchall()
    conn.close()
    return render_template(
        "admin_roles.html", users=rows, user=user, labels=ROLE_LABELS, ranks=ROLE_RANK, owner_id=OWNER_ID
    )


# ==================== API ДЛЯ БОТА ====================
@app.route("/api/site_role", methods=["POST"])
def api_site_role():
    if not check_api_key():
        return jsonify({"error": "unauthorized"}), 401
    payload = request.get_json(silent=True) or {}
    discord_id = str(payload.get("discord_id", ""))
    role = payload.get("role", "user")
    if not discord_id or role not in ROLE_LABELS:
        return jsonify({"error": "bad payload"}), 400
    if role == "founder" and discord_id != OWNER_ID:
        return jsonify({"error": "founder only for owner"}), 403
    conn = db()
    conn.execute("UPDATE users SET site_role = ? WHERE discord_id = ?", (role, discord_id))
    conn.commit()
    conn.close()
    return jsonify({"ok": True})


@app.route("/api/exams", methods=["POST"])
def api_create_exam():
    if not check_api_key():
        return jsonify({"error": "unauthorized"}), 401
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict) or "questions" not in payload:
        return jsonify({"error": "bad payload"}), 400
    exam_id = uuid.uuid4().hex[:8]
    conn = db()
    conn.execute("INSERT INTO exams (id, data, created_at) VALUES (?, ?, ?)", (exam_id, json.dumps(payload, ensure_ascii=False), time.time()))
    conn.commit()
    conn.close()
    return jsonify({"id": exam_id})


@app.route("/api/exams/<exam_id>")
def api_get_exam(exam_id: str):
    conn = db()
    row = conn.execute("SELECT data FROM exams WHERE id = ?", (exam_id,)).fetchone()
    conn.close()
    if not row:
        return jsonify({"error": "not found"}), 404
    return jsonify(json.loads(row["data"]))


@app.route("/api/exams/<exam_id>/result", methods=["POST"])
def api_save_result(exam_id: str):
    if not check_api_key():
        return jsonify({"error": "unauthorized"}), 401
    payload = request.get_json(silent=True) or {}
    conn = db()
    conn.execute(
        "INSERT INTO results (exam_id, score, total, created_at) VALUES (?, ?, ?, ?)",
        (exam_id, int(payload.get("score", 0)), int(payload.get("total", 0)), time.time()),
    )
    conn.commit()
    conn.close()
    return jsonify({"ok": True})


@app.route("/exam/<exam_id>")
def exam_page(exam_id: str):
    conn = db()
    row = conn.execute("SELECT data FROM exams WHERE id = ?", (exam_id,)).fetchone()
    conn.close()
    if not row:
        return render_template("error.html", message="Экзамен не найден или истёк."), 404
    data = json.loads(row["data"])
    return render_template("exam.html", exam_id=exam_id, data=data)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
