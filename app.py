"""FastAPI entry point for dsh-pet-web."""

from __future__ import annotations

import asyncio
import logging
import socket
import sys
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import AsyncIterator

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend import __version__, animations, prompts
from backend.asr import ASRClient, ASRError, ASRInputError
from backend.config import Config, load_config
from backend.db import Database
from backend.llm import LLMClient, LLMError
from backend.service import ChatFailure, PetService
from backend.tts import TTSClient, TTSError
from backend.wallpapers import WallpaperError

ROOT = Path(__file__).resolve().parent
ASSETS_DIR = ROOT / "assets"
WEB_DIR = ROOT / "web"
DATA_DIR = ROOT / "data"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("python_multipart").setLevel(logging.WARNING)
log = logging.getLogger("petweb")

config: Config = load_config(ROOT)
database = Database(DATA_DIR / "pet.db")
llm = LLMClient(config)
tts = TTSClient(config, DATA_DIR / "tts_cache")
asr = ASRClient(config, ROOT)
service = PetService(config, database, llm, tts, ASSETS_DIR)


class ChatRequest(BaseModel):
    text: str
    client_id: str | None = None


class ClientRequest(BaseModel):
    client_id: str | None = None


class DisturbRequest(BaseModel):
    trigger: str
    client_id: str | None = None
    text: str | None = None


class WallpaperDrawRequest(BaseModel):
    refresh_static: bool = False


class DebugEventRequest(BaseModel):
    kind: str
    app_id: str | None = None
    delay_sec: float = 5.0
    refresh_static: bool = False


LOCAL_CONTENT_ROOTS = tuple(
    (ROOT / name).resolve() for name in ("assets", "content", "web")
)


def _is_local_request(request: Request) -> bool:
    client = request.client
    host = (client.host if client else "") or ""
    return host in ("localhost", "::1") or host.startswith("127.")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    _log_missing_animations()
    await service.start()
    if asr.available:
        try:
            await asyncio.to_thread(asr.load)
        except Exception as exc:
            log.warning("SenseVoice ASR 未就绪：%s", exc)
    try:
        yield
    finally:
        await service.stop()
        await llm.close()
        database.close()


app = FastAPI(
    title=config.app.name,
    version=config.app.version,
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
)


