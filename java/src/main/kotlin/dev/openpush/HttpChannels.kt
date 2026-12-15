package dev.openpush

import org.json.JSONArray
import org.json.JSONObject
import java.net.URI
import java.net.URLDecoder
import java.util.Base64
import java.util.Locale
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

internal val httpProviders = setOf(
    "bark", "custom", "dingtalk", "discord", "gotify", "lark", "ntfy", "pushdeer", "pushplus",
    "qmsg", "serverchan", "serverchanturbo", "wechatworkapp", "wechatworkbot", "wpush",
)

private fun sign(key: String, data: String = ""): String {
    val hmac = Mac.getInstance("HmacSHA256")
    hmac.init(SecretKeySpec(key.toByteArray(), "HmacSHA256"))
    return Base64.getEncoder().encodeToString(hmac.doFinal(data.toByteArray()))
}

internal fun JSONObject.expect(field: String, value: Int): JSONObject = apply { require(strictInt(opt(field), value)) }

private fun JSONObject.optional(s: Options, vararg keys: String): JSONObject = apply {
    for (key in keys) s[key]?.let { put(key, asJson(it)) }
}

internal fun htmlEscape(value: String) = value.replace("&", "&amp;").replace("<", "&lt;")
    .replace(">", "&gt;").replace("\"", "&quot;").replace("'", "&#x27;")

internal fun htmlBody(m: Notice, urls: List<String>, alt: String = "通知图片"): String = buildString {
    append("<p>").append(htmlEscape(m.text.ifEmpty { m.title }).lines().joinToString("<br>")).append("</p>")
    for (url in urls) append("<p><img src=\"").append(htmlEscape(url)).append("\" alt=\"").append(alt).append("\"></p>")
}

internal class HttpChannels(private val name: String, private val s: Options) : Sender {
    override fun send(message: Notice): String? {
        if (name == "discord") return discord(message)
        if (name == "lark") return lark(message)
        val urls = message.urls()
        return when (name) {
            "bark" -> bark(message, urls)
            "custom" -> custom(message, urls)
            "dingtalk" -> dingTalk(message, urls)
            "ntfy" -> ntfy(message, urls)
            "gotify" -> gotify(message, urls)
            "serverchan", "serverchanturbo" -> serverChan(message, urls)
            "pushdeer" -> pushDeer(message, urls)
            "qmsg" -> qmsg(message, urls)
            else -> WeChat(s).send(name, message, urls)
        }
    }

    private fun discord(m: Notice): String? {
        require(m.images.size <= 10 && m.title.charsCount() <= 256 && m.text.charsCount() <= 4096)
        var url = s.required("webhook")
        val hook = checkUrl(url)
        val uploads = mutableListOf<Upload>()
        val attachments = JSONArray()
        val embeds = JSONArray()
        val queryParts = hook.rawQuery.orEmpty().split('&')
            .filterNot { it.isEmpty() || URLDecoder.decode(it.substringBefore('='), "UTF-8") == "wait" }
        url = url.substringBefore('?') + "?" + (queryParts + "wait=true").joinToString("&")
        if (m.images.isEmpty()) embeds.put(JSONObject()) else {
            for (pic in m.images) {
                val source = when (pic) {
                    is Picture.Remote -> pic.url
                    is Picture.Inline -> {
                        val index = uploads.size
                        val filename = pic.filename(index)
                        uploads.add(Upload("files[$index]", pic, filename))
                        attachments.put(json("id" to index, "filename" to filename))
                        "attachment://$filename"
                    }
                    else -> throw UnsupportedContent("Use a URL or inline image")
                }
                embeds.put(json("image" to json("url" to source)))
            }
        }
        val first = embeds.getJSONObject(0)
        if (m.title.isNotEmpty()) first.put("title", m.title)
        if (m.text.isNotEmpty()) first.put("description", m.text)
        s.text("color")?.let { color ->
            require(color.matches(Regex("[0-9]{1,8}")) && color.toInt() <= 0xffffff)
            first.put("color", color.toInt())
        }
        val payload = json("embeds" to embeds).optional(s, "username", "avatar_url")
        payload.put("allowed_mentions", json("parse" to JSONArray()))
        val reply = if (uploads.isEmpty()) post(url, payload) else {
            payload.put("attachments", attachments)
            multipart(url, mapOf("payload_json" to payload.toString()), uploads)
        }
        return acknowledgedId(reply)
    }

