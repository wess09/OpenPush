import dev.openpush.OpenPush;
import org.json.JSONArray;
import org.json.JSONObject;

import javax.net.ssl.*;
import java.io.*;
import java.net.*;
import java.nio.file.*;
import java.security.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.regex.Pattern;

import static java.nio.charset.StandardCharsets.*;

/** Real TLS sockets on loopback only. A short-lived test certificate is trusted in this JVM only. */
public final class SocketContracts {
    private static final String CRLF = "\r\n";
    private static SSLContext tls;

    private static void check(boolean condition, String detail) {
        if (!condition) throw new AssertionError(detail);
    }

    private static SSLContext testContext() throws Exception {
        var directory = Files.createTempDirectory("openpush-test-");
        var store = directory.resolve("loopback.p12");
        var password = UUID.randomUUID().toString();
        try {
            var tool = Path.of(System.getProperty("java.home"), "bin",
                File.separatorChar == '\\' ? "keytool.exe" : "keytool");
            var command = new ProcessBuilder(tool.toString(), "-genkeypair", "-alias", "test",
                "-keystore", store.toString(), "-storetype", "PKCS12", "-storepass", password,
                "-keyalg", "RSA", "-keysize", "2048", "-dname", "CN=localhost",
                "-ext", "SAN=ip:127.0.0.1,dns:localhost", "-validity", "1", "-noprompt");
            var child = command.inheritIO().start();
            check(child.waitFor() == 0, "self-signed loopback certificate");
            var keys = KeyStore.getInstance(store.toFile(), password.toCharArray());
            var km = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm());
            km.init(keys, password.toCharArray());
            var tm = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
            tm.init(keys);
            var context = SSLContext.getInstance("TLS");
            context.init(km.getKeyManagers(), tm.getTrustManagers(), new SecureRandom());
            // OkHttp constructs its own TrustManagerFactory; expose just the certificate.
            var manager = KeyStore.getInstance(KeyStore.getDefaultType());
            manager.load(null, null);
            manager.setCertificateEntry("test", keys.getCertificate("test"));
            var path = directory.resolve("trust.p12");
            try (var out = Files.newOutputStream(path)) { manager.store(out, password.toCharArray()); }
            directory.toFile().deleteOnExit();
            path.toFile().deleteOnExit();
            System.setProperty("javax.net.ssl.trustStore", path.toString());
            System.setProperty("javax.net.ssl.trustStorePassword", password);
            return context;
        } finally {
            Files.deleteIfExists(store);
            directory.toFile().deleteOnExit();
        }
    }

    private static SSLSocket secure(Socket raw) throws Exception {
        var socket = (SSLSocket)tls.getSocketFactory().createSocket(raw, "127.0.0.1", raw.getPort(), false);
        socket.setUseClientMode(false);
        socket.startHandshake();
        return socket;
    }

    private static String readLine(Socket s) throws IOException {
        var in = s.getInputStream();
        var buf = new StringBuilder();
        for (int n = 0; n < 8192; n++) {
            int value = in.read();
            if (value < 0) throw new EOFException();
            if (value == 13) {
                check(in.read() == 10, "bad CRLF");
                return buf.toString();
            }
            buf.append((char)value);
        }
        throw new IOException("overlong line");
    }

    private static void reply(Socket s, String line) throws IOException {
        s.getOutputStream().write((line + CRLF).getBytes(US_ASCII));
        s.getOutputStream().flush();
    }

    private static void expect(Socket s, String value) throws IOException {
        check(readLine(s).equals(value), "unexpected SMTP command");
    }

    private static void validateEmail(String mime, JSONObject req) {
        var headers = req.getJSONObject("headers");
        for (String key : headers.keySet()) {
            check(mime.contains(key + ": " + headers.getString(key) + CRLF), "email " + key);
        }
        var parts = Pattern.compile("Content-Transfer-Encoding: base64\\r\\n\\r\\n([a-zA-Z0-9+/=\\r\\n]+)")
            .matcher(mime);
        check(parts.find(), "plain body");
        var decoded = Base64.getMimeDecoder();
        check(new String(decoded.decode(parts.group(1)), UTF_8).equals(req.getString("plain")), "plain text");
        if (req.has("html")) {
            check(parts.find(), "HTML body");
            var html = new String(decoded.decode(parts.group(1)), UTF_8);
            var files = req.getJSONArray("files");
            String wanted = req.getString("html");
            for (int i=0; i<files.length(); i++) {
                var file = files.getJSONObject(i);
                var match = Pattern.compile("Content-ID: (<[^>]+>)\\r\\n").matcher(mime);
                check(match.find(), "missing Content-ID");
                String cid = match.group(1);
                wanted = wanted.replace(file.getString("cid").replaceAll("[<>]", ""), cid.substring(1,cid.length()-1));
                check(mime.contains("Content-Type: " + file.getString("mime") + CRLF), "attachment MIME");
                check(mime.contains("inline; filename=\"" + file.getString("filename") + "\""), "attachment name");
                check(parts.find() && Arrays.equals(decoded.decode(parts.group(1)), decoded.decode(file.getString("base64"))),
                    "attachment content");
            }
            check(html.equals(wanted), "HTML body or related link");
        }
        check(!parts.find(), "unexpected MIME part");
    }

    private static void smtp(Socket raw, JSONObject req, JSONObject options) throws Exception {
        boolean startTls = req.getString("tls").equals("starttls");
        var socket = startTls ? raw : secure(raw);
        reply(socket, "220 ready");
        check(readLine(socket).startsWith("EHLO "), "EHLO expected");
        if (startTls) {
            reply(socket, "250-loopback\r\n250 STARTTLS");
            expect(socket, "STARTTLS");
            reply(socket, "220 TLS now");
            socket = secure(raw);
            check(readLine(socket).startsWith("EHLO "), "EHLO after STARTTLS");
        }
        String user = req.getString("username"), password = options.getString("password");
        if (startTls) {
            reply(socket, "250-loopback\r\n250 AUTH LOGIN");
            expect(socket, "AUTH LOGIN");
            reply(socket, "334 VXNlcm5hbWU6");
            expect(socket, Base64.getEncoder().encodeToString(user.getBytes(UTF_8)));
            reply(socket, "334 UGFzc3dvcmQ6");
            expect(socket, Base64.getEncoder().encodeToString(password.getBytes(UTF_8)));
        } else {
            reply(socket, "250-loopback\r\n250 AUTH PLAIN LOGIN");
            expect(socket, "AUTH PLAIN " + Base64.getEncoder().encodeToString(("\0"+user+"\0"+password).getBytes(UTF_8)));
        }
        reply(socket, "235 authenticated");
        var headers = req.getJSONObject("headers");
        expect(socket, "MAIL FROM:<"+headers.getString("From")+">");
        reply(socket, "250 ok");
        expect(socket, "RCPT TO:<"+headers.getString("To")+">");
        reply(socket, "250 ok");
        expect(socket, "DATA");
        reply(socket, "354 send message");
        var data = new StringBuilder();
        for (String line; !(line=readLine(socket)).equals(".");) data.append(line).append(CRLF);
        validateEmail(data.toString(), req);
        reply(socket, req.getJSONObject("response").getBoolean("rejected") ? "550 rejected" : "250 accepted");
    }

    private static void wsReply(Socket socket, JSONObject frame) throws IOException {
        byte[] bytes = frame.toString().getBytes(UTF_8);
        var out = new DataOutputStream(socket.getOutputStream());
        out.writeByte(0x81);
        if (bytes.length < 126) out.writeByte(bytes.length);
        else { out.writeByte(126); out.writeShort(bytes.length); }
        out.write(bytes);
        out.flush();
    }

    private static void websocket(Socket raw, JSONObject req) throws Exception {
        var socket = secure(raw);
        var headers = new TreeMap<String,String>(String.CASE_INSENSITIVE_ORDER);
        check(readLine(socket).equals("GET "+URI.create(req.getString("url")).getPath()+" HTTP/1.1"), "WS path");
        for (String line; !(line=readLine(socket)).isEmpty();) {
            String[] item = line.split(": ",2);
            headers.put(item[0],item[1]);
        }
        check(req.getJSONObject("headers").getString("Authorization").equals(headers.get("Authorization")), "WS auth");
        var key = headers.get("Sec-WebSocket-Key")+"258EAFA5-E914-47DA-95CA-C5AB0DC85B11";
        String accept = Base64.getEncoder().encodeToString(MessageDigest.getInstance("SHA-1").digest(key.getBytes(US_ASCII)));
        reply(socket, "HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Accept: "+accept+CRLF);
        var in = new DataInputStream(socket.getInputStream());
        check(in.readUnsignedByte()==0x81, "expected single text frame");
        int size = in.readUnsignedByte();
        check((size & 128) != 0, "masked client payload");
        size &= 127;
        if (size==126) size = in.readUnsignedShort();
        else check(size < 126, "fixture payload size");
        byte[] mask = in.readNBytes(4), body = in.readNBytes(size);
        for (int i=0;i<size;i++) body[i] ^= mask[i%4];
        var actual = new JSONObject(new String(body,UTF_8));
        var echo = actual.getString("echo");
        check(echo.matches("[a-f0-9]{32}") && req.getJSONObject("json").put("echo",echo).similar(actual), "WS action");
        // A mismatched response must not succeed or reject this action.
        wsReply(socket, new JSONObject("{\"status\":\"failed\",\"echo\":\"other\"}"));
        wsReply(socket, req.getJSONObject("response").getJSONObject("json").put("echo",echo));
    }

    private static void verify(JSONObject row) throws Exception {
        var settings = row.getJSONObject("options").toMap();
        var message = row.getJSONObject("message");
        var images = message.getJSONArray("images").toList().toArray(new String[0]);
        var requests = row.getJSONArray("requests");
        boolean ws = row.getString("provider").equals("onebotv11");
        try (var mock = new ServerSocket(0,1,InetAddress.getByName("127.0.0.1"))) {
            mock.setSoTimeout(8000);
            if (ws) settings.put("endpoint","wss://127.0.0.1:"+mock.getLocalPort()+"/ws");
            else {
                settings.put("host","127.0.0.1");
                settings.put("port",mock.getLocalPort());
                if (requests.length()>0 && requests.getJSONObject(0).getString("tls").equals("starttls")) {
                    settings.put("ssl",false);
                }
            }
            var server = new FutureTask<Void>(() -> {
                try (var socket = mock.accept()) {
                    socket.setSoTimeout(8000);
                    var request = requests.getJSONObject(0);
                    if (ws) websocket(socket,request);
                    else smtp(socket,request,row.getJSONObject("options"));
                }
                return null;
            });
            if (requests.length()>0) new Thread(server, "OpenPush test service").start();
            boolean accepted;
            try {
                var client = OpenPush.forProvider(row.getString("provider"),settings);
                var receipt = client.send(message.getString("title"),message.getString("text"),images);
                if (ws) check("42".equals(receipt.messageId()),"WS receipt");
                accepted = receipt.state().equals("accepted");
            } catch(IOException|IllegalArgumentException e) {
                check(e.getCause()==null && !e.getMessage().contains("fixture"),"error privacy");
                accepted = false;
            }
            if (requests.length()>0) server.get(10,TimeUnit.SECONDS);
            else {
                mock.setSoTimeout(100);
                try (var unused = mock.accept()) { throw new AssertionError("invalid request connected"); }
                catch (SocketTimeoutException expected) {}
            }
            check(accepted == row.getString("outcome").equals("accepted"),row.getString("name"));
        }
    }

    public static void main(String[] args) throws Exception {
        tls = testContext();
        SSLContext.setDefault(tls);
        var rows = new JSONArray(Files.readString(Path.of(args[0])));
        int n=0;
        for (int i=0;i<rows.length();i++) {
            var row = rows.getJSONObject(i);
            String name = row.getString("name");
            if (name.startsWith("smtp.") || name.equals("onebotv11.websocket")) {
                verify(row);
                n++;
            }
        }
        check(n>0,"missing TLS fixtures");
        System.out.println("PASS: "+n+" SMTP and OneBot WSS cases, loopback TLS only.");
    }
}
