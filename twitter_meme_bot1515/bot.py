import argparse
import datetime as dt
import json
import logging
import os
import random
import tempfile
from pathlib import Path
from typing import Any

import requests
import tweepy
from apscheduler.schedulers.blocking import BlockingScheduler
from dotenv import load_dotenv


IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".gif")
REQUEST_HEADERS = {"User-Agent": "twitter-meme-bot/1.0"}


def load_settings() -> dict[str, Any]:
    load_dotenv()
    return {
        "api_key": required_env("TWITTER_API_KEY"),
        "api_secret": required_env("TWITTER_API_SECRET"),
        "access_token": required_env("TWITTER_ACCESS_TOKEN"),
        "access_token_secret": required_env("TWITTER_ACCESS_TOKEN_SECRET"),
        "memes_per_day": int(os.getenv("MEMES_PER_DAY", "15")),
        "meme_api_url": os.getenv("MEME_API_URL", "https://meme-api.com/gimme"),
        "state_file": Path(os.getenv("STATE_FILE", "bot_state.json")),
        "post_start_hour": int(os.getenv("POST_START_HOUR", "8")),
        "post_end_hour": int(os.getenv("POST_END_HOUR", "23")),
        "min_minutes_between_posts": int(os.getenv("MIN_MINUTES_BETWEEN_POSTS", "20")),
    }


def required_env(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def load_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"posted": {}, "schedules": {}, "seen_urls": []}
    with path.open("r", encoding="utf-8") as file:
        return json.load(file)


def save_state(path: Path, state: dict[str, Any]) -> None:
    path.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")


def today_key() -> str:
    return dt.date.today().isoformat()


def posted_today_count(state: dict[str, Any]) -> int:
    return int(state.get("posted", {}).get(today_key(), 0))


def increment_daily_count(state: dict[str, Any]) -> None:
    state.setdefault("posted", {})
    state["posted"][today_key()] = posted_today_count(state) + 1


def remember_url(state: dict[str, Any], url: str) -> None:
    seen_urls = state.setdefault("seen_urls", [])
    if url not in seen_urls:
        seen_urls.append(url)
    del seen_urls[:-300]


def build_twitter_clients(settings: dict[str, Any]) -> tuple[tweepy.Client, tweepy.API]:
    auth = tweepy.OAuth1UserHandler(
        settings["api_key"],
        settings["api_secret"],
        settings["access_token"],
        settings["access_token_secret"],
    )
    api = tweepy.API(auth)

    client = tweepy.Client(
        consumer_key=settings["api_key"],
        consumer_secret=settings["api_secret"],
        access_token=settings["access_token"],
        access_token_secret=settings["access_token_secret"],
    )
    return client, api


def fetch_meme(api_url: str, seen_urls: list[str], max_attempts: int = 10) -> dict[str, str]:
    for _ in range(max_attempts):
        response = requests.get(api_url, headers=REQUEST_HEADERS, timeout=20)
        response.raise_for_status()
        meme = response.json()

        image_url = meme.get("url")
        if meme.get("nsfw") or meme.get("spoiler"):
            continue
        if not image_url or image_url in seen_urls:
            continue
        if not image_url.lower().split("?")[0].endswith(IMAGE_EXTENSIONS):
            continue

        return {
            "title": str(meme.get("title") or "Daily meme").strip(),
            "subreddit": str(meme.get("subreddit") or "").strip(),
            "image_url": image_url,
        }

    raise RuntimeError("Could not find a fresh image meme after several attempts.")


def download_image(url: str) -> Path:
    response = requests.get(url, headers=REQUEST_HEADERS, timeout=30)
    response.raise_for_status()

    suffix = Path(url.split("?")[0]).suffix or ".jpg"
    temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
    try:
        temp_file.write(response.content)
        return Path(temp_file.name)
    finally:
        temp_file.close()


def make_tweet_text(meme: dict[str, str]) -> str:
    suffix = f" (r/{meme['subreddit']})" if meme["subreddit"] else ""
    text = f"{meme['title']}{suffix}"
    if len(text) <= 275:
        return text
    return text[:272].rstrip() + "..."


