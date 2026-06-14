from pathlib import Path

from fastapi.testclient import TestClient

import api_server


def test_preview_reports_disallowed_path(monkeypatch, tmp_path):
    monkeypatch.setattr(api_server, "load_policy", lambda: {"allowed_roots": [str(tmp_path)]})
    client = TestClient(api_server.create_app(str(tmp_path / "docs.db")))

    response = client.get("/api/preview", params={"path": str(tmp_path.parent / "secret.txt")})

    assert response.status_code == 403
    assert "allowed_roots" in response.json()["hint"]


def test_preview_text_file(monkeypatch, tmp_path):
    sample = tmp_path / "sample.txt"
    sample.write_text("hello preview", encoding="utf-8")
    monkeypatch.setattr(api_server, "load_policy", lambda: {"allowed_roots": [str(tmp_path)]})
    client = TestClient(api_server.create_app(str(tmp_path / "docs.db")))

    response = client.get("/api/preview", params={"path": str(sample)})

    assert response.status_code == 200
    data = response.json()
    assert data["preview_type"] == "text"
    assert "hello preview" in data["content"]
