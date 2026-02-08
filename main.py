from __future__ import annotations

import io
import json
import os
import sqlite3
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast
from urllib.parse import quote

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageDraw
from starlette.responses import Response

Style = Literal[
    "韩系层次",
    "法式慵懒",
    "港风短发",
    "清爽寸头",
    "轻熟中长卷",
    "日系空气刘海",
    "复古油头",
    "甜酷短发",
    "通勤锁骨发",
    "慵懒微卷",
    "高级感大波浪",
    "自然黑长直",
]
LengthPref = Literal["短", "中", "长"]
Effort = Literal["低", "中", "高"]
JobStatus = Literal["queued", "processing", "succeeded", "failed", "timed_out", "canceled"]
Verdict = Literal["like", "dislike"]


@dataclass(frozen=True)
class Settings:
    base_dir: Path
    data_dir: Path
    upload_dir: Path
    result_dir: Path
    db_path: Path
    max_upload_bytes: int


def build_settings() -> Settings:
    base_dir = Path(__file__).resolve().parent
    data_dir = Path(os.environ.get("AI_HAIRSTYLIST_DATA_DIR", str(base_dir / "data")))
    upload_dir = data_dir / "uploads"
    result_dir = data_dir / "results"
    db_path = data_dir / "app.db"
    return Settings(
        base_dir=base_dir,
        data_dir=data_dir,
        upload_dir=upload_dir,
        result_dir=result_dir,
        db_path=db_path,
        max_upload_bytes=10 * 1024 * 1024,
    )


def utc_ts() -> int:
    return int(time.time())


def db_connect(settings: Settings) -> sqlite3.Connection:
    conn = sqlite3.connect(settings.db_path)
    conn.row_factory = sqlite3.Row
    return conn


def init_storage(settings: Settings) -> None:
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    settings.result_dir.mkdir(parents=True, exist_ok=True)

    with db_connect(settings) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS photos (
              id TEXT PRIMARY KEY,
              file_path TEXT NOT NULL,
              created_at INTEGER NOT NULL
            )
            """.strip()
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS jobs (
              id TEXT PRIMARY KEY,
              photo_id TEXT NOT NULL,
              style TEXT NOT NULL,
              length_pref TEXT NOT NULL,
              effort TEXT NOT NULL,
              status TEXT NOT NULL,
              error TEXT,
              created_at INTEGER NOT NULL,
              updated_at INTEGER NOT NULL
            )
            """.strip()
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS results (
              id TEXT PRIMARY KEY,
              job_id TEXT NOT NULL,
              idx INTEGER NOT NULL,
              file_path TEXT NOT NULL,
              title TEXT NOT NULL,
              advice_json TEXT NOT NULL,
              created_at INTEGER NOT NULL
            )
            """.strip()
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS feedback (
              id TEXT PRIMARY KEY,
              job_id TEXT NOT NULL,
              result_id TEXT NOT NULL,
              verdict TEXT NOT NULL,
              reasons_json TEXT NOT NULL,
              created_at INTEGER NOT NULL
            )
            """.strip()
        )


