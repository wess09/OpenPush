package dev.openpush

import org.json.JSONArray
import org.json.JSONObject
import org.json.JSONTokener
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.net.HttpURLConnection
import java.net.Proxy
import java.net.URI
import java.net.URLEncoder
import java.nio.ByteBuffer
import java.nio.charset.StandardCharsets.UTF_8
import java.util.UUID
import java.util.concurrent.TimeUnit

internal fun checkUrl(value: String, local: Boolean = true, fragment: Boolean = false): URI {
    val uri = URI(value)
    val host = requireNotNull(uri.host)
    require(host.isNotEmpty() && uri.rawUserInfo == null && (fragment || uri.rawFragment == null))
    require(!uri.rawAuthority.endsWith(':') && (uri.port == -1 || uri.port in 1..65535))
    val loopback = host.equals("localhost", true) || host == "127.0.0.1" || host == "[::1]" || host == "::1"
    require(uri.scheme.equals("https", true) || (local && loopback && uri.scheme.equals("http", true)))
    return uri
}

internal fun baseUrl(value: String): String {
    require(checkUrl(value).rawQuery == null)
    return value.trimEnd('/')
}

internal fun encode(value: String): String = URLEncoder.encode(value, "UTF-8").replace("+", "%20")
internal fun form(values: Map<String, *>): String = values.filterValues { it != null }.entries
    .joinToString("&") { encode(it.key) + "=" + encode(it.value.toString()) }

internal fun query(url: String, values: Map<String, *>): String {
    val suffix = form(values)
    return if (suffix.isEmpty()) url else url + (if ('?' in url) "&" else "?") + suffix
}

internal fun json(vararg fields: Pair<String, Any?>): JSONObject = JSONObject().apply {
    fields.forEach { (name, value) -> if (value != null) put(name, asJson(value)) }
}

internal fun asJson(value: Any?): Any = when (value) {
    null -> JSONObject.NULL
    is Map<*, *> -> JSONObject().apply { value.forEach { (key, v) -> put(key as String, asJson(v)) } }
    is Iterable<*> -> JSONArray().apply { value.forEach { put(asJson(it)) } }
    is Array<*> -> JSONArray().apply { value.forEach { put(asJson(it)) } }
    else -> value
}

internal fun idOf(value: Any?): String? = when (value) {
    is Int, is Long -> value.toString()
    is String -> value.takeIf { it.isNotBlank() }
    else -> null
}

internal fun strictInt(value: Any?, expected: Int) = value == expected || value == expected.toLong()
internal fun String.charsCount() = codePointCount(0, length)

internal class Reply(val status: Int, val text: String) {
    fun accepted(): Reply = apply { if (status !in 200..299) throw IOException() }
    fun json(): JSONObject {
        accepted()
        val tokens = JSONTokener(text)
        val data = JSONObject(tokens)
        if (tokens.nextClean().code != 0) throw IOException()
        return data
    }
}

internal fun request(
    url: String, method: String = "POST", body: ByteArray? = null,
    type: String? = null, headers: Map<String, String> = emptyMap(),
): Reply {
    val conn = checkUrl(url).toURL().openConnection(Proxy.NO_PROXY) as HttpURLConnection
    try {
        conn.apply {
            instanceFollowRedirects = false
            useCaches = false
            connectTimeout = 5_000
            readTimeout = 15_000
            requestMethod = method
            if (type != null) setRequestProperty("Content-Type", type)
            for ((name, value) in headers) {
                require(name.matches(Regex("[A-Za-z0-9_-]+")) && value.none { it < ' ' || it == '\u007f' })
                setRequestProperty(name, value)
            }
        }
        val start = System.nanoTime()
        if (body != null) {
            conn.doOutput = true
            conn.setFixedLengthStreamingMode(body.size)
            conn.outputStream.use { it.write(body) }
        }
        val status = conn.responseCode
        if (status !in 200..299) return Reply(status, "")
        val response = ByteArrayOutputStream()
        conn.inputStream.use { input ->
            val buf = ByteArray(8192)
            while (true) {
                val count = input.read(buf)
                if (count < 0) break
                if (response.size() + count > MIB ||
                    System.nanoTime() - start > TimeUnit.SECONDS.toNanos(20)
                ) throw IOException()
                response.write(buf, 0, count)
            }
        }
        return Reply(status, UTF_8.newDecoder().decode(ByteBuffer.wrap(response.toByteArray())).toString())
    } finally {
        conn.disconnect()
    }
}

internal fun post(url: String, payload: JSONObject, headers: Map<String, String> = emptyMap()): Reply =
    request(url, body = payload.toString().toByteArray(UTF_8), type = "application/json; charset=utf-8", headers = headers)

internal fun postForm(url: String, fields: Map<String, *>, headers: Map<String, String> = emptyMap()): Reply =
    request(url, body = form(fields).toByteArray(UTF_8), type = "application/x-www-form-urlencoded", headers = headers)

internal class Upload(val key: String, val image: Picture.Inline, val name: String)

internal fun multipart(url: String, fields: Map<String, String>, uploads: List<Upload>): Reply {
    val boundary = "openpush-" + UUID.randomUUID()
    val body = ByteArrayOutputStream()
    fun line(text: String = "") { body.write((text + "\r\n").toByteArray(UTF_8)) }
    for ((key, value) in fields) {
        line("--$boundary")
        line("Content-Disposition: form-data; name=\"$key\"")
        line()
        line(value)
    }
    for (upload in uploads) {
        line("--$boundary")
        line("Content-Disposition: form-data; name=\"" + upload.key + "\"; filename=\"" + upload.name + "\"")
        line("Content-Type: " + upload.image.mime)
        line()
        body.write(upload.image.bytes)
        line()
    }
    line("--$boundary--")
    return request(url, body = body.toByteArray(), type = "multipart/form-data; boundary=$boundary")
}

internal fun markdown(text: String, urls: List<String>): String = (listOf(text) + urls.map {
    "![image](" + it.replace("(", "%28").replace(")", "%29") + ")"
}).filter { it.isNotEmpty() }.joinToString("\n\n")
