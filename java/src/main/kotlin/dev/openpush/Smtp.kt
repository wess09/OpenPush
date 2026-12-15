package dev.openpush

import java.io.BufferedInputStream
import java.io.BufferedOutputStream
import java.io.FilterOutputStream
import java.io.OutputStream
import java.net.InetSocketAddress
import java.net.Proxy
import java.net.Socket
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.util.Base64
import java.util.Locale
import java.util.UUID
import java.util.concurrent.ScheduledThreadPoolExecutor
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLSocket
import javax.net.ssl.SSLSocketFactory

/** SMTP submission: one recipient, AUTH PLAIN/LOGIN, verified implicit TLS or STARTTLS. */
internal class Smtp(s: Options) : Sender {
    private val host = s.required("host")
    private val user = s.required("user")
    private val password = s.required("password")
    private val sender = mailbox(s.text("From") ?: s.text("from") ?: user)
    private val recipient = mailbox(s.text("To") ?: s.text("to") ?: user)
    private val subject = s.text("subject")
    private val configuredPort = s.text("port")?.toInt() ?: 0
    private val tls = s.flag("ssl", configuredPort != 587)
    private val startTls = s.flag("starttls", !tls)
    private val port = if (configuredPort != 0) configuredPort else if (tls) 465 else if (startTls) 587 else 25

    init {
        require(port in 1..65535 && !(tls && startTls))
        require(tls || startTls || (s.flag("allow_insecure") && host in setOf("127.0.0.1", "::1", "localhost")))
    }

    override fun send(message: Notice): String? {
        val title = subject ?: message.title.ifEmpty { "OpenPush" }
        require(title.none { it < ' ' || it == '\u007f' })
        Socket(Proxy.NO_PROXY).use { raw ->
            raw.connect(InetSocketAddress(host, port), 5000)
            raw.soTimeout = 15000
            // Socket SO_TIMEOUT only bounds reads. Close stalled writes as well.
            val timeout = deadlines.schedule({ raw.close() }, 30, TimeUnit.SECONDS)
            try {
                var session = Session(if (tls) secure(raw) else raw)
                session.expect(220)
                var capabilities = session.command("EHLO [127.0.0.1]", 250)
                if (startTls) {
                    require("STARTTLS" in capabilities)
                    session.command("STARTTLS", 220)
                    session = Session(secure(raw))
                    capabilities = session.command("EHLO [127.0.0.1]", 250)
                }
                val methods = capabilities.filter { it.startsWith("AUTH ") }.flatMap { it.split(' ') }
                when {
                    "PLAIN" in methods -> session.command("AUTH PLAIN " + b64("\u0000$user\u0000$password"), 235)
                    "LOGIN" in methods -> {
                        session.command("AUTH LOGIN", 334)
                        session.command(b64(user), 334)
                        session.command(b64(password), 235)
                    }
                    else -> throw IllegalArgumentException()
                }
                session.command("MAIL FROM:<$sender>", 250)
                session.command("RCPT TO:<$recipient>", 250, 251)
                session.command("DATA", 354)
                writeEmail(session.output, title, message)
                session.command(".", 250)
                // A dropped connection after the final 250 is not grounds to retry.
                runCatching { session.output.line("QUIT"); session.output.flush() }
            } finally {
                timeout.cancel(false)
            }
        }
        return null
    }

    private fun secure(raw: Socket): SSLSocket {
        val factory = SSLSocketFactory.getDefault() as SSLSocketFactory
        val socket = factory.createSocket(raw, host, port, true) as SSLSocket
        socket.sslParameters = socket.sslParameters.apply { endpointIdentificationAlgorithm = "HTTPS" }
        socket.startHandshake()
        return socket
    }

    private class Session(socket: Socket) {
        val output = BufferedOutputStream(socket.getOutputStream())
        private val input = BufferedInputStream(socket.getInputStream())

        fun command(value: String, vararg codes: Int): List<String> {
            output.line(value)
            output.flush()
            return expect(*codes)
        }

