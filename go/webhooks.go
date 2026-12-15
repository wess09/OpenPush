package openpush

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"net/url"
	"path"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

func signatureHMAC(key, text string) string {
	mac := hmac.New(sha256.New, []byte(key))
	mac.Write([]byte(text))
	return base64.StdEncoding.EncodeToString(mac.Sum(nil))
}

func (o Options) discord(n notification) (request, error) {
	hook := o.s("webhook")
	if !validURL(hook) {
		return request{}, ErrConfig
	}
	if len(n.pics) > 10 || utf8.RuneCountInString(n.msg.Title) > 256 || utf8.RuneCountInString(n.msg.Text) > 4096 {
		return request{}, ErrConfig
	}
	r := request{endpoint: addQuery(hook, url.Values{"wait": {"true"}})}
	embeds := []object{}
	attachments := []object{}
	for _, img := range n.pics {
		src := img.link
		if src == "" {
			i := len(r.files)
			img.name = "files[" + strconv.Itoa(i) + "]"
			img.filename = "image-" + strconv.Itoa(i+1) + path.Ext(img.filename)
			attachments = append(attachments, object{"id": i, "filename": img.filename})
			r.files = append(r.files, img.attachment)
			src = "attachment://" + img.filename
		}
		embeds = append(embeds, object{"image": object{"url": src}})
	}
	if len(embeds) == 0 {
		embeds = append(embeds, object{})
	}
	if n.msg.Title != "" {
		embeds[0]["title"] = n.msg.Title
	}
	if n.msg.Text != "" {
		embeds[0]["description"] = n.msg.Text
	}
	if o["color"] != nil {
		color, err := strconv.ParseUint(o.s("color"), 10, 24)
		if err != nil {
			return request{}, ErrConfig
		}
		embeds[0]["color"] = color
	}
	body := object{"allowed_mentions": object{"parse": []string{}}, "embeds": embeds}
	o.copy(body, "username avatar_url")
	if len(attachments) > 0 {
		body["attachments"] = attachments
		r.body = object{"payload_json": body}
	} else {
		r.body = body
	}
	return r, nil
}

func (o Options) ding(n notification, now time.Time) (request, error) {
	dest := o.s("token")
	params := url.Values{}
	if strings.Contains(dest, "://") {
		if !validURL(dest) {
			return request{}, ErrConfig
		}
	} else {
		params.Set("access_token", dest)
		dest = "https://oapi.dingtalk.com/robot/send"
	}
	if secret := o.s("secret"); secret != "" {
		stamp := strconv.FormatInt(now.UnixMilli(), 10)
		params.Set("timestamp", stamp)
		params.Set("sign", signatureHMAC(secret, stamp+"\n"+secret))
	}
	d := object{"msgtype": "text", "text": object{"content": n.text}}
	if len(n.links) > 0 || o.b("markdown") {
		text := first(n.msg.Text, n.msg.Title)
		if len(n.links) > 0 {
			text = markdownImages(n.text, n.links, true)
		}
		d = object{"msgtype": "markdown", "markdown": object{"title": first(n.msg.Title, "OpenPush"), "text": text}}
	}
	return request{endpoint: addQuery(dest, params), body: d}, nil
}

func (o Options) lark(n notification, now time.Time) (request, error) {
	if !validURL(o.s("webhook")) {
		return request{}, ErrConfig
	}
	body := n.msg.Text
	if len(n.links) == 0 {
		body = n.text
	}
	if keyword := o.s("keyword"); keyword != "" {
		if body != "" {
			body += "\n"
		}
		body += keyword
	}
	d := object{"msg_type": "text", "content": object{"text": body}}
	if len(n.links) > 0 {
		rows := [][]object{}
		if body != "" {
			rows = append(rows, []object{{"tag": "text", "text": body}})
		}
		for _, key := range n.links {
			rows = append(rows, []object{{"tag": "img", "image_key": strings.TrimPrefix(key, "feishu:")}})
		}
		d = object{"msg_type": "post", "content": object{"post": object{"zh_cn": object{"title": n.msg.Title, "content": rows}}}}
	}
	if secret := o.s("sign"); secret != "" {
		stamp := strconv.FormatInt(now.Unix(), 10)
		d["timestamp"] = stamp
		d["sign"] = signatureHMAC(stamp+"\n"+secret, "")
	}
	return request{endpoint: o.s("webhook"), body: d}, nil
}

const wecom = "https://qyapi.weixin.qq.com"

func (o Options) wecomBot(n notification) (request, error) {
	key := o.s("key")
	dest := wecom + "/cgi-bin/webhook/send"
	if strings.Contains(key, "://") {
		u, err := url.Parse(key)
		if err != nil || !validURL(key) || u.Host != "qyapi.weixin.qq.com" || u.Path != "/cgi-bin/webhook/send" || !nonblank(u.Query().Get("key")) {
			return request{}, ErrConfig
		}
		dest = key
	} else {
		dest = addQuery(dest, url.Values{"key": {key}})
	}
	kind := "text"
	if o.b("markdown") {
		kind = "markdown"
	} else if o.s("markdown") == "2" {
		kind = "markdown_v2"
	}
	d := object{"msgtype": kind, kind: object{"content": n.text}}
	if len(n.links) > 1 {
		return request{}, ErrUnsupported
	}
	if len(n.links) > 0 {
		if !validURL(o.s("link")) {
			return request{}, ErrConfig
		}
		card := object{"title": first(n.msg.Title, "OpenPush"), "description": first(n.msg.Text, n.msg.Title), "url": o.s("link"), "picurl": n.links[0]}
		d = object{"msgtype": "news", "news": object{"articles": []object{card}}}
	}
	return request{endpoint: dest, body: d}, nil
}

func (c *Client) wecomApp(ctx context.Context, n notification) (Delivery, error) {
	o := c.opts
	base := strings.TrimRight(first(o.s("custom_url"), wecom), "/")
	if !validURL(base) || strings.ContainsAny(base, "?#") {
		return Delivery{}, ErrConfig
	}
	agent, err := strconv.ParseInt(o.s("agentid"), 10, 64)
	if err != nil || agent < 1 {
		return Delivery{}, ErrConfig
	}
	if len(n.links) > 0 && !o.required("media_id touser") {
		return Delivery{}, ErrConfig
	}
	target := first(o.s("touser"), "@all")
	d := object{"agentid": agent, "touser": target}
	if thumb := o.s("media_id"); thumb != "" {
		digest := []rune(first(n.msg.Text, n.msg.Title))
		if len(digest) > 120 {
			digest = digest[:120]
		}
		article := object{"title": first(n.msg.Title, "OpenPush"), "thumb_media_id": thumb, "content": n.html(), "digest": string(digest)}
		d["msgtype"] = "mpnews"
		d["mpnews"] = object{"articles": []object{article}}
	} else {
		typ := "text"
		if o.b("markdown") {
			typ = "markdown"
		}
		d["msgtype"], d[typ] = typ, object{"content": n.text}
	}
	endpoint := addQuery(base+"/cgi-bin/gettoken", url.Values{"corpid": {o.s("corpid")}, "corpsecret": {o.s("corpsecret")}})
	data, err := c.tr.json(ctx, request{method: "GET", endpoint: endpoint})
	if err != nil {
		return Delivery{}, err
	}
	token := getString(data["access_token"])
	if !nonblank(token) || asText(data["errcode"]) != "0" {
		return Delivery{}, ErrUnconfirmed
	}
	endpoint = addQuery(base+"/cgi-bin/message/send", url.Values{"access_token": {token}})
	return c.submit(ctx, request{endpoint: endpoint, body: d})
}
