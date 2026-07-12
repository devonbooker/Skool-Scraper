"""Authentication and browser-session lifecycle.

Uses Playwright to drive a real browser through Skool's normal login flow. A
successful login's cookies/localStorage are persisted to a *storage state* file
so subsequent runs reuse the session instead of logging in every time.

Nothing here bypasses any protection: it performs exactly the interactive login
a person would, then reuses the resulting session.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import TracebackType

from playwright.async_api import (
    Browser,
    BrowserContext,
    Page,
    Playwright,
    async_playwright,
)

from .config import Settings
from .logger import get_logger

logger = get_logger(__name__)


class AuthError(RuntimeError):
    """Raised when login fails or credentials are missing."""


class BrowserSession:
    """Async context manager that yields an authenticated Playwright context.

    Usage::

        async with BrowserSession(settings) as session:
            page = await session.new_page()
            ...
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None

    # -- context manager protocol ------------------------------------------ #

    async def __aenter__(self) -> BrowserSession:
        await self.start()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()

    # -- lifecycle --------------------------------------------------------- #

    async def start(self) -> None:
        self._playwright = await async_playwright().start()
        launch_kwargs: dict = {
            "headless": self.settings.headless,
            "slow_mo": self.settings.slow_mo_ms or 0,
        }
        if self.settings.browser_executable_path is not None:
            launch_kwargs["executable_path"] = str(self.settings.browser_executable_path)
        self._browser = await self._playwright.chromium.launch(**launch_kwargs)
        storage_state = self._existing_storage_state()
        self._context = await self._browser.new_context(
            storage_state=storage_state,
            user_agent=(
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
            ),
        )
        self._context.set_default_timeout(self.settings.page_timeout_ms)
        self._context.set_default_navigation_timeout(self.settings.navigation_timeout_ms)

    async def close(self) -> None:
        if self._context is not None:
            await self._context.close()
        if self._browser is not None:
            await self._browser.close()
        if self._playwright is not None:
            await self._playwright.stop()

    # -- helpers ----------------------------------------------------------- #

    def _existing_storage_state(self) -> str | None:
        path = self.settings.storage_state_path
        if path.exists():
            logger.info("Reusing saved login session from %s", path)
            return str(path)
        return None

    @property
    def context(self) -> BrowserContext:
        if self._context is None:
            raise RuntimeError("BrowserSession not started; use 'async with'.")
        return self._context

    async def new_page(self) -> Page:
        return await self.context.new_page()

    async def save_storage_state(self) -> None:
        """Persist cookies/localStorage so future runs skip the login form."""
        path = self.settings.storage_state_path
        path.parent.mkdir(parents=True, exist_ok=True)
        await self.context.storage_state(path=str(path))
        logger.info("Saved login session to %s", path)

    # -- authentication ---------------------------------------------------- #

    async def is_authenticated(self) -> bool:
        """Heuristic check: can we load an authenticated-only page?

        Loads the Skool home ("/") and looks for signals that we are logged in
        (absence of the login form / presence of an authenticated nav).
        """
        page = await self.new_page()
        try:
            await page.goto(self.settings.base_url, wait_until="domcontentloaded")
            # If a password field is present we are on a login/landing page.
            has_password_field = await page.locator("input[type='password']").count() > 0
            # Skool exposes user data in __NEXT_DATA__ when authenticated.
            authed = await page.evaluate(
                """() => {
                    try {
                        const el = document.getElementById('__NEXT_DATA__');
                        if (!el) return false;
                        const data = JSON.parse(el.textContent || '{}');
                        const props = data?.props?.pageProps || {};
                        return Boolean(props.currentUser || props.user || props.authUser);
                    } catch (e) { return false; }
                }"""
            )
            return bool(authed) and not has_password_field
        except Exception as exc:  # pragma: no cover - network dependent
            logger.debug("Auth check failed: %s", exc)
            return False
        finally:
            await page.close()

    async def login(self, force: bool = False) -> None:
        """Perform the interactive login flow and persist the session.

        If a valid session already exists and ``force`` is False, this is a
        no-op beyond verification.
        """
        if not force and await self.is_authenticated():
            logger.info("Existing session is still valid; skipping login.")
            return

        creds = self.settings.credentials
        if not creds.is_complete:
            raise AuthError(
                "Missing credentials. Set SKOOL_EMAIL and SKOOL_PASSWORD in your "
                "environment or .env file."
            )

        page = await self.new_page()
        try:
            login_url = f"{self.settings.base_url.rstrip('/')}/login"
            logger.info("Navigating to login page %s", login_url)
            await page.goto(login_url, wait_until="domcontentloaded")

            await page.fill("input[type='email'], input[name='email']", creds.email)
            assert creds.password is not None
            await page.fill(
                "input[type='password'], input[name='password']",
                creds.password.get_secret_value(),
            )
            await page.click("button[type='submit']")

            # Wait for either a navigation away from /login or an error message.
            try:
                await page.wait_for_url(
                    lambda url: "/login" not in url,
                    timeout=self.settings.navigation_timeout_ms,
                )
            except Exception:
                pass  # fall through to explicit auth verification

            if not await self.is_authenticated():
                raise AuthError(
                    "Login did not complete. Check your credentials, or complete "
                    "any 2FA/challenge in a non-headless run (headless: false)."
                )

            await self.save_storage_state()
            logger.info("Login successful.")
        finally:
            await page.close()


def seed_storage_state_from_env(settings: Settings) -> bool:
    """Seed the saved login session from a base64 env var, if provided.

    Set ``SKOOL_STORAGE_STATE_B64`` to the base64-encoded contents of a
    ``storage_state.json`` produced by a local ``archive login``. This lets a
    cloud deployment reuse a session established interactively on your own
    machine, avoiding a fresh (and easily-challenged) headless login from a
    datacenter IP. Returns True if a session was written.
    """
    import base64
    import os

    encoded = os.environ.get("SKOOL_STORAGE_STATE_B64")
    if not encoded:
        return False
    path = settings.storage_state_path
    if path.exists():
        return False  # never clobber an existing (possibly newer) session
    try:
        raw = base64.b64decode(encoded)
        # Validate it is JSON before writing.
        json.loads(raw)
    except (ValueError, json.JSONDecodeError) as exc:
        logger.warning("SKOOL_STORAGE_STATE_B64 is not valid base64 JSON: %s", exc)
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    logger.info("Seeded login session from SKOOL_STORAGE_STATE_B64 -> %s", path)
    return True


def storage_state_summary(path: Path) -> dict:
    """Return a small, non-sensitive summary of a saved storage state file."""
    if not path.exists():
        return {"exists": False}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {
            "exists": True,
            "cookies": len(data.get("cookies", [])),
            "origins": len(data.get("origins", [])),
        }
    except json.JSONDecodeError:
        return {"exists": True, "cookies": 0, "origins": 0, "corrupt": True}
