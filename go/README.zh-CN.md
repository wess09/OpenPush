# OpenPush · Go 版

[English](README.md)

Go 1.20 及以上。除 OneBot 正向 WebSocket 使用 Gorilla WebSocket 外，其余发送逻辑只依赖 Go 标准库，无需 cgo。

在能访问此仓库的 Go 项目中执行：

```sh
go get github.com/wess09/OpenPush/go@main
```

使用本地源码时，先运行 `go mod edit -replace github.com/wess09/OpenPush/go=/path/to/OpenPush/go`，再运行 `go get github.com/wess09/OpenPush/go`。

## 示例

```go
import openpush "github.com/wess09/OpenPush/go"

client, err := openpush.NewClient("telegram", openpush.Options{
    "token": token, "chat_id": chatID,
})
if err != nil { return err }
receipt, err := client.Send(openpush.Message{
    Title: "请验收",
    Text: "这是更新后的页面。",
    Images: []string{pngBase64},
})
if err != nil { return err }
fmt.Println(receipt.Provider, receipt.State, receipt.MessageID)
```

`openpush.Providers()` 列出 19 个渠道。配置键与 Python 版一致。例如官方 QQ 机器人使用 `qqbot`，填写 `app_id`、`app_secret`、`target`（机器人专用 OpenID，非 QQ 号）和 `target_type`（`user` 或 `group`）。回复时二选一提供真实的 `message_id` 或 `event_id`；获准主动推送时显式设置 `allow_proactive: true`。复用客户端可缓存令牌。

| 图片形式 | 渠道 |
| --- | --- |
| Base64 或 HTTPS 图片 | `telegram`、`qqbot`、`onebotv11`、`discord`、`smtp` |
| HTTPS 图片 | `bark`、`dingtalk`、`gotify`、`ntfy`、`pushdeer`、`serverchan`、`serverchanturbo` |
| 已上传的图片键 | `lark`，输入 `feishu:img_…` |
| 有条件支持 | `pushplus`（微信）、`wpush`（微信或邮件）、`wechatworkbot`（一张封面及 HTTPS `link`）、`wechatworkapp`（需 `media_id`、`touser`） |
| 纯文本 | `qmsg`、`custom` |

标题或正文至少填一项。二进制图片支持标准 Base64、匹配类型的 data URI 和 `base64://`。校验 PNG、JPEG、GIF、WebP 文件头，单张不超过 10 MiB，总计不超过 25 MiB。平台可能有更严格限制。官方 QQ 的 Base64 仅支持单图加纯文本；Telegram 支持图注、最多十张的相册和 `Telegram.SendRich` 有序内容块。Bark 限一张图片链接，不支持的加密选项会直接报错。

## 类型化客户端

```go
destination := openpush.OneBotV11{Endpoint: endpoint, GroupID: groupID, AccessToken: token}
receipt, err := destination.SendContext(ctx, openpush.Message{Text: "你好"})
```

`OneBotV11`、`Telegram`、`QQBot` 均提供 `Send` 和 `SendContext`。OneBot 私聊用 `UserID` 替换 `GroupID`，ID 均使用十进制字符串。只使用受信地址；HTTP 和正向 WS 仅允许本机回环，其余地址用 HTTPS/WSS。SMTP 支持隐式 TLS 和 STARTTLS；只有本地测试可显式关闭 TLS。

回执只说明服务端已接受，有些渠道不返回消息 ID。发送结果不明时请先确认，避免重复推送。通用客户端可用 `errors.Is` 区分 `ErrConfig`、`ErrUnsupported` 和 `ErrUnconfirmed`。发送不自动重试或跟随重定向。

在本目录运行 `go test -count=1 ./...`、`go vet ./...` 和 `go run ./example`。完整仓库的共用测试数据位于 `tests/fixtures/provider-contract.json`。测试只使用模拟传输和回环服务，不连接真实推送账号。
