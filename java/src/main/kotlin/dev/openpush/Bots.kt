package dev.openpush

import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.TimeUnit

internal class OneBot(s: Options) : Sender {
    private val address = s.required("endpoint")
    private val websocket = address.startsWith("ws://") || address.startsWith("wss://")
    private val endpoint = if (websocket) {
        // Reuse the same TLS/loopback and URL checks as the HTTP transport.
        baseUrl("http" + address.removePrefix("ws"))
        address
    } else baseUrl(address)
    private val group = s.text("group_id")
    private val user = s.text("user_id")
    private val kind = if (group != null) "group" else "private"
    private val action = s.text("path")?.removePrefix("/") ?: "send_" + kind + "_msg"
    private val id: Long
    private val headers: Map<String, String>

    init {
        require((group == null) != (user == null))
        require(action == "send_msg" || action == "send_" + kind + "_msg")
        require(s.text("message_type")?.let { it == kind } != false)
        val target = requireNotNull(group ?: user)
        require(target.matches(Regex("[1-9][0-9]{0,18}")))
        id = target.toLong()
        val token = s.text("access_token") ?: s.text("token")
        require(token == null || token.all { it in '!'..'~' })
        headers = if (token == null) emptyMap() else mapOf("Authorization" to "Bearer $token")
    }

    override fun send(message: Notice): String {
        val segments = JSONArray().put(json("type" to "text", "data" to json("text" to message.combined)))
        message.images.forEach { picture ->
            val file = when (picture) {
                is Picture.Inline -> "base64://" + picture.base64()
                is Picture.Remote -> picture.url
                else -> throw UnsupportedContent("Invalid OneBot image")
            }
            segments.put(json("type" to "image", "data" to json("file" to file)))
        }
        val key = if (group != null) "group_id" else "user_id"
        val params = json(key to id, "message" to segments)
        if (action == "send_msg") params.put("message_type", kind)
        val reply = if (websocket) OneBotSocket.call(endpoint, headers, action, params)
            else post("$endpoint/$action", params, headers).json()
        require(reply.opt("status") == "ok" && strictInt(reply.opt("retcode"), 0))
        return requireNotNull(idOf(reply.getJSONObject("data").opt("message_id")))
    }
}

internal class Telegram(s: Options) : Sender {
    private val token = s.required("token").also { require(it.matches(Regex("[a-zA-Z0-9_:-]+"))) }
    private val apiHost = s.text("api_url")?.also {
        val uri = checkUrl("https://" + it, local = false)
        require(uri.rawAuthority == it)
    }
    private val chat = s.text("chat_id") ?: s.required("userid")
    private val markdown = s.flag("markdown")

    override fun send(message: Notice): String? {
        val photos = message.images
        val caption = message.combined
        require(photos.size <= 10)
        requireContent(apiHost == null || photos.isEmpty(), "Custom Telegram hosts are text-only")
        val path = "https://" + (apiHost ?: "api.telegram.org") + "/bot$token/"
        val payload = json("chat_id" to chat)
        val files = mutableListOf<Upload>()
        val mode = if (markdown) "MarkdownV2" else null
        val method = when (photos.size) {
            0 -> {
                require(caption.charsCount() <= 4096)
                payload.put("text", caption)
                if (mode != null) payload.put("parse_mode", mode)
                "sendMessage"
            }
            1 -> {
                require(caption.charsCount() <= 1024)
                payload.put("caption", caption)
                if (mode != null) payload.put("parse_mode", mode)
                when (val photo = photos.first()) {
                    is Picture.Remote -> payload.put("photo", photo.url)
                    is Picture.Inline -> files.add(Upload("photo", photo, photo.filename(0)))
                    else -> throw UnsupportedContent("Invalid Telegram photo")
                }
                "sendPhoto"
            }
            else -> {
                require(caption.charsCount() <= 1024)
                val media = photos.mapIndexed { index, image ->
                    val source = when (image) {
                        is Picture.Remote -> image.url
                        is Picture.Inline -> {
                            files.add(Upload("image$index", image, image.filename(index)))
                            "attach://image$index"
                        }
                        else -> throw UnsupportedContent("Invalid Telegram photo")
                    }
                    json("type" to "photo", "media" to source, "caption" to caption.takeIf { index == 0 },
                        "parse_mode" to mode?.takeIf { index == 0 })
                }
                payload.put("media", asJson(media))
                "sendMediaGroup"
            }
        }
        val reply = if (apiHost != null) postForm(path + method, mapOf("chat_id" to chat,
            "text" to caption, "disable_web_page_preview" to true, "parse_mode" to mode))
        else if (files.isEmpty()) post(path + method, payload)
        else multipart(path + method, payload.keys().asSequence().associateWith { payload.get(it).toString() }, files)
        return receipt(reply, photos.size)
    }

