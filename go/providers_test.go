package openpush

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"net/mail"
	"net/url"
	"os"

	"reflect"
	"strings"
	"testing"

	"github.com/gorilla/websocket"
)

type contractCase struct {
	Name, Provider, Outcome string
	Options                 Options
	Message                 Message
	Requests                []wire
}
type wire struct {
	Method, URL, Host, TLS, Plain, HTML string
	Port                                int
	Headers                             map[string]string
	JSON, Form                          object
	Files                               any
	Response                            struct {
		Status   int
		JSON     object
		Rejected bool
	}
}

func cases(t *testing.T) []contractCase {
	t.Helper()
	path := contractPath()
	raw, err := os.ReadFile(path)
	if os.IsNotExist(err) && os.Getenv("OPENPUSH_CONTRACT") == "" {
		t.Skip("shared repository fixture not packaged with the standalone module")
	}
	var rows []contractCase
	if err != nil || json.Unmarshal(raw, &rows) != nil || len(rows) < 126 {
		t.Fatal("missing provider fixtures")
	}
	return rows
}

func TestProviderContract(t *testing.T) {
	if len(Providers()) != 19 {
		t.Fatal("missing provider")
	}
	for _, row := range cases(t) {
		t.Run(row.Name, func(t *testing.T) {
			if row.Name == "onebotv11.websocket" {
				testWS(t, row)
				return
			}
			// Older OnePush erroneously requires two empty keyword arguments.
			if row.Name == "lark.missing_legacy_options" {
				row.Outcome = "accepted"
				row.Requests = []wire{{Method: "POST", URL: row.Options.s("webhook"), JSON: object{"msg_type": "text", "content": object{"text": row.Message.Text}}}}
				row.Requests[0].Response.Status = 200
				row.Requests[0].Response.JSON = object{"code": 0}
			}
			runProviderCase(t, row)
		})
	}
}
func runProviderCase(t *testing.T, row contractCase) {
	c, e := NewClient(row.Provider, row.Options)
	count := 0
	var delivery Delivery
	next := func() wire {
		if count >= len(row.Requests) {
			t.Fatal("unexpected network request")
		}
		req := row.Requests[count]
		count++
		return req
	}
	if e == nil {
		c.tr.smtp = func(_ context.Context, env envelope) error {
			expected := next()
			msg, err := mail.ReadMessage(strings.NewReader(string(env.mail)))
			if err != nil || msg.Header.Get("Subject") != expected.Headers["Subject"] || msg.Header.Get("From") != expected.Headers["From"] || msg.Header.Get("To") != expected.Headers["To"] {
				t.Fatal("SMTP headers")
			}
			if expected.Host != env.host || asText(expected.Port) != env.port || env.startTLS != (expected.TLS == "starttls") || env.implicit != (expected.TLS == "implicit_tls") {
				t.Fatal("SMTP configuration")
			}
			if !strings.Contains(string(env.mail), base64.StdEncoding.EncodeToString([]byte(expected.Plain))) {
				t.Fatal("missing plain text")
			}
			if expected.HTML != "" && !strings.Contains(string(env.mail), "text/html") {
				t.Fatal("missing HTML")
			}
			if strings.Contains(expected.HTML, "cid:") && !strings.Contains(string(env.mail), "Content-ID: <") {
				t.Fatal("missing inline image")
			}
			if expected.Response.Rejected {
				return ErrUnconfirmed
			}
			return nil
		}
		c.tr.rt = fakeRoundTrip(func(req *http.Request) *http.Response {
			w := next()
			checkWire(t, row, req, w)
			b, _ := json.Marshal(w.Response.JSON)
			return reply(w.Response.Status, string(b))
		})
		delivery, e = c.Send(row.Message)
	}
	got := "accepted"
	if e != nil {
		got = "error"
		if errors.Is(e, ErrUnsupported) {
			got = "unsupported"
		}
		if strings.Contains(e.Error(), "fixture-") || strings.Contains(e.Error(), "https://") {
			t.Error("unsafe error")
		}
	}
	if got != row.Outcome || count != len(row.Requests) {
		t.Fatalf("outcome=%s (%v), calls=%d; expected %s and %d", got, e, count, row.Outcome, len(row.Requests))
	}
	if got == "accepted" && (delivery.Provider != c.tr.name || delivery.State != "accepted") {
		t.Fatal("invalid receipt")
	}
}

