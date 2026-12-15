# OpenPush for Kotlin and Java

[简体中文](README.zh-CN.md)

The JVM and Android libraries use the [same Kotlin source](src/main/kotlin/dev/openpush).
Call them directly from [Kotlin](examples/Notify.kt) or [Java](examples/Notify.java).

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

Use `sendAsync` on Android. It returns a `CompletableFuture`; completion
handlers may run on worker threads. Blocking `send` throws `IOException` on
failure, including `UnsupportedContent` for an incompatible image format.
A receipt means the provider accepted the request. The message ID is empty
when the service does not supply one. Check delivery before retrying.

## Channels

`OpenPush.providers()` lists the 19 built-ins. `OpenPush.forProvider(name, settings)`
takes a map with snake_case or camelCase keys. Supply credentials at runtime.
Do not embed production tokens or app secrets in distributed apps.

| Provider | Settings | Images |
| --- | --- | --- |
| `onebotv11` | `endpoint`, either `group_id` or `user_id`, optional `access_token` | HTTPS, Base64 |
| `telegram` | `token`, `chat_id` | HTTPS, Base64; 1 photo or 2–10 photos per album |
| `qqbot` | `app_id`, `app_secret`, `target` OpenID, reply context below | HTTPS Markdown, or 1 Base64 image with plain text |
| `discord` | `webhook` | HTTPS, Base64; up to 10 |
| `smtp` | `host`, `user`, `password`, optional `From`, `To` | HTTPS, inline Base64 |
| `lark` | `webhook`, optional `keyword`, `sign` | Uploaded `feishu:img_…` keys only |
| `bark` | `device_key` | 1 HTTPS image |
| `dingtalk` | `token`, optional `secret` | HTTPS |
| `gotify` | `url`, `token` | HTTPS |
| `ntfy` | `url`, `topic` | HTTPS |
| `pushdeer` | `pushkey` | HTTPS |
| `pushplus` | `token` | HTTPS on the WeChat channel |
| `serverchan` | `sckey` | HTTPS |
| `serverchanturbo` | `sctkey` | HTTPS |
| `wechatworkapp` | `corpid`, `corpsecret`, `agentid` | HTTPS with `touser` and `media_id` |
| `wechatworkbot` | `key` | 1 HTTPS cover with `link` |
| `wpush` | `apikey` | HTTPS on `wechat` or `mail` |
| `qmsg` | `key` | Text only |
| `custom` | `url`, optional `method`, `headers`, `data`, `datatype` | Text only |

- Pass PNG, JPEG, GIF or WebP after the title and text, as raw Base64,
  `base64://…` or a data URI. Limits: 10 MiB decoded per image and 25 MiB
  combined. Each platform can impose stricter quotas.
- OneBot accepts HTTPS and forward WSS; plaintext HTTP/WS is loopback-only
  and subject to Android network policy. WebSocket payloads are capped at
  16 MiB including encoding. Only replies matching the action's echo are used.
- QQ uses `target_type` of `user` or `group`. Supply one `message_id` or
  `event_id` for a reply. Proactive delivery requires `allow_proactive=true`
  and the bot's platform permission.
- Telegram's ordinary `send` captions the first photo. `sendRich` uses one
  [sendRichMessage](https://core.telegram.org/bots/api#sendrichmessage)
  call for ordered plain paragraphs and HTTPS photos. The bot must support
  that API. Custom Telegram hosts are text-only.
- SMTP uses implicit TLS on 465 or STARTTLS on 587 with AUTH PLAIN or LOGIN.
  Use a single mailbox per address. Only local test servers may opt into
  plaintext with `ssl=false, starttls=false, allow_insecure=true`.
  Encrypted Bark requests are rejected rather than delivered unencrypted.
  Lark accepts an unsigned text webhook without legacy placeholder keys.

## JVM

Run `mvn install` here with JDK 17+ and Maven 3.9+. Add the installed package
to your app. Maven resolves Kotlin, JSON and OkHttp transitively.

```xml
<dependency>
  <groupId>io.github.wess09</groupId>
  <artifactId>openpush</artifactId>
  <version>0.1.0-SNAPSHOT</version>
</dependency>
```

## Android 8.0+ (API 26)

Build with JDK 17+, Gradle 8.12.1, Android SDK 35 and Build Tools 35.0.0:
`gradle -p android assembleRelease`. Copy the AAR from `android/build/outputs/aar/`
into `app/libs/`. Use it **instead** of the JVM package.

```kotlin
dependencies {
    implementation(files("libs/openpush-android-release.aar"))
    implementation("org.jetbrains.kotlin:kotlin-stdlib:2.1.21")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
}
```

A local AAR carries no dependency metadata. Android supplies JSON, the AAR
declares `INTERNET`, and OkHttp provides the OneBot WebSocket transport.
Use TLS instead of enabling global cleartext traffic.

## Checks

After `mvn install`, run `mvn -f tests/pom.xml verify` in this directory.
The tests compile both examples against the installed library, intercept
HTTP in memory and exercise SMTP and WSS on loopback with a temporary
test certificate. They use the repository's [shared fixtures](../tests/fixtures)
and require no accounts.