    fun sendRich(blocks: Array<out OpenPush.Block>): String {
        requireContent(apiHost == null, "Custom Telegram hosts are text-only")
        val ordered = blocks.map {
            if (it.photo) json("type" to "photo", "photo" to json("type" to "photo", "media" to it.value))
            else json("type" to "paragraph", "text" to it.value)
        }
        val body = json("chat_id" to chat, "rich_message" to json("blocks" to ordered))
        return receipt(post("https://api.telegram.org/bot$token/sendRichMessage", body), 0)
    }

    private fun receipt(reply: Reply, photos: Int): String {
        val data = reply.json()
        require(data.opt("ok") == true)
        if (photos < 2) return requireNotNull(idOf(data.getJSONObject("result").opt("message_id")))
        val result = data.getJSONArray("result")
        require(result.length() == photos)
        return (0 until photos).map { requireNotNull(idOf(result.getJSONObject(it).opt("message_id"))) }.first()
    }
}

internal class QQBot(s: Options) : Sender {
    private val appId = s.required("app_id")
    private val appSecret = s.required("app_secret")
    private val target = s.required("target").also { require(it.matches(Regex("[A-Za-z0-9_-]+"))) }
    private val type = when (s.text("target_type") ?: "user") {
        "user" -> "users"
        "group" -> "groups"
        else -> throw IllegalArgumentException()
    }
    private val messageId = s.text("message_id")
    private val eventId = s.text("event_id")
    private val proactive = s.flag("allow_proactive")
    private val markdownEnabled = s.flag("markdown")
    private val base = "/v2/$type/$target"
    private var token: String? = null
    private var expiresAt = 0L

    init {
        require(messageId == null || eventId == null)
    }

    private fun call(path: String, payload: JSONObject, bearer: String? = null): JSONObject {
        val headers = if (bearer == null) emptyMap() else mapOf("Authorization" to "QQBot $bearer")
        val reply = post("https://api.bot.qq.com$path", payload, headers)
        if (reply.status == 401 && bearer != null) synchronized(this) { if (token == bearer) token = null }
        val data = reply.json()
        require(!data.has("code") || strictInt(data.opt("code"), 0) || data.opt("code") == "0")
        return data
    }

    @Synchronized
    private fun accessToken(): String {
        val now = System.nanoTime()
        token?.let { if (expiresAt - now > 0) return it }
        val data = call("/app/getAppAccessToken", json("appId" to appId, "clientSecret" to appSecret))
        val value = data.opt("access_token") as? String
        require(!value.isNullOrEmpty() && value.all { it in '!'..'~' })
        val ttl = data.opt("expires_in").toString()
        require(ttl.matches(Regex("[0-9]{1,9}")) && ttl.toLong() > 0)
        expiresAt = now + TimeUnit.SECONDS.toNanos(ttl.toLong() - 60)
        token = value
        return value
    }

    override fun send(message: Notice): String {
        val payload = when {
            messageId != null -> json("msg_id" to messageId, "msg_seq" to 1)
            eventId != null -> json("event_id" to eventId)
            proactive -> JSONObject()
            else -> throw IllegalArgumentException("QQ requires a reply ID or explicit opt-in to proactive sends")
        }
        val binary = message.images.filterIsInstance<Picture.Inline>().firstOrNull()
        requireContent(binary == null || (!markdownEnabled && message.images.size == 1),
            "QQ accepts one Base64 image with plain text")
        val text = message.combined
        val auth = accessToken()
        when {
            binary != null -> {
                val file = call("$base/files", json("file_type" to 1, "file_data" to binary.base64(),
                    "srv_send_msg" to false), auth).opt("file_info") as? String
                require(!file.isNullOrBlank())
                payload.put("msg_type", 7).put("media", json("file_info" to file)).put("content", text)
            }
            markdownEnabled || message.images.isNotEmpty() -> {
                val literal = if (markdownEnabled) text else buildString {
                    text.forEach { char ->
                        if (char in "\\\u0060*_{}[]()#+!~<>|=-") append('\\')
                        append(char)
                    }
                }
                payload.put("msg_type", 2).put("markdown", json("content" to markdown(literal, message.urls()),
                    "force_verify_image_resource" to true))
            }
            else -> payload.put("msg_type", 0).put("content", text)
        }
        val id = call("$base/messages", payload, auth).opt("id") as? String
        require(!id.isNullOrBlank())
        return id
    }
}