func checkWire(t *testing.T, row contractCase, r *http.Request, w wire) {
	t.Helper()
	if r.Method != w.Method {
		t.Fatal("method mismatch")
	}
	want, _ := url.Parse(w.URL)
	expected := want.Query()
	actual := r.URL.Query()
	if actual.Get("timestamp") != "" {
		stamp := actual.Get("timestamp")
		if actual.Get("sign") != signatureHMAC(row.Options.s("secret"), stamp+"\n"+row.Options.s("secret")) {
			t.Error("DingTalk signature mismatch")
		}
		expected.Set("timestamp", stamp)
		expected.Set("sign", actual.Get("sign"))
	}
	if r.URL.Scheme != want.Scheme || r.URL.Host != want.Host || strings.TrimRight(r.URL.Path, "/") != strings.TrimRight(want.Path, "/") || !reflect.DeepEqual(expected, actual) {
		t.Error("endpoint or query mismatch")
	}
	for k, v := range w.Headers {
		if r.Header.Get(k) != v {
			t.Error("header mismatch:", k)
		}
	}
	if w.JSON != nil {
		var body object
		if json.NewDecoder(r.Body).Decode(&body) != nil {
			t.Fatal("invalid JSON")
		}
		for k, v := range w.JSON {
			if v == nil {
				delete(w.JSON, k)
			}
		}
		switch row.Provider {
		case "lark", "feishu":
			if body["msg_type"] == "text" {
				w.JSON["content"] = object{"text": row.Message.Title + "\n\n" + row.Message.Text}
			}
			if stamp, ok := body["timestamp"].(string); ok {
				if body["sign"] != signatureHMAC(stamp+"\n"+row.Options.s("sign"), "") {
					t.Error("Feishu signature mismatch")
				}
				w.JSON["timestamp"], w.JSON["sign"] = stamp, body["sign"]
			}
		case "pushplus":
			w.JSON["channel"] = "wechat"
		}
		if !reflect.DeepEqual(body, w.JSON) {
			t.Error("JSON body mismatch")
		}
	}
	if w.Form != nil {
		if w.Files != nil {
			if e := r.ParseMultipartForm(1 << 20); e != nil {
				t.Fatal("invalid multipart request")
			}
			for k, v := range w.Files.(map[string]any) {
				part, header, e := r.FormFile(k)
				if e != nil {
					t.Fatal("file missing")
				}
				data, e := io.ReadAll(part)
				part.Close()
				fields := v.(map[string]any)
				if e != nil || header.Filename != fields["filename"] || header.Header.Get("Content-Type") != fields["mime"] || base64.StdEncoding.EncodeToString(data) != fields["base64"] {
					t.Error("file mismatch")
				}
			}
		} else if r.ParseForm() != nil {
			t.Fatal("invalid form")
		}
		if row.Name == "telegram.legacy_options" {
			w.Form["disable_web_page_preview"] = "true"
			if r.FormValue("token") != "" {
				t.Error("leaked path credential into body")
			}
		}
		for k, v := range w.Form {
			if k == "media" || k == "payload_json" {
				var a, b any
				if json.Unmarshal([]byte(r.FormValue(k)), &a) != nil || json.Unmarshal([]byte(v.(string)), &b) != nil || !reflect.DeepEqual(a, b) {
					t.Error("multipart metadata mismatch")
				}
			} else if r.FormValue(k) != asText(v) {
				t.Error("field mismatch:", k)
			}
		}
	}
}

func testWS(t *testing.T, row contractCase) {
	want := row.Requests[0]
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/ws" || r.Header.Get("Authorization") != want.Headers["Authorization"] {
			t.Error("bad handshake")
		}
		up := websocket.Upgrader{}
		conn, err := up.Upgrade(w, r, nil)
		if err != nil {
			t.Error(err)
			return
		}
		defer conn.Close()
		var body object
		if conn.ReadJSON(&body) != nil {
			t.Error("invalid WS request")
			return
		}
		echo := body["echo"]
		if !nonblank(getString(echo)) || body["action"] != want.JSON["action"] || !reflect.DeepEqual(body["params"], want.JSON["params"]) {
			t.Error("WS action mismatch")
		}
		_ = conn.WriteJSON(object{"echo": "unrelated"})
		want.Response.JSON["echo"] = echo
		_ = conn.WriteJSON(want.Response.JSON)
	}))
	defer s.Close()
	row.Options["endpoint"] = "ws" + s.URL[4:] + "/ws"
	c, e := NewClient(row.Provider, row.Options)
	if e != nil {
		t.Fatal(e)
	}
	d, e := c.Send(row.Message)
	if e != nil || d.MessageID != "42" {
		t.Fatal("bad WS response", e)
	}
}
