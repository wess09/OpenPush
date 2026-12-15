package sample;

import dev.openpush.OpenPush;
import java.util.concurrent.CompletableFuture;

public final class Notify {
    public static CompletableFuture<OpenPush.Delivery> review(
            String endpoint, String groupId, String token, String screenshotBase64) {
        OpenPush client = OpenPush.oneBotGroup(endpoint, groupId, token);
        return client.sendAsync("Login page", "Ready for review", screenshotBase64);
    }

    public static CompletableFuture<OpenPush.Delivery> reply(
            String appId, String appSecret, String openId, String messageId, String screenshotBase64) {
        OpenPush qq = OpenPush.qqBot(appId, appSecret, openId, "user", false, messageId);
        return qq.sendAsync("Review", "Ready", screenshotBase64);
    }
}