    private fun lark(m: Notice): String? {
        val key = (s["sign"] as? String).orEmpty()
        val keyword = (s["keyword"] as? String).orEmpty()
        val body = listOf(m.text.ifEmpty { if (m.images.isEmpty()) m.title else "" }, keyword)
            .filter { it.isNotEmpty() }.joinToString("\n")
        val payload = if (m.images.isEmpty()) json("msg_type" to "text","content" to json("text" to body))
        else {
            val blocks = JSONArray()
            if (body.isNotEmpty()) blocks.put(JSONArray().put(json("tag" to "text", "text" to body)))
            m.images.forEach {
                requireContent(it is Picture.Key, "Lark requires feishu:img_… keys")
                blocks.put(JSONArray().put(json("tag" to "img", "image_key" to (it as Picture.Key).key)))
            }
            val post = json("zh_cn" to json("title" to m.title, "content" to blocks))
            json("msg_type" to "post", "content" to json("post" to post))
        }
        if (key.isNotEmpty()) {
            val timestamp = (System.currentTimeMillis() / 1000).toString()
            payload.put("timestamp", timestamp).put("sign", sign(timestamp + "\n" + key))
        }
        val data = post(s.required("webhook"), payload).json()
        val present = listOf("code", "StatusCode").filter { data.has(it) }
        require(present.isNotEmpty() && present.all { data.opt(it).toString() == "0" })
        return null
    }

    private fun dingTalk(m: Notice, urls: List<String>): String? {
        val token = s.required("token")
        var url = if ("://" in token) token else query("https://oapi.dingtalk.com/robot/send", mapOf("access_token" to token))
        s.text("secret")?.let {
            val stamp = System.currentTimeMillis().toString()
            url = query(url, mapOf("timestamp" to stamp, "sign" to sign(it, stamp + "\n" + it)))
        }
        val payload = if (urls.isNotEmpty() || s.flag("markdown")) {
            val content = if (urls.isEmpty()) m.text.ifEmpty { m.title } else markdown(m.combined, urls)
            json("msgtype" to "markdown", "markdown" to json("title" to m.title.ifEmpty { "OpenPush" }, "text" to content))
        } else json("msgtype" to "text", "text" to json("content" to m.combined))
        post(url, payload).json().expect("errcode", 0)
        return null
    }

    private fun ntfy(m: Notice, urls: List<String>): String {
        val data = json("topic" to s.required("topic"), "title" to m.title.takeIf { it.isNotEmpty() },
            "message" to markdown(m.text.ifEmpty { if (urls.isEmpty()) m.title else "" }, urls))
            .optional(s, "actions", "click", "icon", "delay", "sequence_id")
        if (urls.isNotEmpty() || s.flag("markdown")) data.put("markdown", true)
        s["tags"]?.let { tags ->
            data.put("tags", asJson(if (tags is String) tags.split(',').map { it.trim() }.filter { it.isNotEmpty() } else tags))
        }
        s.text("priority")?.lowercase(Locale.ROOT)?.let { level ->
            val value = mapOf("min" to 1, "low" to 2, "default" to 3, "high" to 4, "max" to 5, "urgent" to 5)[level] ?: level.toInt()
            require(value in 1..5)
            data.put("priority", value)
        }
        val auth = when {
            s["username"] != null || s["password"] != null -> {
                val login = s.required("username") + ":" + s.required("password")
                "Basic " + Base64.getEncoder().encodeToString(login.toByteArray())
            }
            else -> s.text("token")?.let { "Bearer $it" }
        }
        return acknowledgedId(post(s.required("url"), data, if (auth == null) emptyMap() else mapOf("Authorization" to auth)))
    }

    private fun gotify(m: Notice, urls: List<String>): String {
        val url = baseUrl(s.required("url")) + "/message"
        val body = json("title" to m.title, "message" to markdown(m.text, urls),
            "priority" to (s.text("priority")?.toInt() ?: 0))
        if (urls.isNotEmpty() || s.flag("markdown")) {
            body.put("extras", json("client::display" to json("contentType" to "text/markdown")))
        }
        // Use the header for text too; URL query strings often end up in logs.
        return acknowledgedId(post(url, body, mapOf("X-Gotify-Key" to s.required("token"))))
    }

    private fun acknowledgedId(reply: Reply): String {
        val data = reply.json()
        require(!data.has("code") && !data.has("error") && data.opt("ok") != false)
        return requireNotNull(idOf(data.opt("id")))
    }

