package dev.openpush

import java.io.IOException
import java.util.Base64
import java.util.Locale
import java.util.concurrent.CompletableFuture
import java.util.concurrent.CompletionException

/** Reusable outbound channel for Kotlin, Java and Android. */
class OpenPush private constructor(private val provider: String, private val sender: Sender) {
    companion object {
        /** Use Python-style snake_case or Kotlin-style camelCase option names. */
        @JvmStatic
        fun forProvider(name: String, settings: Map<String, *>): OpenPush {
            val canonical = when (val key = name.trim().lowercase(Locale.ROOT)) {
                "qq", "qq_official" -> "qqbot"
                "onebot-v11", "onebot_v11", "gocqhttp" -> "onebotv11"
                "feishu" -> "lark"
                else -> key
            }
            val options = Options(settings)
            val sender = try {
                when (canonical) {
                    "onebotv11" -> OneBot(options)
                    "telegram" -> Telegram(options)
                    "smtp" -> Smtp(options)
                    "qqbot" -> QQBot(options)
                    in httpProviders -> HttpChannels(canonical, options)
                    else -> throw IllegalArgumentException()
                }
            } catch (_: Exception) {
                throw IllegalArgumentException("Unknown provider or invalid configuration")
            }
            return OpenPush(canonical, sender)
        }

        @JvmStatic
        fun providers(): Set<String> = setOf("onebotv11", "telegram", "qqbot", "smtp") + httpProviders

        @JvmStatic
        @JvmOverloads
        fun oneBotGroup(endpoint: String?, groupId: String?, token: String? = null): OpenPush =
            forProvider("onebotv11", mapOf("endpoint" to endpoint, "group_id" to groupId, "access_token" to token))

        @JvmStatic
        @JvmOverloads
        fun oneBotPrivate(endpoint: String?, userId: String?, token: String? = null): OpenPush =
            forProvider("onebotv11", mapOf("endpoint" to endpoint, "user_id" to userId, "access_token" to token))

        @JvmStatic
        @JvmOverloads
        fun telegram(token: String, chatId: String, markdown: Boolean = false): OpenPush =
            forProvider("telegram", mapOf("token" to token, "chat_id" to chatId, "markdown" to markdown))

        @JvmStatic
        @JvmOverloads
        fun qqBot(
            appId: String, appSecret: String, target: String, targetType: String = "user",
            allowProactive: Boolean = false, messageId: String? = null,
            eventId: String? = null, markdown: Boolean = false,
        ): OpenPush = forProvider("qqbot", mapOf(
            "app_id" to appId, "app_secret" to appSecret, "target" to target, "target_type" to targetType,
            "allow_proactive" to allowProactive, "message_id" to messageId, "event_id" to eventId, "markdown" to markdown,
        ))
    }

    /** An empty messageId means the provider acknowledged the send without an ID. */
    class Delivery internal constructor(val provider: String, val messageId: String) {
        val state: String get() = "accepted"
        fun messageId(): String = messageId
        fun provider(): String = provider
        fun state(): String = state
    }

    /** Ordered, plain Telegram paragraphs and HTTPS photos. */
    class Block private constructor(internal val value: String, internal val photo: Boolean) {
        companion object {
            @JvmStatic fun text(value: String): Block {
                require(value.isNotBlank() && Charsets.UTF_8.newEncoder().canEncode(value))
                return Block(value, false)
            }

            @JvmStatic fun image(url: String): Block {
                try {
                    checkUrl(url, local = false, fragment = true)
                } catch (_: Exception) {
                    throw IllegalArgumentException("A public HTTPS image URL is required")
                }
                return Block(url, true)
            }
        }
    }

    /** One sendRichMessage request. Never falls back to multiple notifications. */
    @Throws(IOException::class)
    fun sendRich(vararg blocks: Block): Delivery {
        requireContent(sender is Telegram && blocks.isNotEmpty(), "Expected Telegram message blocks")
        return confirmed { (sender as Telegram).sendRich(blocks) }
    }

    fun sendRichAsync(vararg blocks: Block): CompletableFuture<Delivery> {
        val snapshot = blocks.copyOf()
        return CompletableFuture.supplyAsync { sendRich(*snapshot) }
    }

    fun sendAsync(text: String?): CompletableFuture<Delivery> = sendAsync("", text)

    /** Completion handlers may run on background threads. */
    fun sendAsync(title: String?, text: String?, vararg images: String?): CompletableFuture<Delivery> {
        val snapshot = images.copyOf()
        return CompletableFuture.supplyAsync {
            try {
                deliver(title, text, snapshot)
            } catch (error: IOException) {
                throw CompletionException(error)
            }
        }
    }

    @Throws(IOException::class)
    fun send(text: String?): Delivery = send("", text)

    /** Blocking. Pictures follow the caption in the supplied order. */
    @Throws(IOException::class)
    fun send(title: String?, text: String?, vararg images: String?): Delivery = deliver(title, text, images)

    private fun deliver(title: String?, text: String?, images: Array<out String?>): Delivery {
        if (title == null || text == null || (title.isBlank() && text.isBlank())) {
            throw IOException("A title or text is required")
        }
        val notice = Notice(title, text, images)
        requireContent(notice.images.none { it is Picture.Key } || provider == "lark")
        requireContent(notice.images.none { it is Picture.Inline } ||
            provider in setOf("telegram", "onebotv11", "qqbot", "discord", "smtp"))
        return confirmed { sender.send(notice) }
    }