def html_page(title: str, body: str, head_extra: str = "") -> str:
    safe_title = title.replace("<", "&lt;").replace(">", "&gt;")
    return f"""<!doctype html>
<html lang="zh-CN">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>{safe_title}</title>
    {head_extra}
    <style>
      :root {{
        --bg: #0b0f17;
        --card: rgba(255,255,255,0.06);
        --text: rgba(255,255,255,0.92);
        --muted: rgba(255,255,255,0.70);
        --line: rgba(255,255,255,0.14);
        --accent: #7dd3fc;
        --danger: #fb7185;
      }}
      * {{ box-sizing: border-box; }}
      body {{
        margin: 0;
        font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, Helvetica, Arial, "Apple Color Emoji", "Segoe UI Emoji";
        color: var(--text);
        background: radial-gradient(1200px 600px at 20% 10%, rgba(125, 211, 252, 0.18), transparent 55%),
                    radial-gradient(1000px 600px at 80% 20%, rgba(251, 113, 133, 0.14), transparent 60%),
                    var(--bg);
      }}
      a {{ color: var(--accent); text-decoration: none; }}
      .container {{ max-width: 980px; margin: 0 auto; padding: 28px 18px 60px; }}
      .header {{ display: flex; align-items: baseline; justify-content: space-between; gap: 14px; }}
      .h1 {{ font-size: 22px; font-weight: 700; margin: 0; letter-spacing: 0.2px; }}
      .sub {{ margin: 8px 0 0; color: var(--muted); font-size: 14px; line-height: 1.6; }}
      .card {{
        margin-top: 18px;
        padding: 16px;
        background: var(--card);
        border: 1px solid var(--line);
        border-radius: 14px;
        backdrop-filter: blur(10px);
      }}
      .row {{ display: flex; gap: 16px; flex-wrap: wrap; }}
      .col {{ flex: 1 1 320px; }}
      .btn {{
        display: inline-flex;
        align-items: center;
        justify-content: center;
        gap: 8px;
        padding: 10px 14px;
        border-radius: 12px;
        border: 1px solid var(--line);
        background: rgba(255,255,255,0.08);
        color: var(--text);
        cursor: pointer;
        font-weight: 650;
      }}
      .btn.primary {{ border-color: rgba(125,211,252,0.35); background: rgba(125,211,252,0.16); }}
      .btn.danger {{ border-color: rgba(251,113,133,0.35); background: rgba(251,113,133,0.12); }}
      .btn:disabled {{ opacity: 0.55; cursor: not-allowed; }}
      input[type="file"], select {{
        width: 100%;
        padding: 10px 12px;
        border-radius: 12px;
        border: 1px solid var(--line);
        background: rgba(0,0,0,0.12);
        color: var(--text);
      }}
      label {{ display: block; font-weight: 650; margin: 12px 0 8px; color: var(--text); }}
      .hint {{ color: var(--muted); font-size: 13px; line-height: 1.6; }}
      .error {{
        margin-top: 12px;
        padding: 12px 12px;
        border-radius: 12px;
        border: 1px solid rgba(251,113,133,0.35);
        background: rgba(251,113,133,0.10);
        color: rgba(255,255,255,0.94);
      }}
      .ok {{
        margin-top: 12px;
        padding: 12px 12px;
        border-radius: 12px;
        border: 1px solid rgba(125,211,252,0.35);
        background: rgba(125,211,252,0.10);
        color: rgba(255,255,255,0.94);
      }}
      .img {{
        width: 100%;
        border-radius: 14px;
        border: 1px solid var(--line);
        background: rgba(0,0,0,0.18);
      }}
      .grid {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }}
      @media (max-width: 840px) {{ .grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }} }}
      @media (max-width: 520px) {{ .grid {{ grid-template-columns: 1fr; }} }}
      .pill {{
        display: inline-flex;
        padding: 6px 10px;
        border-radius: 999px;
        border: 1px solid var(--line);
        background: rgba(255,255,255,0.06);
        color: var(--muted);
        font-size: 12px;
      }}
      .kvs {{ display: grid; grid-template-columns: 120px 1fr; gap: 8px 12px; margin-top: 10px; }}
      .k {{ color: var(--muted); font-size: 13px; }}
      .v {{ color: var(--text); font-size: 13px; line-height: 1.6; }}
      .stack {{ display: flex; flex-direction: column; gap: 10px; }}
      .spacer {{ height: 10px; }}
    </style>
  </head>
  <body>
    <div class="container">
      {body}
    </div>
  </body>
</html>"""


def safe_text(s: str) -> str:
    return (
        s.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#39;")
    )


def url_quote(s: str) -> str:
    return quote(s, safe="")


def validate_upload(upload: UploadFile, settings: Settings, raw: bytes) -> None:
    if len(raw) == 0:
        raise HTTPException(status_code=400, detail="未收到图片文件")
    if len(raw) > settings.max_upload_bytes:
        raise HTTPException(status_code=400, detail="图片过大，请上传10MB以内的照片")

    content_type = upload.content_type or ""
    if content_type not in {"image/jpeg", "image/png"}:
        raise HTTPException(status_code=400, detail="仅支持 JPG/PNG 格式图片")

    try:
        with Image.open(io_bytes(raw)) as im:
            width, height = im.size
    except Exception as e:
        raise HTTPException(status_code=400, detail="图片无法解析，请更换照片") from e

    if width < 320 or height < 320:
        raise HTTPException(status_code=400, detail="图片分辨率过低，请上传更清晰的正脸照")


def io_bytes(raw: bytes) -> io.BytesIO:
    return io.BytesIO(raw)