# ---------------------------------------------------------------------------
# Page and assets
# ---------------------------------------------------------------------------
@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(
        WEB_DIR / "index.html",
        media_type="text/html; charset=utf-8",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/manifest.webmanifest", include_in_schema=False)
async def manifest() -> FileResponse:
    return FileResponse(
        WEB_DIR / "manifest.webmanifest",
        media_type="application/manifest+json",
        headers={"Cache-Control": "no-cache"},
    )


app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")
app.mount("/assets", StaticFiles(directory=str(ASSETS_DIR)), name="assets")


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------
@app.get("/api/health")
async def health() -> dict:
    return {
        "ok": True,
        "version": __version__,
        "llm_available": llm.available,
        "voice_available": tts.available,
        "asr_available": asr.available,
        "asr_ready": asr.ready,
        "formats": service.available_formats(),
        "meme_count": len(service.memes.entries),
        "chat_count": database.chat_count(),
        "night": service.schedule.public_state(),
    }


@app.get("/api/bootstrap")
async def bootstrap() -> dict:
    data = service.bootstrap()
    data["version"] = __version__
    data["asr"] = {
        "enabled": config.asr.enabled,
        "available": asr.available and asr.ready,
        "max_seconds": config.asr.max_seconds,
    }
    return data


@app.get("/api/animations")
async def get_animations() -> dict:
    data = animations.manifest()
    data["formats"] = service.available_formats()
    return data


@app.get("/api/memes")
async def get_memes() -> dict:
    return service.memes_payload()


@app.get("/api/state")
async def get_state(
    client_id: str | None = Query(default=None),
    visible: bool | None = Query(default=None),
    ready: bool | None = Query(default=None),
) -> dict:
    return service.state(client_id, visible=visible, ready=ready)


@app.get("/api/schedule")
async def get_schedule(
    start: date | None = Query(default=None),
    end: date | None = Query(default=None),
    include_ambient: bool = Query(default=False),
) -> dict:
    today = service.schedule.now().date()
    start_date = start or end or today
    end_date = end or start or today
    if end_date < start_date:
        raise HTTPException(status_code=400, detail="结束日期不能早于开始日期")
    if (end_date - start_date).days > 7:
        raise HTTPException(status_code=400, detail="一次最多查看 8 天")
    data = service.schedule.schedule_snapshot(
        start_date, end_date, include_ambient=include_ambient
    )
    data["ok"] = True
    return data


@app.post("/api/debug/events/request")
async def request_debug_event(
    request: Request,
    payload: DebugEventRequest,
) -> dict:
    if not config.debug.enabled:
        raise HTTPException(status_code=403, detail="调试入口已关闭")
    if not _is_local_request(request):
        if not config.debug.allow_remote:
            raise HTTPException(status_code=403, detail="调试入口只允许本机访问")
        token = request.headers.get("x-debug-token") or ""
        if not config.debug.token or token != config.debug.token:
            raise HTTPException(status_code=403, detail="调试令牌无效")
    result = service.schedule.request_debug_event(
        kind=payload.kind,
        app_id=payload.app_id,
        delay_sec=payload.delay_sec,
        refresh_static=payload.refresh_static,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=str(result.get("error") or "bad_request"))
    return result


@app.get("/api/headwindow/local/{path:path}")
async def headwindow_local(path: str) -> FileResponse:
    """Serve local music/video/game/page files for head-top windows.

    Only the project's content directories are exposed.  Keeping this behind a
    route (instead of serving the whole project root) makes local resources and
    remote URLs equally usable without exposing .env / pet.db.
    """

    if not path or "\x00" in path:
        raise HTTPException(status_code=404, detail="文件不存在")
    target = (ROOT / path).resolve()
    if not any(
        target == base or base in target.parents for base in LOCAL_CONTENT_ROOTS
    ):
        raise HTTPException(status_code=404, detail="文件不存在")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(
        target,
        headers={"Cache-Control": "public, max-age=300"},
    )


@app.get("/api/wallpapers")
async def get_wallpapers() -> dict:
    return {"ok": True, **service.wallpapers.snapshot()}


@app.post("/api/wallpapers/draw")
async def draw_wallpaper(request: WallpaperDrawRequest | None = None) -> dict:
    try:
        result = await service.draw_wallpaper(
            refresh_static=bool(request.refresh_static if request else False)
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, **result}


@app.get("/api/wallpapers/{wallpaper_id}/image")
async def wallpaper_image(wallpaper_id: str) -> FileResponse:
    try:
        path = service.wallpapers.image_path(wallpaper_id)
    except WallpaperError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(
        path,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.get("/api/wallpapers/{wallpaper_id}/code")
async def wallpaper_code(wallpaper_id: str) -> dict:
    try:
        html = service.wallpapers.read_code(wallpaper_id)
    except WallpaperError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "ok": True,
        "id": wallpaper_id,
        "html": html,
        "cache_control": "public, max-age=86400",
    }


@app.get("/api/messages")
async def get_messages(
    after_id: int | None = Query(default=None, ge=0),
    limit: int = Query(default=200, ge=1, le=500),
) -> dict:
    return {
        "messages": database.get_chat_messages(after_id=after_id, limit=limit),
    }


@app.post("/api/chat", response_model=None)
async def chat(request: ChatRequest) -> JSONResponse | dict:
    try:
        result = await service.chat(request.text, request.client_id)
        return {"ok": True, **result}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ChatFailure as exc:
        return JSONResponse(
            status_code=502,
            content={
                "ok": False,
                "detail": str(exc),
                "user": exc.user_message,
            },
        )
    except LLMError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/asr")
async def speech_to_text(request: Request) -> dict:
    if not asr.available:
        raise HTTPException(status_code=503, detail="语音识别没有开启或模型未安装")
    content_type = request.headers.get("content-type", "").lower()
    if not content_type.startswith("application/octet-stream"):
        raise HTTPException(status_code=415, detail="请上传 16k 单声道 PCM 音频")
    audio = await request.body()
    max_bytes = int(config.asr.max_seconds * 16000 * 2) + 4
    if len(audio) > max_bytes:
        raise HTTPException(status_code=413, detail="录音太长了")
    try:
        text, duration = await asyncio.to_thread(asr.recognize, audio)
    except ASRInputError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ASRError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"ok": True, "text": text, "duration": round(duration, 2)}


