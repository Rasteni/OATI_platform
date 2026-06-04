"""
Прокси для фото с pknd.mos.ru и других mos.ru-серверов.
Решает CORS / mixed-content / геоблокировку при отображении в браузере.

При ошибке возвращает прозрачный 1×1 PNG (а не HTTP-ошибку),
чтобы фронт мог детектировать "нет фото" через naturalWidth.
"""
import hashlib
import logging
import time
from urllib.parse import unquote, urlparse

from fastapi import APIRouter, HTTPException, Query, Response
import httpx

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/photo", tags=["photo"])

# Whitelist хостов
EXACT_HOSTS = {
    "pknd.mos.ru", "www.pknd.mos.ru",
    "pkn.mos.ru", "www.pkn.mos.ru",
    "data.mos.ru", "static.mos.ru", "media.mos.ru",
    "ds.mos.ru", "files.mos.ru",
    "oati.mos.ru",
}
ALLOWED_SUFFIXES = (".mos.ru", ".gov.ru")


def _is_allowed_host(host: str) -> bool:
    if not host:
        return False
    h = host.lower()
    if h in EXACT_HOSTS:
        return True
    return any(h.endswith(sfx) for sfx in ALLOWED_SUFFIXES)


# Кеш в памяти
_CACHE: dict[str, tuple[float, bytes, str]] = {}
_CACHE_TTL = 3600
_CACHE_MAX = 1000


def _cache_get(key: str):
    item = _CACHE.get(key)
    if not item:
        return None
    ts, content, ctype = item
    if time.time() - ts > _CACHE_TTL:
        _CACHE.pop(key, None)
        return None
    return content, ctype


def _cache_set(key: str, content: bytes, ctype: str):
    if len(_CACHE) >= _CACHE_MAX:
        oldest = min(_CACHE.keys(), key=lambda k: _CACHE[k][0])
        _CACHE.pop(oldest, None)
    _CACHE[key] = (time.time(), content, ctype)


# Прозрачный 1×1 PNG для "фото недоступно"
_PLACEHOLDER = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c63600100000005000174fd5ac90000000049454e44ae426082"
)


def _placeholder_response(status: str) -> Response:
    return Response(
        content=_PLACEHOLDER,
        media_type="image/png",
        headers={
            "Cache-Control": "public, max-age=60",
            "X-Photo-Status": status,
        },
    )


@router.get("/proxy")
async def photo_proxy(url: str = Query(..., description="URL фото")):
    """
    Проксирует изображение с внешнего сервера через наш бэкенд.

    Если upstream вернул ошибку или фото битое — отдаём 1×1 PNG.
    Фронт детектирует это по `naturalWidth <= 4`.
    """
    try:
        url = unquote(url)
        parsed = urlparse(url)

        if parsed.scheme not in ("http", "https"):
            return _placeholder_response("invalid-scheme")

        if not _is_allowed_host(parsed.hostname):
            log.warning("Photo proxy: хост запрещён: %s", parsed.hostname)
            return _placeholder_response("forbidden-host")

        # Кеш
        key = hashlib.md5(url.encode()).hexdigest()
        cached = _cache_get(key)
        if cached:
            content, ctype = cached
            return Response(content=content, media_type=ctype, headers={
                "Cache-Control": "public, max-age=3600",
                "X-Cache": "HIT",
            })

        # Загрузка
        try:
            async with httpx.AsyncClient(
                timeout=15.0,
                follow_redirects=True,
                verify=False,  # mos.ru иногда с самоподписанными
            ) as client:
                r = await client.get(url, headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                                  "Chrome/120.0.0.0 Safari/537.36",
                    "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
                    "Accept-Language": "ru,en-US;q=0.7,en;q=0.3",
                    "Referer": f"{parsed.scheme}://{parsed.hostname}/",
                })

            if r.status_code != 200:
                log.warning("Photo upstream %s → HTTP %d", url[:80], r.status_code)
                return _placeholder_response(f"upstream-{r.status_code}")

            content = r.content
            if len(content) < 100:
                return _placeholder_response("too-small")

            ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()

            # Определяем тип по сигнатуре байтов если заголовок плох
            if not ctype.startswith("image/"):
                if content[:3] == b"\xff\xd8\xff":
                    ctype = "image/jpeg"
                elif content[:8] == b"\x89PNG\r\n\x1a\n":
                    ctype = "image/png"
                elif content[:6] in (b"GIF87a", b"GIF89a"):
                    ctype = "image/gif"
                elif content[:4] == b"RIFF" and len(content) > 12 and content[8:12] == b"WEBP":
                    ctype = "image/webp"
                else:
                    log.warning("Photo: не изображение, ctype=%s, sig=%s",
                                ctype, content[:8].hex())
                    return _placeholder_response("not-image")

            _cache_set(key, content, ctype)
            return Response(content=content, media_type=ctype, headers={
                "Cache-Control": "public, max-age=3600",
                "X-Cache": "MISS",
            })

        except httpx.HTTPError as e:
            log.warning("Photo proxy network error %s: %s", url[:80], e)
            return _placeholder_response(f"network-{type(e).__name__}")

    except Exception as e:
        # Любая необработанная ошибка — отдаём плейсхолдер, не 500
        log.exception("Photo proxy unhandled: %s", e)
        return _placeholder_response("error")
