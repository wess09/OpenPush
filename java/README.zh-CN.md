# OpenPush 的 Kotlin 与 Java SDK

[English](README.md)

JVM 和 Android 共用[一套 Kotlin 实现](src/main/kotlin/dev/openpush)。
[Java](examples/Notify.java) 和 [Kotlin](examples/Notify.kt) 都能直接调用。

```kotlin
import dev.openpush.OpenPush

val chat = OpenPush.oneBotGroup(endpoint, groupId, token)
chat.sendAsync("Design review", "Updated page", screenshotBase64)
    .thenAccept { println(it.messageId) }

val telegram = OpenPush.telegram(botToken, chatId)
telegram.sendRichAsync(
    OpenPush.Block.text("Before"),
    OpenPush.Block.image(imageUrl),
    OpenPush.Block.text("After")
)
```

```java
import dev.openpush.OpenPush;
import java.util.Collections;

OpenPush dm = OpenPush.oneBotPrivate(endpoint, userId, token);
dm.sendAsync("Ready for review")
    .thenAccept(receipt -> System.out.println(receipt.messageId()));

OpenPush channel = OpenPush.forProvider("discord", Collections.singletonMap("webhook", webhook));
channel.sendAsync("Design review", "Updated page", screenshotBase64);
```

Android 建议用 `sendAsync`，返回 `CompletableFuture`。完成回调可能运行在后台线程。
同步方法 `send` 失败时抛出 `IOException`，不支持的图片形式会抛出子类
`UnsupportedContent`。回执表示平台已受理，不代表用户已读。没有消息 ID 的渠道返回空字符串。
若没收到明确回执，先检查实际送达情况再决定是否重发。

## 渠道

`OpenPush.providers()` 列出 19 个内置渠道。通过 `OpenPush.forProvider(name, settings)`
传入配置，键名可用 snake_case 或 camelCase。请在运行时传入凭据，不要把生产 Token 或密钥写进安装包。

| 渠道 | 配置 | 图片 |
| --- | --- | --- |
| `onebotv11` | `endpoint`, `group_id` 或 `user_id`, 可选 `access_token` | HTTPS, Base64 |
| `telegram` | `token`, `chat_id` | HTTPS, Base64; 单张或 2–10 张相册 |
| `qqbot` | `app_id`, `app_secret`, `target` OpenID, 回复参数见下文 | HTTPS Markdown，或单张 Base64 配纯文本 |
| `discord` | `webhook` | HTTPS, Base64; 最多 10 张 |
| `smtp` | `host`, `user`, `password`, 可选 `From`, `To` | HTTPS, 内嵌 Base64 |
| `lark` | `webhook`, 可选 `keyword`, `sign` | 仅接受已上传的 `feishu:img_…` |
| `bark` | `device_key` | 一张 HTTPS 图片 |
| `dingtalk` | `token`, 可选 `secret` | HTTPS |
| `gotify` | `url`, `token` | HTTPS |
| `ntfy` | `url`, `topic` | HTTPS |
| `pushdeer` | `pushkey` | HTTPS |
| `pushplus` | `token` | 仅微信渠道支持 HTTPS |
| `serverchan` | `sckey` | HTTPS |
| `serverchanturbo` | `sctkey` | HTTPS |
| `wechatworkapp` | `corpid`, `corpsecret`, `agentid` | HTTPS，需 `touser` 和 `media_id` |
| `wechatworkbot` | `key` | 一张 HTTPS 封面，需 `link` |
| `wpush` | `apikey` | `wechat` 或 `mail` 支持 HTTPS |
| `qmsg` | `key` | 仅文本 |
| `custom` | `url`, 可选 `method`, `headers`, `data`, `datatype` | 仅文本 |

- 标题和正文后可按顺序传入 PNG、JPEG、GIF 或 WebP 图片，格式可选原始 Base64、`base64://…`
  或 data URI。解码后单张不超过 10 MiB，合计不超过 25 MiB。平台还可能有更低的限制。
- OneBot 支持 HTTPS 和正向 WSS。明文 HTTP/WS 仅限回环地址，仍需遵循 Android 网络策略。
  WebSocket 单次消息编码后上限 16 MiB，只处理对应发送操作的回执。
- QQ 的 `target_type` 可取 `user` 或 `group`。回复时填 `message_id` 或 `event_id`，二选一。
  主动发送需显式设置 `allow_proactive=true`，且机器人须有相应权限。
- Telegram 的普通相册把说明放在第一张图。若需“文字→图片→文字”，用 `sendRich`
  或 `sendRichAsync`，一次调用
  [sendRichMessage](https://core.telegram.org/bots/api#sendrichmessage)。
  仅接受纯文本段落和 HTTPS 图片，要求平台支持此接口。自定义 Telegram 主机仅支持文本。
- SMTP 默认 465 隐式 TLS，587 使用 STARTTLS，支持 AUTH PLAIN 和 LOGIN。
  发件人、收件人各填一个邮箱。只有本机测试才允许显式设置
  `ssl=false, starttls=false, allow_insecure=true` 后用明文连接。
  Bark 不支持加密请求，检测到会拒发。未启用签名和关键词的飞书机器人可省略对应参数。

## JVM

在当前目录用 JDK 17+ 和 Maven 3.9+ 执行 `mvn install`，再引入本地安装的包。
Maven 会自动解析 Kotlin、JSON 和 OkHttp。

```xml
<dependency>
  <groupId>io.github.wess09</groupId>
  <artifactId>openpush</artifactId>
  <version>0.1.0-SNAPSHOT</version>
</dependency>
```

## Android 8.0+ (API 26)

使用 JDK 17+、Gradle 8.12.1、Android SDK 35 和 Build Tools 35.0.0，
执行 `gradle -p android assembleRelease`。把 `android/build/outputs/aar/` 中的 AAR
复制到应用的 `app/libs/`。使用 AAR 时无需再引入桌面 JVM 包。

```kotlin
dependencies {
    implementation(files("libs/openpush-android-release.aar"))
    implementation("org.jetbrains.kotlin:kotlin-stdlib:2.1.21")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
}
```

本地 AAR 不含依赖元数据。JSON 由 Android 系统提供，AAR 声明了 `INTERNET` 权限。
OkHttp 用于 OneBot WebSocket。优先使用 TLS，无需在应用中全局放开明文流量。

## 验证

`mvn install` 后，在此目录执行 `mvn -f tests/pom.xml verify`。测试会针对安装后的包编译
Java 和 Kotlin 示例，用内存模拟 HTTP，并使用临时测试证书在回环地址验证 SMTP 和 WSS。
[共享测试数据](../tests/fixtures) 随仓库提供，无需真实账号。
