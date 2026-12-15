# OpenPush

[English](README.md) · **简体中文**

**一套接口，把通知发到你选的渠道。**

OpenPush 是一个多渠道通知库。用统一的 Python API 或命令行，向 QQ、Telegram、飞书、邮箱等渠道发送文字和图片。各渠道的格式和限制由适配器处理，不支持的内容会明确报错。

[快速上手](#快速上手) · [渠道一览](#渠道一览) · [开发与发布](#开发与发布)

## 演示

<p align="center">
  <img src="media/demo-zh-CN.gif" width="768" alt="OpenPush 演示：手机收到 Kitestring 的待验收通知">
</p>

Kitestring 联动演示：Coding Agent 提交页面验收后，OpenPush 把截图推送到手机。[观看有声版（MP4）](https://github.com/user-attachments/assets/2e3e0b57-ec8e-4666-9463-1681134c630d)

## 快速上手

在仓库目录安装：

~~~bash
uv sync --locked
uv run openpush providers
~~~

只想在当前 Python 环境使用 OpenPush，可以运行 `python -m pip install .`，不要求安装 uv。

**用命令行发一条通知**

把 [`openpush.example.toml`](openpush.example.toml) 复制为 `openpush.toml`。示例里的 `env:...` 从环境变量读取；不要把真实 Token 提交到仓库。

~~~bash
uv run openpush send tg --title "OpenPush" --text "通知测试"
uv run openpush send tg --title "OpenPush" --text "查看本周简报" --image https://example.com/capture.png
~~~

**在 Python 里发送**

~~~python
import os

from openpush import Message, OpenPush

result = OpenPush().send(
    "telegram",
    Message(
        title="OpenPush",
        text="服务将于 20:00 进行维护",
        images=("https://example.com/capture.png",),
    ),
    token=os.environ["TELEGRAM_BOT_TOKEN"],
    chat_id=os.environ["TELEGRAM_CHAT_ID"],
)
print(result.state)  # accepted 表示平台已接受，不代表收件端已显示
~~~

## QQ 官机和 Telegram

### QQ 官方机器人

在配置里填应用 ID 和 Secret，再把 QQ 平台提供的 OpenID 填到 `target`。发给个人用 `target_type = "user"`，发到群里用 `"group"`。带图的消息会用 QQ 原生 Markdown 发送。

回复已有消息时，填 `message_id` 或 `event_id`。要主动发通知，先确认机器人有这个权限、对方也允许接收，再设 `allow_proactive = true`。

[QQ 消息收发](https://bot.q.qq.com/wiki/develop/api-v2/server-inter/message/overview.html) · [QQ Markdown](https://bot.q.qq.com/wiki/develop/api-v2/server-inter/message/type/markdown.html)

### Telegram

使用 BotFather 的 Token 和 `chat_id`。私聊需要先和机器人开始对话；群聊要把机器人加进群，并允许它发消息。普通图文会发成带说明的图片或相册；需要精确控制「文字 → 图片 → 文字」顺序时，用原生富文本接口：

~~~python
import os

from openpush.telegram import TelegramBot

TelegramBot(os.environ["TELEGRAM_BOT_TOKEN"]).send_rich(
    os.environ["TELEGRAM_CHAT_ID"],
    [
        ("text", "本周简报"),
        ("image", "https://example.com/capture.png"),
        ("text", "统计周期：本周一至周日"),
    ],
)
~~~

[Telegram 富文本 API](https://core.telegram.org/bots/api#sendrichmessage)

## 渠道一览

OpenPush 兼容 OnePush 1.11.0 的 18 个渠道，另加 QQ 官机。可以复用已有的 provider 参数。

| 能力 | 渠道 |
| --- | --- |
| 文字与图片同发 | QQ 官机、Telegram、Discord、OneBotV11、飞书、钉钉、Bark、ntfy、Gotify、PushDeer、Server 酱、Server 酱 Turbo、SMTP |
| 有条件支持图文 | PushPlus（微信）、WPUSH（微信或邮件）、企业微信群（单图卡片，需跳转链接）、企业微信应用（图文文章，需封面素材 ID） |
| 统一接口仅发文字 | Qmsg、通用 Custom Webhook |

图片可以传 Base64 字符串、`data:image/...;base64,...`，也可以用 `--image-file capture.png` 直接读取本地文件。Telegram、Discord、OneBot、SMTP 和 QQ 官机支持本地图片。QQ 官机每条可带一张 Base64 图片和纯文字；Markdown 行内图仍需 HTTPS 链接。其他渠道继续用 HTTPS 图片链接；飞书用已上传的 `feishu:img_...`，Bark 显示单图预览。

发送默认有超时，不自动重发，不降级 TLS。图片不支持时不会偷偷改成纯文字发送。

## 开发与发布

需要 Python 3.11 或更高版本。改动依赖后，运行 `uv lock` 并提交锁文件。CI 用同一份锁文件验证 Python 3.11、3.12、3.14。

~~~bash
uv sync --locked
uv run --locked python -m unittest discover -s tests -v
uv build
uv run --locked twine check --strict dist/*
~~~

自动测试用模拟响应，不会给真实账号发消息。应用权限、限频和各客户端的实际渲染，请用自己的测试账号确认。

## 许可证和致谢

[MIT](LICENSE)。项目参考了 [OnePush](https://github.com/y1ndan/onepush)，兼容渠道也复用了它的发送实现。
