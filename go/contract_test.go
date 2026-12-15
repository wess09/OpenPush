package openpush

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
)

func TestEndpointPolicy(t *testing.T) {
	for _, endpoint := range []string{"https://example.invalid:444/bot/", "http://127.0.0.1", "http://127.2.3.4:65535/api", "http://LOCALHOST", "http://[::1]:4382"} {
		if err := checkEndpoint(endpoint); err != nil {
			t.Errorf("rejected %s: %v", endpoint, err)
		}
	}
	for _, endpoint := range []string{"", "file:///no", "ftp://example.invalid", "http://example.invalid",
		"http://localhost.example.invalid", "http://[localhost]", "http://127.1", "http://127.0.0.1.example.invalid",
		"http://[::ffff:127.0.0.1]", "http://[::1%25lo]", "http://localhost:65536", "http://localhost:",
		"http://localhost:0", "https://:8000", "https://a:b@example.invalid", "https://@example.invalid",
		"https://example.invalid?", "https://example.invalid/#", "http://localhost/?secret=1", "https://x\\bad",
		"https://x y", "http://localhost/\n", "http://loc alhoST", "http://loc alhost/path", "https://::1"} {
		if err := checkEndpoint(endpoint); err == nil {
			t.Errorf("unexpected endpoint %q", endpoint)
		}
	}
}

func TestRejectBeforePost(t *testing.T) {
	var count atomic.Int32
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { count.Add(1) }))
	defer s.Close()
	msg := Message{Text: "ok"}
	c := OneBotV11{Endpoint: s.URL, GroupID: "123"}
	for _, bad := range []string{"", "0", "01", "-1", "+1", " 1", "9223372036854775808", "1.5", "1,\"user_id\":2", "１"} {
		next := c
		next.GroupID = bad
		if _, err := next.Send(msg); err == nil {
			t.Errorf("accepted id %q", bad)
		}
	}
	for _, bad := range []string{"test\n", "test value", "\x00", "非ASCII", "test\r\nHeader: forged"} {
		next := c
		next.AccessToken = bad
		if _, err := next.Send(msg); err == nil {
			t.Error("accepted bad access token")
		}
	}
	for _, bad := range []string{"", "x.txt", "http://example.invalid/pic.jpg", "AAAA", "Zm9v", "base64://AAAA", "data:;base64,/9j/", "data:image/gif;base64,/9j/", "/9j/\n", "/9j/\r", "/9j/AA=", "/9j/AB=="} {
		if _, err := c.Send(Message{Text: "x", Images: []string{bad}}); !errors.Is(err, errImage) {
			t.Errorf("accepted %q or wrong error %v", bad, err)
		}
	}
	for _, bad := range []Message{{Title: "\n", Text: "\t"}, {Text: "\xff"}} {
		if _, err := c.Send(bad); err == nil {
			t.Error("accepted invalid text")
		}
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if _, err := c.SendContext(ctx, msg); !errors.Is(err, context.Canceled) {
		t.Fatalf("expected canceled: %v", err)
	}
	if count.Load() != 0 {
		t.Fatal("invalid input hit the endpoint")
	}
}

func TestImageSizeBounds(t *testing.T) {
	buf := make([]byte, maxImage+1)
	copy(buf, "\xff\xd8\xff")
	if _, _, err := normalize(base64.StdEncoding.EncodeToString(buf)); !errors.Is(err, errImage) {
		t.Fatal("accepted image >10 MiB")
	}
	image := base64.StdEncoding.EncodeToString(buf[:maxImage])
	if _, n, err := normalize(image); err != nil || n != maxImage {
		t.Fatal("rejected 10 MiB signature fixture")
	}
	if _, err := (Message{Text: "x", Images: []string{image, image, image}}).segments(); !errors.Is(err, errImage) {
		t.Fatal("accepted aggregate >25 MiB")
	}
}

