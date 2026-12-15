package sample

import dev.openpush.OpenPush

fun notifyReview(endpoint: String, groupId: String, token: String?, screenshotBase64: String) =
    OpenPush.oneBotGroup(endpoint, groupId, token)
        .sendAsync("Login page", "Ready for review", screenshotBase64)

fun publishScreenshots(token: String, chatId: String, imageUrl: String) =
    OpenPush.telegram(token, chatId).sendRichAsync(
        OpenPush.Block.text("Before"),
        OpenPush.Block.image(imageUrl),
        OpenPush.Block.text("After")
    )
