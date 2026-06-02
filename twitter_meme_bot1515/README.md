# Twitter Meme Bot

Python bot that fetches memes from a free meme API and posts up to 15 memes per day to Twitter/X.

## Setup

1. Create a Twitter/X developer app with write permissions.
2. Copy `.env.example` to `.env`.
3. Fill in your keys.
4. Install dependencies:

```bash
pip install -r requirements.txt
```

## Test one post

```bash
python bot.py --once
```

## Run the daily bot

```bash
python bot.py
```

By default it posts 15 memes at random times between 8:00 and 23:00 local machine time. Every day gets a new random schedule. It stores `bot_state.json` locally to track the daily count, remember the current day's schedule, and avoid quick reposts.

You can change the schedule window in `.env`:

```env
MEMES_PER_DAY=15
POST_START_HOUR=8
POST_END_HOUR=23
MIN_MINUTES_BETWEEN_POSTS=20
```

## Notes

- The meme source defaults to `https://meme-api.com/gimme`.
- The bot skips NSFW, spoiler, video, and unsupported media posts.
- Twitter/X API access levels and pricing can change, so confirm your app has permission to create tweets and upload media.
