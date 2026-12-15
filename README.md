# OpenPush

**English** · [简体中文](README.zh-CN.md)

Send notifications through 19 channels, including QQ, Telegram, Discord and email. Add images where the destination supports them.

Use [Python or the CLI](#quick-start), [Node.js / TypeScript](js/README.md), [Go](go/README.md) or [Kotlin / Java / Android](java/README.md). Each SDK connects directly to the provider.

[Quick start](#quick-start) · [Channels](#channels) · [Development](#development-and-publishing)

## Demo

<p align="center">
  <img src="media/demo-en.gif" width="768" alt="OpenPush demo: Kitestring review notification">
</p>

Kitestring integration concept: a coding agent submits a page for review and OpenPush sends the screenshot to your phone. [Watch with sound (MP4)](https://github.com/user-attachments/assets/ffe6dde8-d32e-4d9d-ab71-81cdff552594)

## Quick start

For the Python SDK and CLI, run these commands from the repository directory:

~~~bash
uv sync --locked
uv run openpush providers
~~~

To install into an existing Python environment, run `python -m pip install .` instead. OpenPush requires Python 3.11 or later.

Copy [`openpush.example.toml`](openpush.example.toml) to `openpush.toml` and set the environment variables named in your profile. Values starting with `env:` are read at runtime, so there's no need to put tokens in the config file.

~~~bash
uv run openpush send tg --title "Weekly update" --text "The latest report is ready."
uv run openpush send tg --title "Weekly update" --text "Here's the summary." --image https://example.com/summary.png
~~~

Or send directly from Python:

~~~python
import os

from openpush import Message, OpenPush

result = OpenPush().send(
    "telegram",
    Message(
        title="Weekly update",
        text="Here's the summary.",
        images=("https://example.com/summary.png",),
    ),
    token=os.environ["TELEGRAM_BOT_TOKEN"],
    chat_id=os.environ["TELEGRAM_CHAT_ID"],
)
print(result.state)  # accepted means the service took the request
~~~

## QQ Bot

Set the QQ application's ID and secret. Use the user or group OpenID provided by QQ for `target`, and set `target_type` to `"user"` or `"group"`. HTTPS images use QQ Markdown. A single Base64 image goes through the media upload API.

To reply to an existing event, pass its `message_id` or `event_id`. Set `allow_proactive = true` only after confirming your bot is allowed to send proactively and the recipient accepts those messages.

[QQ messaging guide](https://bot.q.qq.com/wiki/develop/api-v2/server-inter/message/overview.html) · [QQ Markdown](https://bot.q.qq.com/wiki/develop/api-v2/server-inter/message/type/markdown.html)

## Telegram

Get a token from BotFather and use the target `chat_id`. For a private chat, start a conversation with the bot first. For a group, add the bot and give it permission to send messages. Images are sent with a caption or as an album. To put text on both sides of an image, use Telegram's native rich-message API:

~~~python
import os

from openpush.telegram import TelegramBot

TelegramBot(os.environ["TELEGRAM_BOT_TOKEN"]).send_rich(
    os.environ["TELEGRAM_CHAT_ID"],
    [
        ("text", "Weekly summary"),
        ("image", "https://example.com/summary.png"),
        ("text", "Reporting period: Monday through Sunday."),
    ],
)
~~~

[Telegram Bot API](https://core.telegram.org/bots/api#sendrichmessage)

## Channels

OpenPush covers the 18 providers in OnePush 1.11.0 and adds QQ Bot. The Python SDK accepts existing OnePush parameters. See the other SDKs for their configuration and image limits.

| Content | Destinations |
| --- | --- |
| Text and images | QQ Bot, Telegram, Discord, OneBotV11, Feishu / Lark, DingTalk, Bark, ntfy, Gotify, PushDeer, ServerChan, ServerChan Turbo, SMTP |
| Text and images, with restrictions | PushPlus (WeChat); WPUSH (WeChat or email); WeCom group bot (one image in a card with a link); WeCom app (article with a cover media ID) |
| Text only through the unified API | Qmsg, Custom webhook |

Pass a raw Base64 string, a `data:image/...;base64,...` value, or use `--image-file capture.png` to read a local image. Telegram, Discord, OneBot, SMTP, and QQ Bot accept Base64 images. QQ Bot accepts one such image with plain text; inline Markdown still needs HTTPS URLs. For the other providers, use an accessible HTTPS image URL or, for Feishu, an uploaded `feishu:img_...` key. Bark shows a one-image notification preview.

If an image isn't supported, OpenPush returns an error rather than dropping it. Requests have timeouts and aren't retried automatically.

## Development and publishing

Update the lockfile with `uv lock` when changing dependencies. CI tests Python 3.11, 3.12, and 3.14 against the same lockfile.

~~~bash
uv sync --locked
uv run --locked python -m unittest discover -s tests -v
uv build
uv run --locked twine check --strict dist/*
~~~

Tests use mock responses and loopback services to check request formats, image order and delivery receipts. They don't verify account permissions, rate limits or client rendering.

## License and credits

[MIT](LICENSE). Inspired by [OnePush](https://github.com/y1ndan/onepush), which the Python SDK uses for some channels.
