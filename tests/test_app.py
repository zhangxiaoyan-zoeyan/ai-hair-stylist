from __future__ import annotations

import io

from fastapi.testclient import TestClient
from PIL import Image

from main import create_app


def make_png_bytes() -> bytes:
    im = Image.new("RGB", (512, 512), (30, 41, 59))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def test_index_ok() -> None:
    app = create_app()
    client = TestClient(app)
    res = client.get("/")
    assert res.status_code == 200
    assert "AI发型师" in res.text


def test_full_flow_smoke() -> None:
    app = create_app()
    client = TestClient(app)

    upload = make_png_bytes()
    res = client.post(
        "/photos",
        data={"consent": "yes"},
        files={"photo": ("test.png", upload, "image/png")},
        follow_redirects=False,
    )
    assert res.status_code == 303
    location = res.headers["location"]
    assert location.startswith("/preferences/")
    photo_id = location.split("/")[-1]

    res = client.get(f"/preferences/{photo_id}")
    assert res.status_code == 200

    res = client.post(
        f"/generate/{photo_id}",
        data={"style": "韩系层次", "length_pref": "中", "effort": "低"},
        follow_redirects=False,
    )
    assert res.status_code == 303
    assert res.headers["location"].startswith("/jobs/")
    job_id = res.headers["location"].split("/")[-1]

    res = client.get(f"/jobs/{job_id}", follow_redirects=True)
    assert res.status_code == 200
    assert "试戴结果" in res.text
