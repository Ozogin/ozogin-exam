from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, render_template, request, send_file

app = Flask(__name__)

API_KEY = os.getenv("API_KEY", "ozoginai-tucson")
DB_PATH = os.getenv("DB_PATH", "/tmp/exam.db")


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
    conn.commit()
    return conn


def check_api_key() -> bool:
    key = request.headers.get("X-API-Key", "")
    return key == API_KEY


@app.route("/")
def index():
    return render_template("index.html")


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
            return send_file(p)

    base = "avatar_ai" if kind == "ai" else "avatar_bogdan"
    for p in root.glob(f"{base}*"):
        if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
            return send_file(p)
    return "", 404


@app.route("/api/exams", methods=["POST"])
def api_create_exam():
    if not check_api_key():
        return jsonify({"error": "unauthorized"}), 401
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict) or "questions" not in payload:
        return jsonify({"error": "bad payload"}), 400
    exam_id = uuid.uuid4().hex[:8]
    conn = db()
    conn.execute(
        "INSERT INTO exams (id, data, created_at) VALUES (?, ?, ?)",
        (exam_id, json.dumps(payload, ensure_ascii=False), time.time()),
    )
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
    payload = request.get_json(silent=True) or {}
    score = int(payload.get("score", 0))
    total = int(payload.get("total", 0))
    conn = db()
    conn.execute(
        "INSERT INTO results (exam_id, score, total, created_at) VALUES (?, ?, ?, ?)",
        (exam_id, score, total, time.time()),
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
