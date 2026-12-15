# OpenPush for Go

[简体中文](README.zh-CN.md)

Use Go 1.20+ to send a notification directly from your application. The SDK uses Go's standard library plus Gorilla WebSocket for OneBot. It does not require cgo.

From an existing Go module with access to this repository:

```sh
go get github.com/wess09/OpenPush/go@main
```

For a local checkout, first run `go mod edit -replace github.com/wess09/OpenPush/go=/path/to/OpenPush/go` and use `go get github.com/wess09/OpenPush/go` instead.

## One API, 19 providers

```go
import openpush "github.com/wess09/OpenPush/go"

client, err := openpush.NewClient("telegram", openpush.Options{
    "token": token, "chat_id": chatID,
})
if err != nil { return err }
receipt, err := client.Send(openpush.Message{
    Title: "Ready for review",
    Text: "Here is the updated page.",
    Images: []string{pngBase64},
})
if err != nil { return err }
fmt.Println(receipt.Provider, receipt.State, receipt.MessageID)
```

`openpush.Providers()` returns the canonical names. Settings follow the Python SDK's snake_case keys. For example, configure `qqbot` with `app_id`, `app_secret`, `target` (a bot OpenID), and `target_type` of `user` or `group`. Pass a real `message_id` or `event_id` for a reply. For authorized proactive sends, set `allow_proactive: true` explicitly. Reuse a client to reuse the token.

| Content | Provider names |
| --- | --- |
| Base64 or HTTPS images | `telegram`, `qqbot`, `onebotv11`, `discord`, `smtp` |
| HTTPS images | `bark`, `dingtalk`, `gotify`, `ntfy`, `pushdeer`, `serverchan`, `serverchanturbo` |
| Uploaded image keys | `lark` (use `feishu:img_…`) |
| Conditional images | `pushplus` (WeChat), `wpush` (WeChat/mail), `wechatworkbot` (one cover + HTTPS `link`), `wechatworkapp` (requires `media_id` and `touser`) |
| Text only | `qmsg`, `custom` |

Each notification requires a title or body. Binary images may be plain Base64, a matching data URI or `base64://`. PNG, JPEG, GIF and WebP signatures are checked (10 MiB per image, 25 MiB total); providers may impose stricter limits. QQ accepts one Base64 image with plain text. Telegram supports captions, albums of up to 10 photos and explicit ordered blocks via `Telegram.SendRich`. Bark accepts one URL; encrypted Bark options are rejected, not downgraded.

## Typed clients

```go
destination := openpush.OneBotV11{Endpoint: endpoint, GroupID: groupID, AccessToken: token}
receipt, err := destination.SendContext(ctx, openpush.Message{Text: "Hello"})
```

`OneBotV11`, `Telegram` and `QQBot` each expose `Send` and `SendContext`. Use a decimal `UserID` instead of `GroupID` for private OneBot messages. Use trusted endpoints; HTTP and forward WS require loopback, otherwise use HTTPS/WSS. SMTP supports implicit TLS and STARTTLS. Only loopback tests may explicitly disable TLS.

A receipt is an acknowledgement, not proof of delivery to the recipient. Some APIs return no message ID. Check an uncertain delivery before trying again. `errors.Is` identifies `ErrConfig`, `ErrUnsupported`, and `ErrUnconfirmed` from the generic client. Adapters never retry automatically or follow redirects.

Run `go test -count=1 ./...`, `go vet ./...` and `go run ./example` in this folder. The full checkout includes shared fixtures in `tests/fixtures/provider-contract.json`. Tests use mock transports and loopback servers, not live provider accounts.
