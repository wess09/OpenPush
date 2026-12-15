package openpush_test

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"sync/atomic"
	"testing"

	openpush "github.com/wess09/OpenPush/go"
)

const png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="

func TestGroupAndImage(t *testing.T) {
	var seen atomic.Int32
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		seen.Add(1)
		if r.Method != "POST" || r.URL.Path != "/send_group_msg" || r.Header.Get("Authorization") != "Bearer test-only" {
			t.Error("incorrect group action or authentication")
		}
		var req struct {
			GroupID int64  `json:"group_id"`
			UserID  *int64 `json:"user_id"`
			Message []struct {
				Type string
				Data struct{ Text, File string }
			}
		}
		if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
			t.Error(err)
		}
		if req.GroupID != 9007199254740993 || req.UserID != nil || len(req.Message) != 2 ||
			req.Message[0].Type != "text" || req.Message[0].Data.Text != "Ready\n\n待验收" || req.Message[1].Type != "image" ||
			req.Message[1].Data.File != "base64://"+png {
			t.Error("unexpected OneBot payload")
		}
		fmt.Fprint(w, `{"status":"ok","retcode":0,"data":{"message_id":42}}`)
	}))
	defer s.Close()
	c := openpush.OneBotV11{Endpoint: s.URL, AccessToken: "test-only", GroupID: "9007199254740993"}
	d, err := c.Send(openpush.Message{Title: "Ready", Text: "待验收", Images: []string{png}})
	if err != nil {
		t.Fatal(err)
	}
	if seen.Load() != 1 || d.Provider != "onebotv11" || d.State != "accepted" || d.MessageID != "42" {
		t.Fatalf("bad acknowledgement: %+v", d)
	}
}
func TestConcurrentPrivate(t *testing.T) {
	var seen atomic.Int32
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		seen.Add(1)
		if r.URL.Path != "/send_private_msg" || r.Header.Get("Authorization") != "" {
			t.Error("incorrect private request")
		}
		fmt.Fprint(w, `{"status":"ok","retcode":0,"data":{"message_id":"301"}}`)
	}))
	defer s.Close()
	c := openpush.OneBotV11{Endpoint: s.URL, UserID: "987"}
	var wg sync.WaitGroup
	for i := 0; i < 8; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			d, err := c.Send(openpush.Message{Text: "Hi"})
			if err != nil || d.MessageID != "301" {
				t.Errorf("bad receipt: %+v %v", d, err)
			}
		}()
	}
	wg.Wait()
	if seen.Load() != 8 {
		t.Fatal("private sends missing")
	}
}
func TestRejectInvalidMessageBeforeTransport(t *testing.T) {
	s := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { t.Error("invalid send hit the provider") }))
	defer s.Close()
	c := openpush.OneBotV11{Endpoint: s.URL, GroupID: "123", AccessToken: "secret-fake"}
	for _, m := range []openpush.Message{{}, {Text: "test", Images: []string{"file:///bad.png"}}} {
		_, err := c.Send(m)
		if err == nil || strings.Contains(err.Error(), c.AccessToken) {
			t.Fatal("missing or unsafe error")
		}
	}
	c.UserID = "789"
	if _, err := c.Send(openpush.Message{Title: "Hi"}); err == nil {
		t.Fatal("expected ambiguous recipient rejection")
	}
}
func TestRejectUnconfirmed(t *testing.T) {
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		fmt.Fprint(w, `{"status":"failed","retcode":100,"message":"secret-fake"}`)
	}))
	defer s.Close()
	c := openpush.OneBotV11{Endpoint: s.URL, GroupID: "123", AccessToken: "secret-fake"}
	if _, err := c.Send(openpush.Message{Text: "Hi"}); err == nil || strings.Contains(err.Error(), c.AccessToken) {
		t.Fatal("unconfirmed receipt must return a safe error")
	}
}
