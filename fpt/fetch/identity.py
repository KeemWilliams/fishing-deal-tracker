"""Who the crawler says it is. Read from the environment, never hardcoded.

`FISHPRICEBOT_CONTACT` (required to crawl): the email a store can write to.
`FISHPRICEBOT_URL` (optional): the page that describes the bot.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping

BOT_TOKEN = "FishPriceBot/0.1"
DEFAULT_BOT_URL = "https://keemwilliams.github.io/fishing-deal-tracker/bot"
CONTACT_ENV = "FISHPRICEBOT_CONTACT"
URL_ENV = "FISHPRICEBOT_URL"

# Both values go into an HTTP header, so anything that could break out of it
# (spaces, line breaks, parentheses, semicolons) is refused.
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_URL_RE = re.compile(r"https://[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?:/[A-Za-z0-9._~/-]*)?")


class BotIdentityError(RuntimeError):
    """The crawler has no valid identity, so it must not send any request."""


def bot_user_agent(env: Mapping[str, str] | None = None) -> str:
    env = os.environ if env is None else env
    contact = (env.get(CONTACT_ENV) or "").strip()
    if not contact:
        raise BotIdentityError(
            f"{CONTACT_ENV} is not set. Refusing to crawl: set it to the email address "
            "stores can use to reach the bot's owner."
        )
    if not _EMAIL_RE.fullmatch(contact):
        raise BotIdentityError(f"{CONTACT_ENV} is not a plain email address. Refusing to crawl.")
    url = (env.get(URL_ENV) or "").strip() or DEFAULT_BOT_URL
    if not _URL_RE.fullmatch(url):
        raise BotIdentityError(f"{URL_ENV} is not a plain https URL. Refusing to crawl.")
    return f"{BOT_TOKEN} (+{url}; {contact})"
