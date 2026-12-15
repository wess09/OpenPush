package openpush

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"net/http"
	"net/url"
	"strings"
	"time"

	"github.com/gorilla/websocket"
)

// send supports the normal actions and OneBot's explicit /send_msg action.
// WS is forward WebSocket only: it waits for this request's echo and exits.
func (c OneBotV11) send(ctx context.Context, m Message, tr transport, kind, path string) (Delivery, error) {
	if ctx == nil {
		return Delivery{}, errConfig
	}
	if err := ctx.Err(); err != nil {
		return Delivery{}, err
	}
	if !strings.Contains(c.Endpoint, "://") {
		c.Endpoint = "http://" + c.Endpoint
	}
	u, e := url.Parse(c.Endpoint)
	if e != nil {
		return Delivery{}, errConfig
	}
	ws := u.Scheme == "ws" || u.Scheme == "wss"
	if ws {
		c.Endpoint = "http" + c.Endpoint[2:]
	}
	_, payload, e := c.prepare(m)
	if e != nil {
		return Delivery{}, e
	}
	typ := "group"
	if payload.UserID > 0 {
		typ = "private"
	}
	if kind != "" && kind != typ {
		return Delivery{}, errConfig
	}
	act := "send_" + typ + "_msg"
	if path == "/send_msg" {
		act = "send_msg"
		payload.MessageType = typ
	} else if path != "" && path != "/"+act {
		return Delivery{}, errConfig
	}
	headers := map[string]string{}
	if c.AccessToken != "" {
		headers["Authorization"] = "Bearer " + c.AccessToken
	}
	if ws {
		return tr.ws(ctx, u.String(), headers, act, payload)
	}
	endpoint := strings.TrimRight(c.Endpoint, "/") + "/" + act
	_, raw, e := tr.do(ctx, request{endpoint: endpoint, body: payload, headers: headers})
	if e != nil {
		if ctx.Err() != nil {
			return Delivery{}, ctx.Err()
		}
		return Delivery{}, ErrUnconfirmed
	}
	return receipt(raw)
}
func (t transport) ws(ctx context.Context, endpoint string, headers map[string]string, action string, payload postBody) (Delivery, error) {
	var nonce [16]byte
	if _, err := rand.Read(nonce[:]); err != nil {
		return Delivery{}, ErrUnconfirmed
	}
	echo := hex.EncodeToString(nonce[:])
	ctx, cancel := context.WithTimeout(ctx, 20*time.Second)
	defer cancel()
	h := http.Header{}
	for k, v := range headers {
		h.Set(k, v)
	}
	dialer := websocket.Dialer{HandshakeTimeout: 5 * time.Second}
	conn, resp, err := dialer.DialContext(ctx, endpoint, h)
	if err != nil {
		if resp != nil && resp.Body != nil {
			resp.Body.Close()
		}
		return Delivery{}, ErrUnconfirmed
	}
	defer conn.Close()
	done := make(chan struct{})
	defer close(done)
	go func() {
		select {
		case <-ctx.Done():
			conn.Close()
		case <-done:
		}
	}()
	deadline, _ := ctx.Deadline()
	conn.SetReadLimit(maxResponse)
	_ = conn.SetWriteDeadline(deadline)
	_ = conn.SetReadDeadline(deadline)
	if conn.WriteJSON(object{"action": action, "params": payload, "echo": echo}) != nil {
		return Delivery{}, ErrUnconfirmed
	}
	for i := 0; i < 128; i++ {
		typ, raw, err := conn.ReadMessage()
		if err != nil {
			return Delivery{}, ErrUnconfirmed
		}
		if typ != websocket.TextMessage {
			continue
		}
		var id struct {
			Echo string `json:"echo"`
		}
		if json.Unmarshal(raw, &id) == nil && id.Echo == echo {
			return receipt(raw)
		}
	}
	return Delivery{}, ErrUnconfirmed
}
