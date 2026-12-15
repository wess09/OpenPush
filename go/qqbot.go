package openpush

import (
	"context"
	"encoding/base64"
	"strconv"
	"strings"
	"sync"
	"time"
)

const qqHost = "https://api.bot.qq.com"

// QQBot uses the official QQ Bot API. Target is an OpenID, not a QQ number.
// Set a MessageID or EventID for replies, or explicitly enable proactive pushes.
// Configure a client before first use and reuse it; do not copy it after use.
type QQBot struct {
	AppID, AppSecret, Target, TargetType string
	MessageID, EventID                   string
	Markdown, AllowProactive             bool
	mu                                   sync.Mutex
	cached                               string
	expires                              time.Time
}

func (q *QQBot) Send(m Message) (Delivery, error) { return q.SendContext(context.Background(), m) }
func (q *QQBot) SendContext(ctx context.Context, m Message) (Delivery, error) {
	d, e := q.send(ctx, m, transport{name: "qqbot"})
	return d, safe("qqbot", e)
}

func (q *QQBot) post(ctx context.Context, tr transport, path, token string, body object) (object, error) {
	req := request{endpoint: qqHost + path, body: body}
	if token != "" {
		req.headers = map[string]string{"Authorization": "QQBot " + token}
	}
	reply, e := tr.json(ctx, req)
	if pe, ok := e.(*PushError); ok && pe.Status == 401 && token != "" {
		q.mu.Lock()
		if q.cached == token {
			q.cached = ""
		}
		q.mu.Unlock()
	}
	if e != nil {
		return nil, e
	}
	if code, has := reply["code"]; has && asText(code) != "0" {
		return nil, ErrUnconfirmed
	}
	return reply, nil
}

func (q *QQBot) token(ctx context.Context, tr transport) (string, error) {
	q.mu.Lock()
	defer q.mu.Unlock()
	now := time.Now()
	if q.cached != "" && now.Before(q.expires) {
		return q.cached, nil
	}
	reply, e := q.post(ctx, tr, "/app/getAppAccessToken", "", object{"appId": q.AppID, "clientSecret": q.AppSecret})
	if e != nil {
		return "", e
	}
	token, expiry := getString(reply["access_token"]), asText(reply["expires_in"])
	ttl, err := strconv.ParseUint(expiry, 10, 32)
	if err != nil || ttl == 0 || len(expiry) > 9 || !visible.MatchString(token) {
		return "", ErrUnconfirmed
	}
	q.cached = token
	q.expires = now.Add(time.Duration(ttl)*time.Second - time.Minute)
	return token, nil
}

func escapeMarkdown(text string) string {
	var b strings.Builder
	for _, r := range text {
		if strings.ContainsRune("\\`*_{}[]()#+!~<>|=-", r) {
			b.WriteByte(92)
		}
		b.WriteRune(r)
	}
	return b.String()
}
func markdownImages(text string, links []string, raw bool) string {
	if !raw {
		text = escapeMarkdown(text)
	}
	parts := []string{}
	if text != "" {
		parts = append(parts, text)
	}
	escape := strings.NewReplacer("(", "%28", ")", "%29")
	for _, link := range links {
		parts = append(parts, "![image]("+escape.Replace(link)+")")
	}
	return strings.Join(parts, "\n\n")
}
func (q *QQBot) send(ctx context.Context, m Message, tr transport) (Delivery, error) {
	if q == nil || !nonblank(q.AppID) || !nonblank(q.AppSecret) || !slug.MatchString(q.Target) {
		return Delivery{}, ErrConfig
	}
	target := first(q.TargetType, "user")
	if target != "user" && target != "group" {
		return Delivery{}, ErrConfig
	}
	msg := object{}
	switch {
	case q.MessageID != "" && q.EventID == "":
		if !nonblank(q.MessageID) {
			return Delivery{}, ErrConfig
		}
		msg["msg_id"] = q.MessageID
		msg["msg_seq"] = 1
	case q.EventID != "" && q.MessageID == "":
		if !nonblank(q.EventID) {
			return Delivery{}, ErrConfig
		}
		msg["event_id"] = q.EventID
	case q.MessageID != "" || q.EventID != "" || !q.AllowProactive:
		return Delivery{}, ErrConfig
	}
	text, images, err := decodeImages(m)
	if err != nil {
		return Delivery{}, err
	}
	var upload object
	links := []string{}
	for _, img := range images {
		if img.link == "" {
			if q.Markdown || len(images) != 1 {
				return Delivery{}, ErrUnsupported
			}
			upload = object{"file_type": 1, "srv_send_msg": false, "file_data": base64.StdEncoding.EncodeToString(img.data)}
		} else {
			if !validURL(img.link) {
				return Delivery{}, ErrUnsupported
			}
			links = append(links, img.link)
		}
	}
	base := "/v2/" + target + "s/" + q.Target
	token, err := q.token(ctx, tr)
	if err != nil {
		return Delivery{}, err
	}
	switch {
	case upload != nil:
		info, e := q.post(ctx, tr, base+"/files", token, upload)
		if e != nil {
			return Delivery{}, e
		}
		fileInfo := getString(info["file_info"])
		if !nonblank(fileInfo) {
			return Delivery{}, ErrUnconfirmed
		}
		msg["msg_type"], msg["media"], msg["content"] = 7, object{"file_info": fileInfo}, text
	case q.Markdown || len(links) > 0:
		msg["msg_type"], msg["markdown"] = 2, object{"content": markdownImages(text, links, q.Markdown), "force_verify_image_resource": true}
	default:
		msg["msg_type"], msg["content"] = 0, text
	}
	reply, e := q.post(ctx, tr, base+"/messages", token, msg)
	if e != nil {
		return Delivery{}, e
	}
	id := getString(reply["id"])
	if !nonblank(id) {
		return Delivery{}, ErrUnconfirmed
	}
	return okReceipt("qqbot", id), nil
}