def post_one_meme(settings: dict[str, Any]) -> bool:
    state = load_state(settings["state_file"])
    if posted_today_count(state) >= settings["memes_per_day"]:
        logging.info("Daily limit already reached.")
        return False

    client, api = build_twitter_clients(settings)
    meme = fetch_meme(settings["meme_api_url"], state.get("seen_urls", []))
    image_path = download_image(meme["image_url"])

    try:
        media = api.simple_upload(str(image_path))
        media_id = getattr(media, "media_id_string", str(media.media_id))
        logging.info("Uploaded media ID: %s", media_id)

        client.create_tweet(
            media_ids=[media_id],
            user_auth=True,
        )

        increment_daily_count(state)
        remember_url(state, meme["image_url"])
        save_state(settings["state_file"], state)
        logging.info("Posted meme with no caption: %s", meme["title"])
        return True
    finally:
        image_path.unlink(missing_ok=True)


def random_daily_times(settings: dict[str, Any]) -> list[dt.time]:
    count = settings["memes_per_day"]
    start_minute = settings["post_start_hour"] * 60
    end_minute = settings["post_end_hour"] * 60
    min_gap = settings["min_minutes_between_posts"]

    if count <= 0:
        raise ValueError("MEMES_PER_DAY must be greater than 0.")
    if not 0 <= settings["post_start_hour"] <= 23 or not 0 <= settings["post_end_hour"] <= 23:
        raise ValueError("POST_START_HOUR and POST_END_HOUR must be between 0 and 23.")
    if start_minute >= end_minute:
        raise ValueError("POST_START_HOUR must be before POST_END_HOUR.")
    if min_gap < 0:
        raise ValueError("MIN_MINUTES_BETWEEN_POSTS cannot be negative.")

    window = end_minute - start_minute
    if count > window + 1:
        raise ValueError("Too many posts for the configured posting window.")
    if count > 1 and (count - 1) * min_gap > window:
        raise ValueError("MIN_MINUTES_BETWEEN_POSTS is too large for this many daily posts.")

    for _ in range(1000):
        minutes = sorted(random.sample(range(start_minute, end_minute + 1), count))
        if all((right - left) >= min_gap for left, right in zip(minutes, minutes[1:])):
            return [dt.time(hour=minute // 60, minute=minute % 60) for minute in minutes]

    raise RuntimeError("Could not generate a random schedule with the current settings.")


def get_or_create_today_schedule(settings: dict[str, Any]) -> list[dt.time]:
    state = load_state(settings["state_file"])
    schedules = state.setdefault("schedules", {})
    key = today_key()

    if key not in schedules:
        schedules[key] = [post_time.strftime("%H:%M") for post_time in random_daily_times(settings)]
        save_state(settings["state_file"], state)

    return [dt.datetime.strptime(value, "%H:%M").time() for value in schedules[key]]


def schedule_today_posts(scheduler: BlockingScheduler, settings: dict[str, Any]) -> None:
    for job in scheduler.get_jobs():
        if job.id.startswith("meme-post-"):
            scheduler.remove_job(job.id)

    now = dt.datetime.now()
    post_times = get_or_create_today_schedule(settings)
    scheduled = 0

    for index, post_time in enumerate(post_times, start=1):
        run_at = dt.datetime.combine(now.date(), post_time)
        if run_at <= now:
            continue

        scheduler.add_job(
            post_one_meme,
            "date",
            id=f"meme-post-{today_key()}-{index}",
            run_date=run_at,
            args=[settings],
            max_instances=1,
        )
        scheduled += 1

    logging.info("Today's random schedule: %s", ", ".join(t.strftime("%H:%M") for t in post_times))
    logging.info("Scheduled %s remaining posts for today.", scheduled)


def schedule_random_daily_posts(settings: dict[str, Any]) -> None:
    scheduler = BlockingScheduler()
    schedule_today_posts(scheduler, settings)
    scheduler.add_job(
        schedule_today_posts,
        "cron",
        id="refresh-daily-random-schedule",
        hour=0,
        minute=1,
        args=[scheduler, settings],
        replace_existing=True,
    )
    scheduler.start()


def main() -> None:
    parser = argparse.ArgumentParser(description="Post daily memes to Twitter/X.")
    parser.add_argument("--once", action="store_true", help="Post one meme immediately and exit.")
    parser.add_argument("--show-schedule", action="store_true", help="Print today's random post schedule and exit.")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = load_settings()

    if args.once:
        post_one_meme(settings)
    elif args.show_schedule:
        print("\n".join(t.strftime("%H:%M") for t in get_or_create_today_schedule(settings)))
    else:
        schedule_random_daily_posts(settings)


if __name__ == "__main__":
    main()