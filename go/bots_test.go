package openpush

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"strings"
	"testing"
)

const testPNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="

type fakeRoundTrip func(*http.Request) *http.Response

func (f fakeRoundTrip) RoundTrip(req *http.Request) (*http.Response, error) { return f(req), nil }
func reply(status int, body string) *http.Response {
	return &http.Response{StatusCode: status, Body: io.NopCloser(strings.NewReader(body)), Header: http.Header{}}
}
func readJSON(t *testing.T, r *http.Request) object {
	t.Helper()
	b, e := io.ReadAll(r.Body)
	if e != nil {
		t.Fatal(e)
	}
	v, e := parseObject(b)
	if e != nil {
		t.Fatal(e)
	}
	return v
}

func TestTelegramForms(t *testing.T) {
	bot := Telegram{Token: "000:private-token", ChatID: "-7465", Markdown: true}
	calls := 0
	tr := transport{name: "telegram", rt: fakeRoundTrip(func(r *http.Request) *http.Response {
		calls++
		if r.Method != "POST" || r.URL.Host != "api.telegram.org" {
			t.Fatal("wrong API")
		}
		method := strings.TrimPrefix(r.URL.Path, "/bot000:private-token/")
		switch calls {
		case 1:
			b := readJSON(t, r)
			if method != "sendMessage" || b["chat_id"] != "-7465" || b["text"] != "Title\n\nHello" || b["parse_mode"] != "MarkdownV2" {
				t.Fatal("bad text")
			}
		case 2:
			if method != "sendPhoto" || r.ParseMultipartForm(1<<20) != nil || r.FormValue("caption") != "Photo" || r.FormValue("chat_id") != "-7465" || r.FormValue("parse_mode") != "MarkdownV2" || len(r.MultipartForm.File["photo"]) != 1 {
				t.Fatal("bad photo")
			}
		case 3:
			if method != "sendMediaGroup" || r.ParseMultipartForm(1<<20) != nil {
				t.Fatal("bad media request")
			}
			var list []object
			if json.Unmarshal([]byte(r.FormValue("media")), &list) != nil || len(list) != 2 || list[0]["media"] != "https://example.invalid/photo" || list[0]["caption"] != "Album" || list[1]["caption"] != nil || list[1]["media"] != "attach://image1" || len(r.MultipartForm.File["image1"]) != 1 {
				t.Fatal("bad mixed album")
			}
			return reply(200, `{"ok":true,"result":[{"message_id":999}]}`)
		case 4:
			b := readJSON(t, r)
			if method != "sendPhoto" || b["photo"] != "https://example.invalid/img" {
				t.Fatal("bad link")
			}
		case 5:
			return reply(200, `{"ok":false,"description":"private-token"}`)
		default:
			t.Fatal("unexpected send")
		}
		return reply(200, `{"ok":true,"result":{"message_id":999}}`)
	})}
	for _, m := range []Message{{Title: "Title", Text: "Hello"}, {Text: "Photo", Images: []string{testPNG}}, {Text: "Album", Images: []string{"https://example.invalid/photo", "base64://" + testPNG}}, {Text: "x", Images: []string{"https://example.invalid/img"}}} {
		d, e := bot.send(context.Background(), m, tr)
		if e != nil || d.Provider != "telegram" || d.MessageID != "999" {
			t.Fatalf("bad delivery %v %v", d, e)
		}
	}
	if _, err := bot.send(context.Background(), Message{Text: "x"}, tr); !errors.Is(err, ErrUnconfirmed) || strings.Contains(err.Error(), "private-token") {
		t.Fatal("unsafe failure")
	}
	for _, m := range []Message{{Text: strings.Repeat("字", 4097)}, {Text: strings.Repeat("X", 1025), Images: []string{testPNG}}, {Text: "x", Images: make([]string, 11)}} {
		if _, e := bot.send(context.Background(), m, tr); e != ErrConfig {
			t.Fatal("missing limit")
		}
	}
	if calls != 5 {
		t.Fatal("unexpected retries")
	}
}
func TestQQFlow(t *testing.T) {
	q := &QQBot{AppID: "app", AppSecret: "private-secret", Target: "groupid", TargetType: "group", MessageID: "r1"}
	calls := 0
	tr := transport{name: "qqbot", rt: fakeRoundTrip(func(r *http.Request) *http.Response {
		calls++
		b := readJSON(t, r)
		if r.Method != "POST" || r.URL.Host != "api.bot.qq.com" {
			t.Fatal("wrong host")
		}
		if calls == 1 || calls == 6 {
			if r.URL.Path != "/app/getAppAccessToken" || b["appId"] != "app" || b["clientSecret"] != "private-secret" || r.Header.Get("Authorization") != "" {
				t.Fatal("bad auth request")
			}
			return reply(200, `{"access_token":"hidden","expires_in":"7200"}`)
		}
		if r.Header.Get("Authorization") != "QQBot hidden" {
			t.Fatal("bad auth header")
		}
		if calls == 2 {
			if r.URL.Path != "/v2/groups/groupid/files" || b["file_data"] != testPNG || b["srv_send_msg"] != false || asText(b["file_type"]) != "1" {
				t.Fatal("bad upload")
			}
			return reply(200, `{"file_info":"proof"}`)
		}
		if r.URL.Path != "/v2/groups/groupid/messages" || b["msg_id"] != "r1" || asText(b["msg_seq"]) != "1" {
			t.Fatal("bad reply")
		}
		switch calls {
		case 3:
			if asText(b["msg_type"]) != "7" || b["media"].(object)["file_info"] != "proof" || b["content"] != "shot" {
				t.Fatal("bad image")
			}
		case 4:
			if asText(b["msg_type"]) != "2" || b["markdown"].(object)["content"] != "\\*x\\*\n\n![image](https://example.invalid/x%28%29)" {
				t.Fatal("bad markdown")
			}
		case 5:
			return reply(401, `{"message":"private-secret"}`)
		case 7:
			if asText(b["msg_type"]) != "0" {
				t.Fatal("bad text")
			}
		default:
			t.Fatal("unexpected request")
		}
		return reply(200, `{"id":"sent"}`)
	})}
	for i, m := range []Message{{Text: "shot", Images: []string{testPNG}}, {Text: "*x*", Images: []string{"https://example.invalid/x()"}}, {Text: "x"}, {Text: "x"}} {
		d, e := q.send(context.Background(), m, tr)
		if i == 2 {
			if e == nil || strings.Contains(e.Error(), "private-secret") || calls != 5 {
				t.Fatal("401 must invalidate, not replay")
			}
		} else if e != nil || d.MessageID != "sent" {
			t.Fatalf("wrong receipt %v %v", d, e)
		}
	}
	if calls != 7 {
		t.Fatal("unexpected call count")
	}
	if _, err := q.send(context.Background(), Message{Text: "x", Images: []string{testPNG, testPNG}}, tr); err != ErrUnsupported {
		t.Fatal("accepted multiple images")
	}
	missing := &QQBot{AppID: "a", AppSecret: "s", Target: "u"}
	if _, e := missing.send(context.Background(), Message{Text: "hello"}, tr); e != ErrConfig {
		t.Fatal("proactive must be explicit")
	}
}
