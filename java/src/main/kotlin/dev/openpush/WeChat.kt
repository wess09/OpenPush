package dev.openpush

import org.json.JSONObject

internal class WeChat(private val s: Options) {
    fun send(name: String, message: Notice, urls: List<String>): String? {
        return when (name) {
            "pushplus" -> pushPlus(message, urls)
            "wpush" -> wpush(message, urls)
            "wechatworkbot" -> workBot(message, urls)
            "wechatworkapp" -> workApp(message, urls)
            else -> throw IllegalArgumentException()
        }
    }

    private fun pushPlus(m: Notice, urls: List<String>): String? {
        val channel = s.text("channel")
        val rich = urls.isNotEmpty()
        requireContent(!rich || channel == null || channel == "wechat", "PushPlus images require the WeChat channel")
        val payload = json(
            "token" to s.required("token"), "title" to m.title.ifEmpty { "OpenPush" },
            "content" to if (rich) htmlBody(m, urls) else m.text.ifEmpty { m.title },
            "template" to if (rich) "html" else s.text("template") ?: "html",
            "channel" to if (rich) "wechat" else channel, "topic" to s["topic"],
            "webhook" to s["webhook"], "callbackUrl" to s["callback_url"],
        )
        post("https://www.pushplus.plus/send", payload).json().expect("code", 200)
        return null
    }

    private fun wpush(m: Notice, urls: List<String>): String? {
        val channel = s.text("channel") ?: "wechat"
        requireContent(urls.isEmpty() || channel.split(',').all { it == "wechat" || it == "mail" },
            "WPush images require WeChat or mail")
        val payload = json(
            "apikey" to s.required("apikey"), "channel" to channel,
            "title" to m.title.ifEmpty { if (urls.isEmpty()) m.text else "OpenPush" },
            "topic_code" to s["topic_code"],
            "content" to if (urls.isEmpty()) m.text.ifEmpty { m.title } else htmlBody(m, urls),
        )
        post("https://api.wpush.cn/api/v1/send", payload).json().expect("code", 0)
        return null
    }

    private fun workBot(m: Notice, urls: List<String>): String? {
        val key = s.required("key")
        val endpoint = if ("://" in key) {
            val uri = checkUrl(key, local = false)
            require(uri.host == "qyapi.weixin.qq.com" && uri.path == "/cgi-bin/webhook/send")
            key
        } else query("https://qyapi.weixin.qq.com/cgi-bin/webhook/send", mapOf("key" to key))
        val payload = if (urls.isNotEmpty()) {
            requireContent(urls.size == 1, "WeCom cards require one cover image")
            val link = s.required("link")
            checkUrl(link, local = false, fragment = true)
            val article = json("title" to m.title.ifEmpty { "OpenPush" }, "description" to m.text.ifEmpty { m.title },
                "url" to link, "picurl" to urls.first())
            json("msgtype" to "news", "news" to json("articles" to listOf(article)))
        } else {
            val type = when (s["markdown"]) {
                true, 1, "1" -> "markdown"
                2, "2" -> "markdown_v2"
                false, null, 0, "0" -> "text"
                else -> throw IllegalArgumentException()
            }
            json("msgtype" to type, type to json("content" to m.combined))
        }
        val data = post(endpoint, payload).json().expect("errcode", 0)
        return idOf(data.opt("msgid"))
    }

    private fun workApp(m: Notice, urls: List<String>): String? {
        val base = s.text("custom_url") ?: "https://qyapi.weixin.qq.com"
        checkUrl(base, local = false)
        val host = baseUrl(base)
        val agentId = s.required("agentid").toLong()
        val user = if (urls.isNotEmpty()) s.required("touser") else s.text("touser") ?: "@all"
        val payload = json("agentid" to agentId, "touser" to user)
        val thumbnail = s.text("media_id")
        if (urls.isNotEmpty() || thumbnail != null) {
            requireNotNull(thumbnail)
            val content = if (urls.isNotEmpty()) htmlBody(m, urls) else m.text.replace("\n", "<br/>")
            val summary = m.text.ifEmpty { m.title }
            val digest = if (urls.isEmpty() || summary.charsCount() <= 120) summary
                else summary.substring(0, summary.offsetByCodePoints(0, 120))
            val article = json("title" to m.title.ifEmpty { "OpenPush" }, "thumb_media_id" to thumbnail,
                "content" to content, "digest" to digest)
            payload.put("msgtype", "mpnews").put("mpnews", json("articles" to listOf(article)))
        } else {
            val type = if (s.flag("markdown")) "markdown" else "text"
            payload.put("msgtype", type).put(type, json("content" to m.combined))
        }
        val auth = query("$host/cgi-bin/gettoken", mapOf("corpid" to s.required("corpid"), "corpsecret" to s.required("corpsecret")))
        val token = request(auth, method = "GET").json().expect("errcode", 0).opt("access_token") as? String
        require(!token.isNullOrBlank())
        val result = post(query("$host/cgi-bin/message/send", mapOf("access_token" to token)), payload).json().expect("errcode", 0)
        return idOf(result.opt("msgid"))
    }
}