def create_photo(settings: Settings, raw: bytes, content_type: str) -> tuple[str, str]:
    photo_id = uuid.uuid4().hex
    ext = ".jpg" if content_type == "image/jpeg" else ".png"
    filename = f"{photo_id}{ext}"
    dst = settings.upload_dir / filename
    dst.write_bytes(raw)
    with db_connect(settings) as conn:
        conn.execute(
            "INSERT INTO photos (id, file_path, created_at) VALUES (?, ?, ?)",
            (photo_id, str(dst), utc_ts()),
        )
    return photo_id, filename


def get_photo(settings: Settings, photo_id: str) -> sqlite3.Row:
    with db_connect(settings) as conn:
        row = conn.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="未找到该照片记录")
    return cast(sqlite3.Row, row)


def create_job(
    settings: Settings,
    photo_id: str,
    style: str,
    length_pref: str,
    effort: str,
) -> str:
    job_id = uuid.uuid4().hex
    now = utc_ts()
    with db_connect(settings) as conn:
        conn.execute(
            """
            INSERT INTO jobs (id, photo_id, style, length_pref, effort, status, error, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """.strip(),
            (job_id, photo_id, style, length_pref, effort, "queued", None, now, now),
        )
    return job_id


def get_job(settings: Settings, job_id: str) -> sqlite3.Row:
    with db_connect(settings) as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="未找到该生成任务")
    return cast(sqlite3.Row, row)


def update_job_status(settings: Settings, job_id: str, status: JobStatus, error: str | None) -> None:
    with db_connect(settings) as conn:
        conn.execute(
            "UPDATE jobs SET status = ?, error = ?, updated_at = ? WHERE id = ?",
            (status, error, utc_ts(), job_id),
        )


def list_results(settings: Settings, job_id: str) -> list[sqlite3.Row]:
    with db_connect(settings) as conn:
        rows = conn.execute(
            "SELECT * FROM results WHERE job_id = ? ORDER BY idx ASC",
            (job_id,),
        ).fetchall()
    return list(rows)


def build_advice(style: str, length_pref: str, effort: str, idx: int) -> dict[str, object]:
    fit_reasons = [
        "尽量保持发际线自然过渡，减少“假发感”",
        "侧边轮廓更干净，提升整体利落度",
        "通过层次/纹理制造纵向视觉，避免头顶扁塌",
    ]
    how_to_cut = [
        f"风格：{style}",
        f"长度倾向：{length_pref}",
        "顶部保留一定层次，侧边更贴合头型",
    ]
    styling = [
        f"打理投入：{effort}",
        "建议用吹风机先定型，再少量发蜡/发泥抓纹理",
    ]
    risk = "极短/强露额头的方案更挑脸型与发际线，建议先从可回退的长度开始"
    if idx % 3 == 1:
        fit_reasons[1] = "刘海与分缝更柔和，降低面部棱角存在感"
        risk = "刘海过厚会显闷，建议保留空气感与边缘碎发"
    elif idx % 3 == 2:
        fit_reasons[1] = "整体更轻盈，适合通勤且显精神"
        risk = "层次过多可能显毛躁，建议配合护发与顺发产品"
    return {"fit_reasons": fit_reasons, "how_to_cut": how_to_cut, "styling": styling, "risk": risk}


