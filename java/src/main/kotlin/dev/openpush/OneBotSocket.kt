package dev.openpush

import okhttp3.Dispatcher
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import org.json.JSONObject
import java.io.IOException
import java.net.Proxy
import java.util.UUID
import java.util.concurrent.CompletableFuture
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/** A single outbound OneBot action. Never subscribe to events or replay an uncertain send. */
internal object OneBotSocket {
    private val client = OkHttpClient.Builder()
        .dispatcher(Dispatcher(Executors.newCachedThreadPool { r ->
            Thread(r, "OpenPush OneBot").apply { isDaemon = true }
        }))
        .proxy(Proxy.NO_PROXY)
        .retryOnConnectionFailure(false)
        .followRedirects(false)
        .followSslRedirects(false)
        .connectTimeout(5, TimeUnit.SECONDS)
        .writeTimeout(15, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .build()

    fun call(endpoint: String, headers: Map<String, String>, action: String, params: JSONObject): JSONObject {
        val echo = UUID.randomUUID().toString().replace("-", "")
        val payload = json("action" to action, "params" to params, "echo" to echo).toString()
        // OkHttp's WebSocket queue has a 16 MiB limit.
        requireContent(payload.toByteArray().size <= 16 * MIB, "OneBot WebSocket message exceeds 16 MiB")
        val request = Request.Builder().url(endpoint).apply {
            for ((key, value) in headers) header(key, value)
        }.build()
        val result = CompletableFuture<JSONObject>()
        val socket = client.newWebSocket(request, object : WebSocketListener() {
            private var frames = 0
            private fun fail() { result.completeExceptionally(IOException()) }

            override fun onOpen(webSocket: WebSocket, response: Response) {
                if (!webSocket.send(payload)) fail()
            }
            override fun onMessage(webSocket: WebSocket, text: String) {
                if (result.isDone) return
                if (++frames > 64 || text.length > MIB || text.toByteArray().size > MIB) return fail()
                try {
                    val reply = Reply(200, text).json()
                    if (reply.opt("echo") == echo) result.complete(reply)
                } catch (_: Exception) {
                    fail()
                }
            }
            override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
                if (bytes.size > MIB) fail() else onMessage(webSocket, bytes.utf8())
            }
            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) = fail()
            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) = fail()
        })
        try {
            return result.get(20, TimeUnit.SECONDS)
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
            throw IOException()
        } finally {
            socket.cancel()
        }
    }
}
