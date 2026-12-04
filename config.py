"""Configuration for the Apartments.com Scraper. Everything can be set with an environment
variable; the defaults work out of the box.

    PORT                   port the API listens on (default 8000)
    APARTMENTS_COM_PROXY   optional proxy URL for every request, e.g. http://user:pass@host:port
                           (default: none. Apartments.com answers your own connection: no proxy
                           needed)
    CACHE                  0 fetches anew on every call (default 1: an answer is kept in memory for
                           a while)

Everything else below is a plain constant with a working default.
"""
import os

PORT = int(os.environ.get("PORT", "8000"))

APARTMENTS_COM_PROXY = os.environ.get("APARTMENTS_COM_PROXY") or None


# ---- what the code reads off config: defaults for a direct run ----
APARTMENTS_COM_EXIT = APARTMENTS_COM_PROXY      # the exit every session leaves through: your proxy, or direct
APARTMENTS_COM_TOKEN_MAX_AGE = 6 * 3600
APARTMENTS_COM_UNSHOWN_FIELDS = False
CACHE_ENABLED = os.environ.get("CACHE", "1").lower() not in ("0", "false", "no", "off")   # answers kept in memory for a while (cache.py)
MAX_RETRIES = 3
RETRY_BACKOFF = 2
