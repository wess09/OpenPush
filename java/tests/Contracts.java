import dev.openpush.OpenPush;
import dev.openpush.UnsupportedContent;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.*;
import java.net.*;
import java.nio.file.*;
import java.util.*;
import java.util.regex.Pattern;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import static java.nio.charset.StandardCharsets.*;

/** Runs in a separate JVM. All HTTP and HTTPS traffic terminates in this in-memory fixture. */
public final class Contracts {
    static JSONObject fixture;
    static int calls;
    static final String CRLF = "\r\n";

    static void check(boolean ok, String detail) {
        if (!ok) throw new AssertionError(fixture.getString("name") + ": " + detail);
    }

    static Map<String, String> params(String form) {
        var values = new HashMap<String, String>();
        if (form != null && !form.isEmpty()) for (String entry : form.split("&")) {
            String[] item = entry.split("=", 2);
            values.put(URLDecoder.decode(item[0], UTF_8), URLDecoder.decode(item.length == 1 ? "" : item[1], UTF_8));
        }
        return values;
    }

    static void verifySignature(String key, String input, String expected) throws Exception {
        var mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(key.getBytes(UTF_8), "HmacSHA256"));
        check(Base64.getEncoder().encodeToString(mac.doFinal(input.getBytes(UTF_8))).equals(expected), "signature");
    }

    static void url(URL actual, String expectedText) throws Exception {
        var expected = URI.create(expectedText);
        check(expected.getScheme().equals(actual.getProtocol()), "scheme");
        check(expected.getRawAuthority().equals(actual.getAuthority()), "host");
        check(expected.getRawPath().equals(actual.getPath()) ||
            ("/".equals(expected.getRawPath()) && actual.getPath().isEmpty()), "path");
        var expectedParams = params(expected.getRawQuery());
        var actualParams = params(actual.getQuery());
        if (fixture.getString("name").equals("dingtalk.signed_url")) {
            var key = fixture.getJSONObject("options").getString("secret");
            var stamp = actualParams.remove("timestamp");
            check(stamp != null && stamp.matches("[0-9]{13}"), "millisecond timestamp");
            verifySignature(key, stamp + "\n" + key, actualParams.remove("sign"));
            expectedParams.remove("timestamp");
            expectedParams.remove("sign");
        }
        check(actualParams.equals(expectedParams), "query");
    }

    static void verifyJson(JSONObject actual, JSONObject expected) throws Exception {
        var fields = new HashSet<>(expected.keySet());
        fields.stream().filter(expected::isNull).forEach(expected::remove);
        if (fixture.getString("name").equals("lark.signed_image")) {
            String stamp = actual.getString("timestamp");
            check(stamp.matches("[0-9]{10}"), "second timestamp");
            String key = fixture.getJSONObject("options").getString("sign");
            verifySignature(stamp + "\n" + key, "", actual.getString("sign"));
            for (String k : List.of("timestamp", "sign")) { expected.remove(k); actual.remove(k); }
        }
        check(expected.similar(actual), "JSON payload");
    }

    static String attribute(String headers, String key) {
        var fields = Pattern.compile("; " + key + "=\"([^\"]+)\"").matcher(headers);
        return fields.find() ? fields.group(1) : null;
    }

    static void verifyForm(JSONObject req, String type, byte[] bytes) throws Exception {
        var form = new HashMap<String,String>();
        var files = new JSONObject();
        if (req.has("files")) {
            check(type.startsWith("multipart/form-data; boundary="), "multipart header");
            String boundary = type.substring(type.indexOf('=') + 1);
            String multipart = new String(bytes, ISO_8859_1);
            for (String part : multipart.split(Pattern.quote("--" + boundary))) {
                if (part.isEmpty() || part.equals("--\r\n")) continue;
                int marker = part.indexOf(CRLF + CRLF);
                check(marker > 0 && part.endsWith(CRLF), "part delimiters");
                String headers = part.substring(0, marker);
                String name = attribute(headers,"name"), filename = attribute(headers,"filename");
                byte[] data = part.substring(marker + 4, part.length() - 2).getBytes(ISO_8859_1);
                if (filename == null) form.put(name, new String(data,UTF_8));
                else {
                    String mime = headers.split("Content-Type: ")[1].split(CRLF)[0];
                    files.put(name,new JSONObject().put("filename",filename).put("mime",mime)
                        .put("base64",Base64.getEncoder().encodeToString(data)));
                }
            }
            check(req.getJSONObject("files").similar(files), "multipart names, media types and bytes");
        } else {
            check(type.startsWith("application/x-www-form-urlencoded"), "form content type");
            form.putAll(params(new String(bytes,UTF_8)));
        }
        var expected = req.getJSONObject("form");
        check(form.keySet().equals(expected.keySet()), "form keys");
        for (String key : expected.keySet()) {
            if (key.equals("media")) check(new JSONArray(form.get(key)).similar(new JSONArray(expected.getString(key))),"media order");
            else if (key.equals("payload_json")) verifyJson(new JSONObject(form.get(key)),new JSONObject(expected.getString(key)));
            else check(expected.get(key).toString().equals(form.get(key)), "form value: " + key);
        }
    }

    static class Fake extends HttpURLConnection {
        final ByteArrayOutputStream sent = new ByteArrayOutputStream();
        JSONObject response;
        Fake(URL url) { super(url); }
        public void connect() {}
        public void disconnect() {}
        public boolean usingProxy() { return false; }
        public OutputStream getOutputStream() { return sent; }
        public int getResponseCode() {
            try {
                var queue = fixture.getJSONArray("requests");
                check(calls < queue.length(), "unexpected request");
                var request = queue.getJSONObject(calls++);
                check(request.getString("method").equals(getRequestMethod()),"method");
                check(!getInstanceFollowRedirects() && getConnectTimeout() > 0 && getReadTimeout() > 0,"transport policy");
                url(getURL(),request.getString("url"));
                var headers = request.getJSONObject("headers");
                if (fixture.getString("provider").equals("gotify")) {
                    check(fixture.getJSONObject("options").getString("token").equals(getRequestProperty("X-Gotify-Key")), "Gotify header auth");
                }
                for (String key : headers.keySet()) {
                    String value = getRequestProperty(key);
                    if (key.equalsIgnoreCase("Content-Type")) value = value.split(";")[0];
                    check(headers.getString(key).equals(value),"header: " + key);
                }
                if (request.has("json")) verifyJson(new JSONObject(sent.toString(UTF_8)),request.getJSONObject("json"));
                else if (request.has("form")) verifyForm(request,getRequestProperty("Content-Type"),sent.toByteArray());
                else check(sent.size()==0,"unexpected request body");
                response = request.getJSONObject("response");
                return response.getInt("status");
            } catch (Exception e) { throw new AssertionError(fixture.getString("name") + ": request shape",e); }
        }
        public InputStream getInputStream() {
            return new ByteArrayInputStream(response.getJSONObject("json").toString().getBytes(UTF_8));
        }
    }

    static void orderedTelegram() throws Exception {
        fixture = new JSONObject("""
            {"name":"telegram.ordered","provider":"telegram","requests":[{
            "method":"POST","url":"https://api.telegram.org/bot123:fixture/sendRichMessage","headers":{},
            "json":{"chat_id":"456","rich_message":{"blocks":[
              {"type":"paragraph","text":"Before"},
              {"type":"photo","photo":{"type":"photo","media":"https://cdn.example.invalid/a.png"}},
              {"type":"paragraph","text":"After"}
            ]}},"response":{"status":200,"json":{"ok":true,"result":{"message_id":47}}}}]}
            """);
        calls=0;
        var telegram=OpenPush.telegram("123:fixture","456");
        var receipt=telegram.sendRichAsync(OpenPush.Block.text("Before"),
            OpenPush.Block.image("https://cdn.example.invalid/a.png"),OpenPush.Block.text("After")).get();
        check(calls==1 && receipt.messageId().equals("47"), "ordered Telegram receipt");
        try { OpenPush.Block.image("http://example.invalid/a.png"); throw new AssertionError(); }
        catch(IllegalArgumentException expected) {}
        try { telegram.sendRich(); throw new AssertionError(); }
        catch(UnsupportedContent expected) {}
        check(calls==1,"invalid rich message must not be sent");
    }

    public static void main(String[] args) throws Exception {
        var cases = new JSONArray(Files.readString(Path.of(args[0])));
        var errors = new JSONArray(Files.readString(Path.of(args[0]).resolveSibling("provider-errors.json")));
        var originals = new HashMap<String,JSONObject>();
        for(int i=0;i<cases.length();i++) {
            var row=cases.getJSONObject(i);
            originals.put(row.getString("name"),row);
        }
        for(int i=0;i<errors.length();i++) {
            var probe=errors.getJSONObject(i);
            String key=probe.getString("case");
            var row=new JSONObject(originals.get(key).toString());
            var requests=row.getJSONArray("requests");
            requests.getJSONObject(requests.length()-1).put("response",probe.getJSONObject("response"));
            cases.put(row.put("name",key+".rejection").put("outcome",probe.getString("outcome")));
        }
        URL.setURLStreamHandlerFactory(protocol -> {
            if (!protocol.equals("http") && !protocol.equals("https")) return null;
            return new URLStreamHandler() {
                public URLConnection openConnection(URL url) { return new Fake(url); }
                protected URLConnection openConnection(URL url, Proxy proxy) {
                    if (proxy != Proxy.NO_PROXY) throw new AssertionError("ambient proxy");
                    return openConnection(url);
                }
            };
        });
        int count=0;
        var failed = new ArrayList<String>();
        for (int i=0;i<cases.length();i++) {
            fixture=cases.getJSONObject(i);
            String name=fixture.getString("name");
            if (name.startsWith("smtp.") || name.equals("onebotv11.websocket")) continue;
            if (args.length > 1 && !name.matches(args[1])) continue;
            if (name.equals("lark.missing_legacy_options")) {
                // Kotlin accepts an unsigned bot with no keyword; verify the same request as lark.text.
                var text = cases.toList().stream().map(x -> new JSONObject((Map<?, ?>)x))
                    .filter(x -> x.getString("name").equals("lark.text")).findFirst().orElseThrow();
                check(fixture.getJSONObject("message").similar(text.getJSONObject("message")), "equivalent input");
                fixture.put("requests",text.getJSONArray("requests")).put("outcome","accepted");
            }
            calls=0;
            String outcome;
            try {
                try {
                    var client=OpenPush.forProvider(fixture.getString("provider"),fixture.getJSONObject("options").toMap());
                    var message=fixture.getJSONObject("message");
                    var images=message.getJSONArray("images").toList().toArray(new String[0]);
                    var receipt=client.send(message.getString("title"),message.getString("text"),images);
                    check(receipt.state().equals("accepted"),"receipt");
                    outcome="accepted";
                } catch(UnsupportedContent ex) { outcome="unsupported"; }
                catch(IOException|IllegalArgumentException ex) {
                    check(ex.getCause()==null && !ex.getMessage().contains("fixture-"),"error privacy");
                    outcome="error";
                }
                String expected=fixture.getString("outcome");
                check(outcome.equals(expected),"expected " + expected + ", got " + outcome);
                check(calls==fixture.getJSONArray("requests").length(),"expected call count");
                count++;
            } catch(AssertionError e) {
                failed.add(name);
                System.err.println(e.getMessage());
            }
        }
        if (count==0 || !failed.isEmpty()) throw new AssertionError("Passed: "+count+", failed: "+failed);
        orderedTelegram();
        System.out.println("PASS: "+count+" isolated HTTP cases (Lark accepts missing optional keyword/sign) + ordered Telegram.");
    }
}