        fun expect(vararg codes: Int): List<String> {
            val values = mutableListOf<String>()
            do {
                require(values.size < 64)
                val line = buildString {
                    while (true) {
                        val byte = input.read()
                        require(byte >= 0 && length < 2048)
                        if (byte == 13) {
                            require(input.read() == 10)
                            break
                        }
                        append(byte.toChar())
                    }
                }
                require(line.length >= 3 && line.take(3).toInt() in codes)
                val separator = line.getOrNull(3) ?: ' '
                require(separator == '-' || separator == ' ')
                values.add(line.drop(4).trim().uppercase(Locale.ROOT))
            } while (separator == '-')
            return values
        }
    }

    private fun writeEmail(out: OutputStream, title: String, m: Notice) = with(out) {
        line("From: $sender")
        line("To: $recipient")
        line("Subject: " + encodedSubject(title))
        line("Date: " + DateTimeFormatter.RFC_1123_DATE_TIME.format(ZonedDateTime.now()))
        line("Message-ID: <" + cid() + ">")
        line("MIME-Version: 1.0")
        val body = m.text.ifEmpty { m.title }
        if (m.images.isEmpty()) {
            textPart("plain", body)
        } else {
            val alt = "alt-" + UUID.randomUUID()
            val rel = "rel-" + UUID.randomUUID()
            val sources = m.images.map {
                when (it) {
                    is Picture.Inline -> "cid:" + cid()
                    is Picture.Remote -> it.url
                    else -> throw UnsupportedContent("Unsupported SMTP image")
                }
            }
            line("Content-Type: multipart/alternative; boundary=\"$alt\"")
            line()
            line("--$alt")
            textPart("plain", body)
            line("--$alt")
            val related = m.images.any { it is Picture.Inline }
            if (related) {
                line("Content-Type: multipart/related; boundary=\"$rel\"")
                line()
                line("--$rel")
            }
            textPart("html", "<html><body>" + htmlBody(m, sources, "Image") + "</body></html>")
            m.images.forEachIndexed { i, image ->
                if (image is Picture.Inline) {
                    line("--$rel")
                    line("Content-Type: " + image.mime)
                    line("Content-ID: <" + sources[i].removePrefix("cid:") + ">")
                    line("Content-Disposition: inline; filename=\"" + image.filename(i) + "\"")
                    encodedBody(image.bytes)
                }
            }
            if (related) line("--$rel--")
            line("--$alt--")
        }
    }

    private companion object {
        val deadlines = ScheduledThreadPoolExecutor(1) { r -> Thread(r, "OpenPush SMTP timeout").apply { isDaemon = true } }
            .apply { removeOnCancelPolicy = true }

        fun mailbox(value: String) = value.also {
            require(it.length <= 254 && it.matches(Regex("[A-Za-z0-9_+.%'-]+@[A-Za-z0-9.-]+")))
        }

        fun cid() = UUID.randomUUID().toString() + "@openpush.invalid"
        fun b64(value: String): String = Base64.getEncoder().encodeToString(value.toByteArray())
        fun OutputStream.line(text: String = "") = write((text + "\r\n").toByteArray(Charsets.US_ASCII))
        fun OutputStream.textPart(type: String, body: String) {
            line("Content-Type: text/$type; charset=UTF-8")
            encodedBody(body.toByteArray())
        }

        fun OutputStream.encodedBody(bytes: ByteArray) {
            line("Content-Transfer-Encoding: base64")
            line()
            // Stream attachments rather than materializing an additional Base64 copy.
            val sink = object : FilterOutputStream(this) {
                override fun close() = Unit
                override fun write(b: ByteArray, off: Int, len: Int) = out.write(b, off, len)
            }
            Base64.getMimeEncoder().wrap(sink).use { it.write(bytes) }
            line()
        }

        fun encodedSubject(value: String): String {
            if (value.length <= 66 && value.all { it in ' '..'~' } && "=?" !in value) return value
            val chunks = mutableListOf<String>()
            var start = 0
            while (start < value.length) {
                var end = minOf(value.length, start + 42)
                while (value[end - 1].isHighSurrogate() || value.substring(start, end).toByteArray().size > 42) end--
                chunks.add("=?UTF-8?B?" + b64(value.substring(start, end)) + "?=")
                start = end
            }
            return chunks.joinToString("\r\n ")
        }
    }
}
