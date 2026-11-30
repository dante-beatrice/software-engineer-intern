"""Client for the mock account-opening service.

The mock deduplicates on `Idempotency-Key` alone. That is what makes a retry
after a lost response safe: the first attempt may already have been ingested
while its receipt was delayed, and the retry returns that stored receipt with
`deduplicated: true` instead of submitting the file again.
"""
import asyncio

import httpx

from ..config import Settings, backoff_delay


class OnboardingFailure(Exception):
    """The receipt was not obtained after the configured attempts."""


def _error_text(response: httpx.Response, fallback: str) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text[:200] or fallback
    if isinstance(body, dict) and body.get("error"):
        return str(body["error"])
    return fallback


class OnboardingClient:
    def __init__(self, settings: Settings, http: httpx.AsyncClient):
        self._settings = settings
        self._http = http

    async def deliver(
        self, file_name: str, idempotency_key: str, content: bytes
    ) -> dict:
        last_error = "no attempt made"
        for attempt in range(1, self._settings.onboarding_max_attempts + 1):
            try:
                response = await self._http.post(
                    self._settings.onboarding_url,
                    headers={
                        "Idempotency-Key": idempotency_key,
                        "X-File-Name": file_name,
                    },
                    content=content,
                    timeout=self._settings.onboarding_timeout_seconds,
                )
            except httpx.TimeoutException:
                # Ingestion may have succeeded before the receipt was delayed.
                # The next attempt reuses the key and only fetches the receipt.
                last_error = (
                    f"timeout after {self._settings.onboarding_timeout_seconds:g}s"
                    " (receipt unknown; retrying with the same key)"
                )
            except httpx.HTTPError as exc:
                last_error = f"transport error: {exc.__class__.__name__}"
            else:
                if response.status_code == 200:
                    return response.json()
                if response.status_code == 400:
                    raise OnboardingFailure(
                        "account-opening rejected the request: "
                        + _error_text(response, "invalid request")
                    )
                last_error = f"HTTP {response.status_code}: " + _error_text(response, "")
            if attempt < self._settings.onboarding_max_attempts:
                await asyncio.sleep(
                    backoff_delay(attempt, self._settings.backoff_base_seconds)
                )
        raise OnboardingFailure(
            f"delivery failed after {self._settings.onboarding_max_attempts}"
            f" attempts: {last_error}"
        )