    private inline fun confirmed(action: () -> String?): Delivery {
        return try {
            Delivery(provider, action().orEmpty())
        } catch (e: UnsupportedContent) {
            throw e
        } catch (_: Exception) {
            // Never propagate provider responses, credentials, endpoint strings or transport exceptions.
            throw IOException("$provider did not confirm delivery; check before resending")
        }
    }
}

class UnsupportedContent internal constructor(message: String) : IOException(message)

internal fun requireContent(condition: Boolean, reason: String = "Unsupported content for this channel") {
    if (!condition) throw UnsupportedContent(reason)
}

internal fun interface Sender {
    /** Return only a real service ID. Null is a valid acknowledgement for ID-less providers. */
    fun send(message: Notice): String?
}

internal class Options(source: Map<String, *>) {
    private val values = source.toMap()

    operator fun get(name: String): Any? {
        val camel = name.replace(Regex("_([a-z])")) { it.groupValues[1].uppercase(Locale.ROOT) }
        return values[name] ?: values[camel]
    }

    fun text(name: String): String? {
        val value = this[name] ?: return null
        require(value is String || value is Int || value is Long)
        return value.toString().also { require(it.isNotBlank() && it.none { c -> c < ' ' || c == '\u007f' }) }
    }

    fun required(name: String): String = requireNotNull(text(name))

    fun flag(name: String, default: Boolean = false): Boolean {
        val value = this[name] ?: return default
        require(value is Boolean)
        return value
    }
}

internal class Notice(val title: String, val text: String, inputs: Array<out String?>) {
    val combined = listOf(title, text).filter { it.isNotEmpty() }.joinToString("\n\n")
    val images: List<Picture>
    init {
        if (!Charsets.UTF_8.newEncoder().canEncode(combined)) throw IOException("Invalid Unicode")
        var total = 0
        images = inputs.map { value ->
            val picture = picture(value ?: throw IOException(BAD_IMAGE))
            if (picture is Picture.Inline) total += picture.bytes.size
            if (total > 25 * MIB) throw IOException(BAD_IMAGE)
            picture
        }
    }

    fun urls(): List<String> = images.map {
        requireContent(it is Picture.Remote, "This provider accepts only HTTPS image URLs")
        (it as Picture.Remote).url
    }
}

internal sealed class Picture {
    class Remote(val url: String) : Picture()
    class Key(val key: String) : Picture()
    class Inline(val bytes: ByteArray, val mime: String) : Picture() {
        fun base64(): String = Base64.getEncoder().encodeToString(bytes)
        fun filename(index: Int): String {
            val extension = if (mime == "image/jpeg") "jpg" else mime.substringAfter('/')
            return "image-" + (index + 1) + "." + extension
        }
    }
}

internal const val MIB = 1024 * 1024
private const val BAD_IMAGE = "Invalid Base64 image, unsupported type or image limit exceeded"

private fun picture(value: String): Picture {
    if (value.startsWith("https://")) {
        try {
            checkUrl(value, local = false, fragment = true)
        } catch (_: Exception) {
            throw IOException("Invalid HTTPS image URL")
        }
        return Picture.Remote(value)
    }
    if (value.startsWith("feishu:")) {
        requireContent(value.matches(Regex("feishu:img_[A-Za-z0-9_-]+")), "Invalid Feishu image key")
        return Picture.Key(value.substringAfter(':'))
    }
    val declared: String?
    val body: String
    if (value.startsWith("data:")) {
        val marker = value.indexOf(";base64,")
        if (marker !in 6..16) throw IOException(BAD_IMAGE)
        declared = value.substring(5, marker)
        body = value.substring(marker + 8)
    } else {
        declared = null
        body = value.removePrefix("base64://")
    }
    if (body.length > ((10 * MIB + 2) / 3) * 4 || body.length % 4 != 0) throw IOException(BAD_IMAGE)
    val bytes = try {
        Base64.getDecoder().decode(body)
    } catch (_: IllegalArgumentException) {
        throw IOException(BAD_IMAGE)
    }
    if (bytes.size > 10 * MIB) throw IOException(BAD_IMAGE)
    val mime = when {
        bytes.matches(0, 137, 80, 78, 71, 13, 10, 26, 10) -> "image/png"
        bytes.matches(0, 255, 216, 255) -> "image/jpeg"
        bytes.matches(0, 71, 73, 70, 56, 55, 97) || bytes.matches(0, 71, 73, 70, 56, 57, 97) -> "image/gif"
        bytes.matches(0, 82, 73, 70, 70) && bytes.matches(8, 87, 69, 66, 80) -> "image/webp"
        else -> throw IOException(BAD_IMAGE)
    }
    if (declared != null && declared != mime) throw IOException(BAD_IMAGE)
    return Picture.Inline(bytes, mime)
}

private fun ByteArray.matches(offset: Int, vararg signature: Int): Boolean =
    size >= offset + signature.size && signature.indices.all { this[offset + it] == signature[it].toByte() }
