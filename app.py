from __future__ import annotations

import base64
import json
import os
from typing import Any

from flask import Flask, jsonify, render_template, request

app = Flask(__name__)


def decode_exam(token: str) -> dict[str, Any] | None:
    try:
        padded = token + "=" * (-len(token) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("utf-8"))
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict) or "questions" not in data:
            return None
        return data
    except Exception:
        return None


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/exam/<token>")
def exam(token: str):
    data = decode_exam(token)
    if not data:
        return render_template("error.html", message="Неверный или устаревший токен экзамена."), 400
    return render_template("exam.html", token=token, data=data)


@app.route("/api/exam/<token>")
def api_exam(token: str):
    data = decode_exam(token)
    if not data:
        return jsonify({"error": "invalid token"}), 400
    return jsonify(data)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
