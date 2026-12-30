"""Run the mentor bots.

  python -m mentor                    every domain pack that has a BOT_TOKEN_<DOMAIN>
  python -m mentor public_speaking    only these packs
"""

import asyncio
import logging
import sys

from . import config, domain
from .telegram import run

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def main() -> None:
    if not config.GROQ_API_KEY:
        raise SystemExit("Set GROQ_API_KEY in .env")
    keys = sys.argv[1:] or domain.available()
    unknown = set(keys) - set(domain.available())
    if unknown:
        raise SystemExit(f"Unknown domain(s): {', '.join(unknown)}. Available: {', '.join(domain.available())}")
    asyncio.run(run([domain.load(k) for k in keys]))


if __name__ == "__main__":
    main()
