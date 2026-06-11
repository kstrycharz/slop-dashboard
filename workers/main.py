"""
Worker entrypoint — runs all pollers as concurrent threads.
"""
import logging
import threading
import time

from robinhood_poller import run as rh_main
from news_poller import poll as news_poll
from weather_poller import poll as weather_poll
from espp_poller import poll as espp_poll
from truth_poller import poll as truth_poll

import redis
import os

logging.basicConfig(level=logging.INFO, format="%(asctime)s [workers] %(message)s")
log = logging.getLogger(__name__)

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379")
NEWS_INTERVAL = int(os.getenv("NEWS_POLL_INTERVAL", 300))
WEATHER_INTERVAL = int(os.getenv("WEATHER_POLL_INTERVAL", 900))
ESPP_INTERVAL = int(os.getenv("ROBINHOOD_POLL_INTERVAL", 60))
TRUTH_INTERVAL = int(os.getenv("TRUTH_POLL_INTERVAL", 300))


def run_loop(fn, interval: int, name: str, r=None):
    while True:
        try:
            if r:
                fn(r)
            else:
                fn()
        except Exception as e:
            log.error(f"{name} error: {e}")
        time.sleep(interval)


def main():
    r = redis.from_url(REDIS_URL, decode_responses=True)

    threads = [
        threading.Thread(target=rh_main, name="robinhood", daemon=True),
        threading.Thread(target=run_loop, args=(news_poll, NEWS_INTERVAL, "news", r), daemon=True),
        threading.Thread(target=run_loop, args=(weather_poll, WEATHER_INTERVAL, "weather", r), daemon=True),
        threading.Thread(target=run_loop, args=(espp_poll, ESPP_INTERVAL, "espp", r), daemon=True),
        threading.Thread(target=run_loop, args=(truth_poll, TRUTH_INTERVAL, "truth", r), daemon=True),
    ]

    for t in threads:
        log.info(f"Starting {t.name} worker")
        t.start()

    # Keep main thread alive
    for t in threads:
        t.join()


if __name__ == "__main__":
    main()
