# OpenPush for Node.js

[简体中文](README.zh-CN.md)

From your application directory, install the SDK from a local checkout. Requires Node.js 20 or later.

~~~sh
npm install --install-links /path/to/OpenPush/js
~~~

~~~js
import { send } from 'openpush';
import { readFile } from 'node:fs/promises';

const chat = {
  provider: 'onebotv11',
  endpoint: process.env.ONEBOT_ENDPOINT,
  groupId: process.env.ONEBOT_GROUP_ID,
  accessToken: process.env.ONEBOT_TOKEN,
};

const receipt = await send(chat, {
  title: 'Ready for review',
  text: 'The dashboard is ready.',
  images: [await readFile('preview.png', 'base64')],
});
console.log(receipt.messageId);
~~~

Use `userId` instead of `groupId` for a private chat. CommonJS: `const { send } = require('openpush')`. Supply a `title` or `text`; optional `images` follow the text in order. A receipt with `state: 'accepted'` means the provider accepted the request. Only some providers return a `messageId`. Check before retrying an unconfirmed delivery.

## Channels

`providers()` lists all 19 channels. Python-style option names such as `chat_id` also work. See [index.d.ts](index.d.ts) for the full types.

| Provider | Common settings | Images and restrictions |
| --- | --- | --- |
| `onebotv11` | endpoint, groupId or userId | Base64, HTTPS; HTTP(S) or forward WS(S) |
| `qqbot` | appId, appSecret, target | One Base64 image with plain text, or Markdown with HTTPS images |
| `telegram` | token, chatId | Base64, HTTPS; photo or album of up to 10 |
| `discord` | webhook | Base64, HTTPS; up to 10 embeds |
| `smtp` | host, user, password, to | Base64 as inline MIME, or HTTPS links |
| `lark` | webhook | Uploaded image keys: feishu:img_… |
| `dingtalk` | token | HTTPS in Markdown; optional secret |
| `bark` | deviceKey | One HTTPS attachment |
| `ntfy` | url, topic | HTTPS in Markdown |
| `gotify` | url, token | HTTPS in Markdown |
| `pushdeer` | pushkey | HTTPS in Markdown |
| `serverchan` | sckey | HTTPS in Markdown |
| `serverchanturbo` | sctkey | HTTPS in Markdown |
| `pushplus` | token | HTTPS on the wechat channel |
| `wpush` | apikey | HTTPS on wechat or mail |
| `wechatworkbot` | key | One HTTPS cover plus a link |
| `wechatworkapp` | corpid, corpsecret, agentid, touser | HTTPS; an article also requires a cover mediaId |
| `qmsg` | key | Text only |
| `custom` | url | Text only; JSON, form or GET |

- Base64-capable channels also accept a data URI or Uint8Array. Each decoded PNG, JPEG, GIF or WebP may be up to 10 MiB, 25 MiB total. Image URLs go to the provider, never through a local download.
- QQ Bot uses OpenIDs. Set `targetType: 'group'` for a group. Reply with `messageId` or `eventId`, or set `allowProactive: true` only if the bot has permission.
- To put text on both sides of a Telegram image, import `sendRich` from `openpush` and pass a Telegram configuration: `sendRich(chat, [{ text: 'Before' }, { image: httpsUrl }, { text: 'After' }])`.
- Bark supports one HTTPS preview. Legacy encryption options are rejected rather than sent as plaintext. WeCom apps require an explicit recipient; this SDK does not default to a broadcast.
- Keep tokens and endpoints in trusted configuration, not browser code. Outside loopback use HTTPS, WSS or encrypted SMTP. SMTP defaults to port 465, with STARTTLS on 587.
- From the repository's `js` directory run `npm ci --ignore-scripts` and `npm test`. The suite uses local fixtures only. WebSocket and SMTP use `ws` and `nodemailer` respectively.