def render_result_image(
    photo_path: Path,
    out_path: Path,
    label: str,
    accent: tuple[int, int, int],
) -> None:
    with Image.open(photo_path) as im0:
        im = im0.convert("RGBA")
    w, h = im.size

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    band_h = max(80, h // 4)
    draw.rectangle([0, 0, w, band_h], fill=(accent[0], accent[1], accent[2], 125))
    draw.rectangle([0, band_h, w, band_h + 1], fill=(255, 255, 255, 120))
    draw.text((18, 18), label, fill=(255, 255, 255, 235))

    out = Image.alpha_composite(im, overlay).convert("RGB")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out.save(out_path, format="PNG", optimize=True)


def run_generation(settings: Settings, job_id: str) -> None:
    job = get_job(settings, job_id)
    update_job_status(settings, job_id, "processing", None)

    photo = get_photo(settings, str(job["photo_id"]))
    photo_path = Path(str(photo["file_path"]))
    if not photo_path.exists():
        update_job_status(settings, job_id, "failed", "原始照片文件不存在")
        return

    style = str(job["style"])
    length_pref = str(job["length_pref"])
    effort = str(job["effort"])

    palette = [(125, 211, 252), (251, 113, 133), (167, 139, 250), (34, 211, 238)]
    now = utc_ts()

    try:
        with db_connect(settings) as conn:
            for idx in range(1, 4):
                result_id = uuid.uuid4().hex
                out_name = f"{job_id}-{idx}.png"
                out_path = settings.result_dir / out_name
                title = f"方案{idx}：{style}"
                label = f"{title} · 长度{length_pref} · 打理{effort}"
                render_result_image(photo_path, out_path, label, palette[(idx - 1) % len(palette)])
                advice = build_advice(style, length_pref, effort, idx)
                conn.execute(
                    """
                    INSERT INTO results (id, job_id, idx, file_path, title, advice_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """.strip(),
                    (result_id, job_id, idx, str(out_path), title, json.dumps(advice, ensure_ascii=False), now),
                )
        update_job_status(settings, job_id, "succeeded", None)
    except Exception as e:
        update_job_status(settings, job_id, "failed", f"生成失败：{e}")


def create_app() -> FastAPI:
    settings = build_settings()
    init_storage(settings)

    app = FastAPI(title="AI发型师（MVP）")
    app.state.settings = settings

    app.mount("/data", StaticFiles(directory=settings.data_dir), name="data")

    @app.get("/", response_class=HTMLResponse)
    def index(error: str | None = None) -> str:
        err = (
            f'<div class="error">{safe_text(error)}</div>' if error else ""
        )
        body = f"""
        <div class="header">
          <h1 class="h1">AI发型师（MVP）</h1>
          <span class="pill">PRD-001 / V0.1</span>
        </div>
        <p class="sub">上传正脸照 → 选风格 → 生成3个试戴方案 → 保存分享 + 理发建议卡</p>

        <div class="card">
          <form action="/photos" method="post" enctype="multipart/form-data">
            <label>上传你的正脸照片（JPG/PNG）</label>
            <input type="file" name="photo" accept="image/jpeg,image/png" required />
            <div class="spacer"></div>
            <label style="display:flex; gap:10px; align-items:center; font-weight:650;">
              <input type="checkbox" name="consent" value="yes" required />
              我同意照片用于生成试戴效果（可随时删除）
            </label>
            <p class="hint">拍摄建议：正脸、无遮挡、光线均匀、头发不要遮住眼睛和额头。</p>
            {err}
            <div class="spacer"></div>
            <button class="btn primary" type="submit">继续</button>
          </form>
        </div>
        """
        return html_page("AI发型师（MVP）", body)

    @app.post("/photos")
    async def upload_photo(
        photo: UploadFile = File(...),
        consent: str = Form(...),
    ) -> RedirectResponse:
        if consent != "yes":
            return RedirectResponse(url=f"/?error={url_quote('需要同意照片使用提示')}", status_code=303)

        raw = await photo.read()
        try:
            validate_upload(photo, settings, raw)
        except HTTPException as e:
            return RedirectResponse(url=f"/?error={url_quote(str(e.detail))}", status_code=303)

        photo_id, _filename = create_photo(settings, raw, str(photo.content_type or ""))
        return RedirectResponse(url=f"/preferences/{photo_id}", status_code=303)

    @app.get("/preferences/{photo_id}", response_class=HTMLResponse)
    def preferences(photo_id: str, error: str | None = None) -> str:
        photo_row = get_photo(settings, photo_id)
        file_path = Path(str(photo_row["file_path"]))
        img_url = f"/data/uploads/{file_path.name}"
        err = (
            f'<div class="error">{safe_text(error)}</div>' if error else ""
        )

        style_options = "\n".join(
            f'<option value="{safe_text(s)}">{safe_text(s)}</option>'
            for s in (
                "韩系层次",
                "法式慵懒",
                "港风短发",
                "清爽寸头",
                "轻熟中长卷",
                "日系空气刘海",
                "复古油头",
                "甜酷短发",
                "通勤锁骨发",
                "慵懒微卷",
                "高级感大波浪",
                "自然黑长直",
            )
        )

        body = f"""
        <div class="header">
          <h1 class="h1">选择风格与偏好</h1>
          <a href="/">重新上传</a>
        </div>
        <div class="row">
          <div class="col card">
            <img class="img" src="{img_url}" alt="photo preview" />
            <p class="hint">预览仅用于确认裁切范围（MVP：暂不做人脸/发际线精细分析）。</p>
          </div>

          <div class="col card">
            <form action="/generate/{photo_id}" method="post">
              <label>风格（选1）</label>
              <select name="style" required>
                <option value="" disabled selected>请选择风格</option>
                {style_options}
              </select>

              <label>长度倾向</label>
              <select name="length_pref" required>
                <option value="短">短</option>
                <option value="中" selected>中</option>
                <option value="长">长</option>
              </select>

              <label>打理投入</label>
              <select name="effort" required>
                <option value="低" selected>低</option>
                <option value="中">中</option>
                <option value="高">高</option>
              </select>

              {err}
              <div class="spacer"></div>
              <button class="btn primary" type="submit">生成 3 个方案</button>
            </form>
          </div>
        </div>
        """
        return html_page("选择风格与偏好", body)

    @app.post("/generate/{photo_id}")
    def generate(
        photo_id: str,
        background: BackgroundTasks,
        style: str = Form(...),
        length_pref: str = Form(...),
        effort: str = Form(...),
    ) -> RedirectResponse:
        if style.strip() == "":
            return RedirectResponse(
                url=f"/preferences/{photo_id}?error={url_quote('请选择一种风格')}",
                status_code=303,
            )

        job_id = create_job(settings, photo_id, style, length_pref, effort)
        background.add_task(run_generation, settings, job_id)
        return RedirectResponse(url=f"/jobs/{job_id}", status_code=303)

    @app.get("/jobs/{job_id}", response_class=HTMLResponse)
    def job_page(job_id: str) -> Response:
        job = get_job(settings, job_id)
        status = str(job["status"])
        if status == "succeeded":
            return RedirectResponse(url=f"/results/{job_id}", status_code=303)

        error = str(job["error"] or "")
        meta = '<meta http-equiv="refresh" content="2" />' if status in {"queued", "processing"} else ""

        actions = ""
        if status in {"failed", "timed_out"}:
            actions = f"""
              <form action="/jobs/{job_id}/retry" method="post" style="display:flex; gap:10px; flex-wrap:wrap;">
                <button class="btn primary" type="submit">重试</button>
                <a class="btn" href="/">重新开始</a>
              </form>
            """
        else:
            actions = '<a class="btn" href="/">返回首页</a>'

        status_text = {
            "queued": "排队中",
            "processing": "生成中",
            "failed": "失败",
            "timed_out": "超时",
            "canceled": "已取消",
            "succeeded": "成功",
        }.get(status, status)

        err_html = f'<div class="error">{safe_text(error)}</div>' if error else ""

        body = f"""
        <div class="header">
          <h1 class="h1">正在为你设计发型...</h1>
          <span class="pill">任务：{safe_text(job_id[:10])}</span>
        </div>
        <div class="card">
          <div class="kvs">
            <div class="k">当前状态</div><div class="v">{safe_text(status_text)}</div>
            <div class="k">风格</div><div class="v">{safe_text(str(job["style"]))}</div>
            <div class="k">长度/打理</div><div class="v">{safe_text(str(job["length_pref"]))} / {safe_text(str(job["effort"]))}</div>
          </div>
          <p class="hint">MVP：生成是异步任务。页面每2秒自动刷新。</p>
          {err_html}
          <div class="spacer"></div>
          {actions}
        </div>
        """
        return HTMLResponse(html_page("生成中", body, head_extra=meta))

    @app.post("/jobs/{job_id}/retry")
    def retry(job_id: str, background: BackgroundTasks) -> RedirectResponse:
        job = get_job(settings, job_id)
        new_job_id = create_job(
            settings,
            str(job["photo_id"]),
            str(job["style"]),
            str(job["length_pref"]),
            str(job["effort"]),
        )
        background.add_task(run_generation, settings, new_job_id)
        return RedirectResponse(url=f"/jobs/{new_job_id}", status_code=303)

    @app.get("/results/{job_id}", response_class=HTMLResponse)
    def results_page(job_id: str, ok: str | None = None) -> str:
        job = get_job(settings, job_id)
        if str(job["status"]) != "succeeded":
            return html_page(
                "结果不可用",
                f"""
                <div class="header">
                  <h1 class="h1">结果暂不可用</h1>
                  <a href="/jobs/{safe_text(job_id)}">返回任务页</a>
                </div>
                """,
            )

        results = list_results(settings, job_id)
        if len(results) == 0:
            return html_page(
                "无结果",
                f"""
                <div class="header">
                  <h1 class="h1">未生成结果</h1>
                  <a href="/jobs/{safe_text(job_id)}">返回任务页</a>
                </div>
                """,
            )

        ok_html = f'<div class="ok">{safe_text(ok)}</div>' if ok else ""

        cards: list[str] = []
        for r in results:
            file_path = Path(str(r["file_path"]))
            img_url = f"/data/results/{file_path.name}"
            advice = json.loads(str(r["advice_json"]))
            fit = "<br/>".join(f"• {safe_text(x)}" for x in advice.get("fit_reasons", []))
            cut = "<br/>".join(f"• {safe_text(x)}" for x in advice.get("how_to_cut", []))
            styling = "<br/>".join(f"• {safe_text(x)}" for x in advice.get("styling", []))
            risk = safe_text(str(advice.get("risk", "")))

            result_id = str(r["id"])
            cards.append(
                f"""
                <div class="card">
                  <div class="header">
                    <h1 class="h1" style="font-size:18px;">{safe_text(str(r["title"]))}</h1>
                    <span class="pill">{safe_text(result_id[:8])}</span>
                  </div>
                  <div class="spacer"></div>
                  <img class="img" src="{img_url}" alt="result" />
                  <div class="spacer"></div>
                  <div class="kvs">
                    <div class="k">适配点</div><div class="v">{fit}</div>
                    <div class="k">怎么剪</div><div class="v">{cut}</div>
                    <div class="k">怎么打理</div><div class="v">{styling}</div>
                    <div class="k">风险提示</div><div class="v">{risk}</div>
                  </div>
                  <div class="spacer"></div>
                  <form class="stack" action="/feedback/{job_id}" method="post">
                    <input type="hidden" name="result_id" value="{safe_text(result_id)}" />
                    <label>反馈</label>
                    <div style="display:flex; gap:10px; flex-wrap:wrap;">
                      <label style="display:flex; gap:8px; align-items:center; font-weight:650;">
                        <input type="radio" name="verdict" value="like" required /> 喜欢
                      </label>
                      <label style="display:flex; gap:8px; align-items:center; font-weight:650;">
                        <input type="radio" name="verdict" value="dislike" required /> 不喜欢
                      </label>
                    </div>
                    <div class="hint">不喜欢原因（可选，多选）：</div>
                    <div style="display:flex; gap:10px; flex-wrap:wrap;">
                      {reason_checkbox("显脸大")}
                      {reason_checkbox("不自然")}
                      {reason_checkbox("刘海不对")}
                      {reason_checkbox("不符合气质")}
                      {reason_checkbox("太成熟")}
                      {reason_checkbox("太幼")}
                      {reason_checkbox("不好打理")}
                      {reason_checkbox("其他")}
                    </div>
                    <button class="btn" type="submit">提交反馈</button>
                  </form>
                </div>
                """
            )

        body = f"""
        <div class="header">
          <h1 class="h1">你的试戴结果</h1>
          <div style="display:flex; gap:10px; align-items:center;">
            <a class="btn" href="/">重新开始</a>
          </div>
        </div>
        <p class="sub">MVP：目前是“可控风格 + 结果图示意”。后续接入真实图片模型后，这里将输出更真实的试戴效果。</p>
        {ok_html}
        <div class="grid">
          {''.join(cards)}
        </div>
        """
        return html_page("试戴结果", body)

    def reason_checkbox(label: str) -> str:
        key = safe_text(label)
        return f"""
        <label style="display:flex; gap:8px; align-items:center; font-weight:650;">
          <input type="checkbox" name="reasons" value="{key}" /> {key}
        </label>
        """

    @app.post("/feedback/{job_id}")
    def submit_feedback(
        job_id: str,
        result_id: str = Form(...),
        verdict: Verdict = Form(...),
        reasons: list[str] | None = Form(None),
    ) -> RedirectResponse:
        get_job(settings, job_id)

        reason_list = reasons or []
        feedback_id = uuid.uuid4().hex
        with db_connect(settings) as conn:
            conn.execute(
                """
                INSERT INTO feedback (id, job_id, result_id, verdict, reasons_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """.strip(),
                (
                    feedback_id,
                    job_id,
                    result_id,
                    verdict,
                    json.dumps(reason_list, ensure_ascii=False),
                    utc_ts(),
                ),
            )
        return RedirectResponse(url=f"/results/{job_id}?ok=已记录反馈，感谢！", status_code=303)

    return app


app = create_app()