func TestPrivateOrderAndPrecision(t *testing.T) {
	var files []string
	for _, signature := range []string{"\xff\xd8\xff", "GIF87a", "GIF89a", "RIFF....WEBP", "\x89PNG\r\n\x1a\n"} {
		files = append(files, base64.StdEncoding.EncodeToString([]byte(signature)))
	}
	images := append([]string(nil), files...)
	images[0] = "data:image/jpeg;base64," + files[0]
	images[1] = "base64://" + files[1]
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "POST" || r.URL.Path != "/api/send_private_msg" || r.Header.Get("Authorization") != "Bearer test-only" || r.Header.Get("Content-Type") != "application/json" {
			t.Error("unexpected private action or headers")
		}
		raw, err := io.ReadAll(r.Body)
		var req postBody
		if err != nil || json.Unmarshal(raw, &req) != nil || req.UserID != 9223372036854775807 || strings.Contains(string(raw), "group_id") || strings.Contains(string(raw), "test-only") {
			t.Error("private ID, token or JSON failure")
		}
		if len(req.Message) != len(files)+1 || req.Message[0].Type != "text" || req.Message[0].Data.Text != "截图\n\nReady \"✓\"" {
			t.Error("unexpected segment sequence")
			return
		}
		for i, file := range files {
			seg := req.Message[i+1]
			if seg.Type != "image" || seg.Data.File != "base64://"+file {
				t.Errorf("wrong image at %d", i)
			}
		}
		fmt.Fprint(w, "{\"status\":\"ok\",\"retcode\":0,\"data\":{\"message_id\":18446744073709551615}}")
	}))
	defer s.Close()
	c := OneBotV11{Endpoint: s.URL + "/api///", UserID: "9223372036854775807", AccessToken: "test-only"}
	d, err := c.Send(Message{Title: "截图", Text: "Ready \"✓\"", Images: images})
	if err != nil || d.MessageID != "18446744073709551615" {
		t.Fatalf("unexpected delivery %+v, %v", d, err)
	}
}

func TestReceipts(t *testing.T) {
	for _, id := range []string{"-9223372036854775808", "9007199254740993", "9223372036854775807", "\"opaque-123\""} {
		d, err := receipt([]byte(fmt.Sprintf("{\"status\":\"ok\",\"retcode\":0,\"data\":{\"message_id\":%s}}", id)))
		if err != nil || d.MessageID != strings.Trim(id, "\"") {
			t.Errorf("lost ID %v", id)
		}
	}
	for _, id := range []string{"null", "false", "\" \"", "1.0", "1e1", "{}", "[]", "-9223372036854775809", "18446744073709551616"} {
		_, err := receipt([]byte(fmt.Sprintf("{\"status\":\"ok\",\"retcode\":0,\"data\":{\"message_id\":%s}}", id)))
		if !errors.Is(err, ErrUnconfirmed) {
			t.Errorf("accepted malformed ID %v", id)
		}
	}
}

func TestNoReplayOrSecretDisclosure(t *testing.T) {
	const ok = "{\"status\":\"ok\",\"retcode\":0,\"data\":{\"message_id\":42}}"
	var count atomic.Int32
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		count.Add(1)
		switch strings.Split(r.URL.Path, "/")[1] {
		case "redirect":
			http.Redirect(w, r, "/secret", 302)
		case "redirect307":
			http.Redirect(w, r, "/secret", 307)
		case "busy":
			w.WriteHeader(429)
			fmt.Fprint(w, "secret-fixture")
		case "server":
			w.WriteHeader(503)
			fmt.Fprint(w, ok)
		case "async":
			fmt.Fprint(w, "{\"status\":\"async\",\"retcode\":1}")
		case "missing":
			fmt.Fprint(w, "{\"status\":\"ok\",\"data\":{\"message_id\":42}}")
		case "invalid":
			fmt.Fprint(w, "{secret-fixture")
		case "nonutf8":
			fmt.Fprint(w, strings.Replace(ok, "42", "\"\xff\"", 1))
		case "trailing":
			fmt.Fprint(w, ok+"{}")
		case "oversize":
			w.(http.Flusher).Flush()
			fmt.Fprint(w, ok+strings.Repeat(" ", maxResponse-len(ok)+1))
		case "boundary":
			fmt.Fprint(w, ok+strings.Repeat(" ", maxResponse-len(ok)))
		case "short":
			w.Header().Set("Content-Length", "4096")
			fmt.Fprint(w, ok)
		default:
			t.Error("redirect followed")
		}
	}))
	defer s.Close()
	c := OneBotV11{AccessToken: "secret-fixture", GroupID: "1"}
	for _, name := range []string{"redirect", "redirect307", "busy", "server", "async", "missing", "invalid", "nonutf8", "trailing", "oversize", "boundary", "short"} {
		before := count.Load()
		c.Endpoint = s.URL + "/" + name + "/secret-fixture"
		d, err := c.Send(Message{Text: "secret-fixture"})
		if name == "boundary" {
			if err != nil || d.MessageID != "42" {
				t.Errorf("1 MiB limit rejected: %v", err)
			}
		} else if err != ErrUnconfirmed {
			t.Errorf("%s: expected a sanitized failure, got %v", name, err)
		}
		if count.Load() != before+1 {
			t.Errorf("%s: expected one HTTP request", name)
		}
	}
}
