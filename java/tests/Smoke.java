import com.sun.net.httpserver.HttpServer;
import dev.openpush.OpenPush;
import org.json.JSONObject;
import sample.Notify;
import sample.NotifyKt;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import static java.nio.charset.StandardCharsets.UTF_8;

public class Smoke {
    private static final String PNG =
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=";

    static void expect(boolean ok) { if (!ok) throw new AssertionError(); }

    static void rejected(OpenPush client, String... images) throws Exception {
        try {
            client.send("", "demo\0test", images);
            throw new AssertionError("Expected failure");
        } catch (IOException expected) {
            expect(expected.getCause() == null);
            expect(!expected.getMessage().contains("private-secret"));
        }
    }

    public static void main(String[] args) throws Exception {
        AtomicInteger calls = new AtomicInteger();
        AtomicReference<Throwable> failure = new AtomicReference<>();
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/", request -> {
            try {
                int index = calls.incrementAndGet();
                expect("POST".equals(request.getRequestMethod()));
                JSONObject payload = new JSONObject(new String(request.getRequestBody().readAllBytes(), UTF_8));
                var segments = payload.getJSONArray("message");
                var content = segments.getJSONObject(0).getJSONObject("data").getString("text");
                if (index <= 3) {
                    expect("/base/send_group_msg".equals(request.getRequestURI().getPath()));
                    expect("Bearer test-token".equals(request.getRequestHeaders().getFirst("Authorization")));
                    expect(payload.getLong("group_id") == 123);
                    expect(index < 3 ? content.equals("Login page\n\nReady for review") : content.equals("登录页 🟢\n\n完成 \"ok\""));
                    expect(segments.length() == 2);
                    expect(segments.getJSONObject(1).getJSONObject("data").getString("file").equals("base64://" + PNG));
                } else {
                    expect("/send_private_msg".equals(request.getRequestURI().getPath()));
                    expect(request.getRequestHeaders().getFirst("Authorization") == null);
                    expect(payload.getLong("user_id") == 456 && content.equals("demo\0test"));
                }
                String ok = "{\"status\":\"ok\",\"retcode\":0,\"data\":{\"message_id\":42}}";
                String answer = switch (index) {
                    case 1,2,3,6,10 -> ok;
                    case 12 -> ok.replace(":0,",":0.0,");
                    case 13 -> ok.replace(":42",":42.0");
                    case 4 -> "{\"status\":\"ok\",\"retcode\":0,\"data\":{\"message_id\":\"😀\\\"abc\"}}";
                    case 5 -> "{\"status\":\"failed\",\"retcode\":100,\"msg\":\"private-secret\"}";
                    case 7 -> ok.replace(":0,",":\"0\",");
                    case 8 -> ok.replace(":42",":null");
                    case 9 -> ok + " ".repeat(1024*1024);
                    default -> "invalid";
                };
                if (index == 6) request.getResponseHeaders().set("Location","/redirect-must-not-be-followed");
                byte[] bytes = answer.getBytes(UTF_8);
                request.sendResponseHeaders(index == 6 ? 307 : index == 10 ? 503 : 200, bytes.length);
                request.getResponseBody().write(bytes);
            } catch (Throwable t) {
                failure.set(t);
                t.printStackTrace();
            } finally { request.close(); }
        });
        server.start();
        try {
            String url = "http://127.0.0.1:" + server.getAddress().getPort();
            String groupUrl = url + "/base/";
            expect(Notify.review(groupUrl,"123","test-token",PNG).get(10,TimeUnit.SECONDS).messageId().equals("42"));
            expect(NotifyKt.notifyReview(groupUrl,"123","test-token","data:image/png;base64,"+PNG)
                    .get(10,TimeUnit.SECONDS).getMessageId().equals("42"));
            var group = OpenPush.oneBotGroup(groupUrl, "123", "test-token");
            var dm = OpenPush.oneBotPrivate(url, "456", null);
            var result = group.send("登录页 🟢", "完成 \"ok\"", "base64://"+PNG);
            expect(result.provider().equals("onebotv11") && result.state().equals("accepted"));
            expect(dm.send("demo\0test").messageId().equals("😀\"abc"));
            for (int i=0; i<9; i++) rejected(dm);
            rejected(group, "not-base64");
            rejected(group, "data:image/jpeg;base64,"+PNG);
            for (String invalid : new String[] {"http://example.invalid", "https://x@host/", "https://example.invalid?secret",
                    "https://example.invalid#frag", "https://host:65536","http://localhost.evil", "https://host:"}) {
                try { OpenPush.oneBotGroup(invalid,"123","private-secret"); throw new AssertionError(invalid); }
                catch (IllegalArgumentException expected) { expect(expected.getCause()==null); }
            }
            try { OpenPush.oneBotGroup(groupUrl,"123","private-secret\nHeader"); throw new AssertionError(); }
            catch (IllegalArgumentException expected) { expect(expected.getCause()==null); }
            expect(calls.get()==13);
            expect(result.getMessageId().equals(result.messageId()));
            expect(result.provider().equals(result.getProvider()) && result.getState().equals(result.state()));
            expect(OpenPush.oneBotGroup(groupUrl, "123") != null);
            expect(OpenPush.oneBotPrivate(url, "456") != null);
            try { group.send(null); throw new AssertionError(); }
            catch (IOException expected) { expect(expected.getCause()==null); }
            try { OpenPush.oneBotPrivate(url, "9223372036854775808"); throw new AssertionError(); }
            catch (IllegalArgumentException expected) { expect(expected.getCause()==null); }
            expect(calls.get()==13);
            if (failure.get()!=null) throw new AssertionError(failure.get());
            System.out.println("PASS: Java + Kotlin direct sendAsync, group image, private, UTF-8, rejected/invalid/large responses, no redirects, no external requests.");
        } finally { server.stop(0); }
    }
}