@app.post("/api/whisper")
async def whisper(request: ClientRequest | None = None) -> dict:
    try:
        message = await service.whisper(request.client_id if request else None)
        return {"ok": True, "message": message}
    except LLMError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/disturb")
async def disturb(request: DisturbRequest) -> dict:
    trigger = (request.trigger or "").strip().lower()
    if trigger not in ("click", "drag", "chat", "voice", "whisper", "action"):
        raise HTTPException(status_code=400, detail="未知的打扰类型")
    message = service.disturb(
        trigger,
        text=request.text or "",
        client_id=request.client_id,
    )
    return {
        "ok": True,
        "message": message,
        "night": service.schedule.public_state(),
    }


@app.post("/api/clear")
async def clear() -> dict:
    result = await service.clear()
    return {"ok": True, **result}


@app.get("/api/tts")
async def text_to_speech(
    text: str = Query(..., min_length=1, max_length=500),
    voice: str | None = Query(default=None),
) -> Response:
    if service.is_muted:
        raise HTTPException(status_code=423, detail="夜间静音中")
    if not tts.available:
        raise HTTPException(status_code=503, detail="语音合成没有开启")
    clean = prompts.strip_action_tags(text)
    if not clean:
        raise HTTPException(status_code=400, detail="要念的文字是空的")
    try:
        audio = await tts.synthesize(clean, voice)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except TTSError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return Response(
        content=audio,
        media_type="audio/mpeg",
        headers={"Cache-Control": "public, max-age=86400"},
    )


# ---------------------------------------------------------------------------
# Startup helpers
# ---------------------------------------------------------------------------
def _log_missing_animations() -> None:
    missing = [
        name
        for name in animations.all_animation_names()
        if not (ASSETS_DIR / "webm" / f"{name}.webm").exists()
    ]
    if missing:
        log.warning("缺少 %s 个动画素材：%s", len(missing), "、".join(missing))
    else:
        log.info(
            "动画素材检查通过：webm=%s mov=%s",
            len(list((ASSETS_DIR / "webm").glob("*.webm"))),
            len(list((ASSETS_DIR / "mov").glob("*.mov"))),
        )


def _lan_ips() -> list[str]:
    ips: list[str] = []
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect(("8.8.8.8", 80))
            ips.append(probe.getsockname()[0])
        finally:
            probe.close()
    except OSError:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if ip.startswith("127.") or ip.startswith("169.254."):
                continue
            if ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    return ips


def print_banner() -> None:
    host = config.server.host
    port = config.server.port
    local_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    print("=" * 62, flush=True)
    print(f"  {config.app.name}  v{config.app.version}", flush=True)
    print(f"  本机打开        http://{local_host}:{port}/", flush=True)
    if host in ("0.0.0.0", "::"):
        for ip in _lan_ips():
            print(f"  手机/平板打开   http://{ip}:{port}/", flush=True)
    print(f"  模型            {config.llm.model} ({'已配置' if llm.available else '未配置 API Key'})", flush=True)
    print(
        f"  语音            {config.voice.name} ({'开启' if tts.available else '关闭'})",
        flush=True,
    )
    print(
        f"  语音识别        SenseVoice ({'启用' if asr.available else '关闭'})",
        flush=True,
    )
    print(f"  API 文档        http://{local_host}:{port}/api/docs", flush=True)
    print("=" * 62, flush=True)


if __name__ == "__main__":
    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass
    print_banner()
    uvicorn.run(
        app,
        host=config.server.host,
        port=config.server.port,
        log_level="info",
        access_log=True,
    )
