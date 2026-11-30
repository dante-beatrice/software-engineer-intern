"""Client for the mock OCR vendor.

Contract mapping:
  200 -> parsed fields
  500 / timeout -> transient, retried with exponential backoff
  422 -> unreadable scan, terminal (repeating the same image cannot help)
  400 -> malformed request, terminal (a bug on our side, not worth retrying)
"""
import asyncio

import httpx

from ..config import Settings, backoff_delay


class OcrUnreadable(Exception):
    """The scan cannot be read (HTTP 422); retrying cannot help."""


class OcrFailure(Exception):
    """No fields were produced after the configured attempts."""


def _error_text(response: httpx.Response, fallback: str) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text[:200] or fallback
    if isinstance(body, dict) and body.get("error"):
        return str(body["error"])
    return fallback


class OcrClient:
    def __init__(self, settings: Settings, http: httpx.AsyncClient):
        self._settings = settings
        self._http = http

    async def parse(self, case_id: str, image_ref: str) -> dict:
        last_error = "no attempt made"
        for attempt in range(1, self._settings.ocr_max_attempts + 1):
            try:
                response = await self._http.post(
                    self._settings.ocr_url,
                    json={"case_id": case_id, "image_ref": image_ref},
                    timeout=self._settings.ocr_timeout_seconds,
                )
            except httpx.TimeoutException:
                last_error = f"timeout after {self._settings.ocr_timeout_seconds:g}s"
            except httpx.HTTPError as exc:
                last_error = f"transport error: {exc.__class__.__name__}"
            else:
                if response.status_code == 200:
                    return response.json()
                if response.status_code == 422:
                    raise OcrUnreadable(_error_text(response, "scan unreadable"))
                if response.status_code == 400:
                    raise OcrFailure(
                        "OCR rejected the request: " + _error_text(response, "invalid request")
                    )
                last_error = f"HTTP {response.status_code}: " + _error_text(response, "")
            if attempt < self._settings.ocr_max_attempts:
                await asyncio.sleep(
                    backoff_delay(attempt, self._settings.backoff_base_seconds)
                )
        raise OcrFailure(
            f"OCR failed after {self._settings.ocr_max_attempts} attempts: {last_error}"
        )