    private fun serverChan(m: Notice, urls: List<String>): String? {
        require('\r' !in m.title && '\n' !in m.title)
        val turbo = name == "serverchanturbo"
        val key = s.required(if (turbo) "sctkey" else "sckey")
        val third = Regex("^sctp([0-9]+)t").find(key)?.groupValues?.get(1)
        val base = when {
            !turbo -> "https://sc.ftqq.com"
            third != null -> "https://$third.push.ft07.com/send"
            else -> "https://sctapi.ftqq.com"
        }
        val fields = mutableMapOf((if (turbo && urls.isNotEmpty()) "title" else "text") to m.title.ifEmpty { "OpenPush" },
            "desp" to markdown(m.text, urls))
        if (turbo) for (option in listOf("channel", "openid")) s.text(option)?.let { fields[option] = it }
        val data = postForm("$base/" + encode(key) + ".send", fields).json()
        val keys = listOf("code", "errno").filter { data.has(it) }
        require(keys.isNotEmpty() && keys.all { data.opt(it).toString() == "0" })
        data.optJSONObject("data")?.let { require(!it.has("errno") || it.opt("errno").toString() == "0") }
        return null
    }

    private fun pushDeer(m: Notice, urls: List<String>): String? {
        val data = json("pushkey" to s.required("pushkey"), "text" to m.title.ifEmpty { "OpenPush" },
            "desp" to markdown(m.text, urls), "type" to "markdown")
        val reply = post(s.text("url") ?: "https://api2.pushdeer.com/message/push", data).json().expect("code", 0)
        require(reply.getJSONObject("content").getJSONArray("result").length() > 0)
        return null
    }

    private fun bark(m: Notice, urls: List<String>): String? {
        require(urls.size <= 1)
        // Do not silently downgrade a request for encrypted delivery.
        for (key in listOf("cipherkey", "ciphermethod", "ciphertext", "iv", "image", "delete", "markdown")) {
            require(s[key] == null || s[key] == false)
        }
        val base = baseUrl(s.text("base_url") ?: "https://api.day.app")
        val data = json("device_key" to (s.text("device_key") ?: s.required("key")),
            "title" to m.title, "body" to m.text.ifEmpty { m.title }, "image" to urls.firstOrNull())
            .optional(s, "subtitle", "level", "volume", "badge", "call", "copy", "sound", "icon", "group", "url", "action", "id")
        (s["auto_copy"] ?: s["autocopy"])?.let { data.put("autoCopy", it) }
        (s["is_archive"] ?: s["isarchive"])?.let { data.put("isArchive", it) }
        post(if (base.endsWith("/push")) base else "$base/push", data).json().expect("code", 200)
        return null
    }

    private fun qmsg(m: Notice, urls: List<String>): String? {
        requireContent(urls.isEmpty())
        val mode = s.text("mode") ?: "send"
        require(mode == "send" || mode == "group")
        val url = "https://qmsg.zendee.cn/$mode/" + encode(s.required("key"))
        val data = postForm(url, mapOf("msg" to m.combined, "qq" to s.text("qq"))).json()
        require(data.opt("success") == true && (!data.has("code") || strictInt(data.opt("code"), 0)))
        return null
    }

    private fun custom(m: Notice, urls: List<String>): String? {
        requireContent(urls.isEmpty())
        val url = s.required("url")
        val fields = linkedMapOf<String, Any?>()
        (s["data"] as? Map<*, *>)?.forEach { (k, v) -> fields[k as String] = v }
        fields["title"] = m.title
        fields["content"] = m.text
        (fields["message"] as? String)?.let { fields["message"] = it.replace("$" + "{content}", m.text) }
        val headers = mutableMapOf<String, String>()
        (s["headers"] as? Map<*, *>)?.forEach { (k, v) ->
            require(k is String && v is String)
            require(k.lowercase(Locale.ROOT) !in setOf("host", "transfer-encoding", "content-length", "connection"))
            headers[k] = v
        }
        val reply = when (s.text("method")?.lowercase(Locale.ROOT) ?: "post") {
            "get" -> request(query(url, fields), method = "GET", headers = headers)
            "post" -> when (s.text("datatype") ?: "json") {
                "json" -> post(url, asJson(fields) as JSONObject, headers)
                "data", "form" -> postForm(url, fields, headers)
                else -> throw IllegalArgumentException()
            }
            else -> throw IllegalArgumentException()
        }.accepted()
        if (reply.text.trimStart().startsWith('{')) {
            val data = reply.json()
            require(data.opt("ok") != false && data.opt("success") != false &&
                data.optString("status").lowercase(Locale.ROOT) !in setOf("error", "failed"))
        }
        return null
    }
}
