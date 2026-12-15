# OpenPush · Node.js

[English](README.md)

在应用目录里安装，要求 Node.js 20 或以上版本。把路径换成本地仓库的位置。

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
  title: '请确认',
  text: '看板页面已完成。',
  images: [await readFile('preview.png', 'base64')],
});
console.log(receipt.messageId);
~~~

私聊把 `groupId` 换成 `userId`。CommonJS 用 `const { send } = require('openpush')`。传入 `title` 或 `text`，可选 `images` 按数组顺序跟在正文后。回执的 `state: 'accepted'` 表示渠道已接收请求，仅部分渠道返回 `messageId`。超时后先确认再重发。

## 渠道

`providers()` 列出 19 个渠道。配置字段也可以沿用 Python 的下划线写法，例如 `chat_id`。完整类型见 [index.d.ts](index.d.ts)。

| 渠道 | 常用配置 | 图片格式与限制 |
| --- | --- | --- |
| `onebotv11` | endpoint, groupId 或 userId | Base64、HTTPS；HTTP(S) 或正向 WS(S) |
| `qqbot` | appId, appSecret, target | 单张 Base64 配纯文本，或 Markdown 配 HTTPS 图片 |
| `telegram` | token, chatId | Base64、HTTPS；单图或最多 10 张的相册 |
| `discord` | webhook | Base64、HTTPS；最多 10 张 |
| `smtp` | host, user, password, to | Base64 内嵌图片或 HTTPS 链接 |
| `lark` | webhook | 飞书已上传图片的 feishu:img_… 键 |
| `dingtalk` | token | HTTPS，Markdown；可选 secret 签名 |
| `bark` | deviceKey | 单张 HTTPS 附件 |
| `ntfy` | url, topic | HTTPS，Markdown |
| `gotify` | url, token | HTTPS，Markdown |
| `pushdeer` | pushkey | HTTPS，Markdown |
| `serverchan` | sckey | HTTPS，Markdown |
| `serverchanturbo` | sctkey | HTTPS，Markdown |
| `pushplus` | token | HTTPS，仅 wechat 渠道 |
| `wpush` | apikey | HTTPS，仅 wechat 或 mail |
| `wechatworkbot` | key | 单张 HTTPS 封面，另需 link |
| `wechatworkapp` | corpid, corpsecret, agentid, touser | HTTPS；图文还需封面 mediaId |
| `qmsg` | key | 仅文字 |
| `custom` | url | 仅文字；JSON、表单或 GET |

- 支持 Base64 的渠道也可用 data URI 或 Uint8Array。PNG、JPEG、GIF、WebP 解码后单张最多 10 MiB，合计最多 25 MiB。网址原样交给渠道，不会在本地下载。
- QQ 官方机器人使用 OpenID；群聊设 `targetType: 'group'`。回复时传 `messageId` 或 `eventId`。只有确认已获主动推送权限才设 `allowProactive: true`。
- Telegram 在图片前后都可放文字：`sendRich(chat, [{ text: '之前' }, { image: httpsUrl }, { text: '之后' }])`，从 `openpush` 导入 `sendRich`，使用 Telegram 配置。
- Bark 仅支持单张 HTTPS 预览；收到旧版加密参数时会报错，不会降级成明文。企业微信应用需显式指定接收人，不默认群发。
- 从可信配置读取地址和令牌，不要放在浏览器代码里。本机回环以外使用 HTTPS、WSS 或加密 SMTP。SMTP 默认端口 465，587 使用 STARTTLS。
- 在仓库的 `js` 目录运行 `npm ci --ignore-scripts` 和 `npm test`。测试只使用模拟接口和本机回环。WebSocket 与 SMTP 分别使用 `ws` 和 `nodemailer`。
