package openpush

import (
	"context"
	"regexp"
	"unicode/utf8"
)

// Telegram sends a Bot API text, photo or 2–10 item album. When Markdown
// is true, the caller supplies Telegram MarkdownV2 including escapes.
type Telegram struct {
	Token, ChatID string
	Markdown      bool
}

func (t Telegram) Send(m Message) (Delivery, error) { return t.SendContext(context.Background(), m) }
func (t Telegram) SendContext(ctx context.Context, m Message) (Delivery, error) {
	d, e := t.send(ctx, m, transport{name: "telegram"})
	return d, safe("telegram", e)
}

var botToken = regexp.MustCompile(`^[A-Za-z0-9_:-]+$`)

func (t Telegram) send(ctx context.Context, m Message, tr transport) (Delivery, error) {
	if !botToken.MatchString(t.Token) || !nonblank(t.ChatID) {
		return Delivery{}, ErrConfig
	}
	if len(m.Images) > 10 {
		return Delivery{}, ErrConfig
	}
	text, images, err := decodeImages(m)
	if err != nil {
		return Delivery{}, err
	}
	n := utf8.RuneCountInString(text)
	if n > 4096 || len(images) > 0 && n > 1024 {
		return Delivery{}, ErrConfig
	}
	body := object{"chat_id": t.ChatID}
	var uploads []attachment
	method := "sendMessage"
	caption := func(dst object, field string) {
		dst[field] = text
		if t.Markdown {
			dst["parse_mode"] = "MarkdownV2"
		}
	}
	switch len(images) {
	case 0:
		caption(body, "text")
	case 1:
		method = "sendPhoto"
		caption(body, "caption")
		img := images[0]
		if img.link != "" {
			if !validURL(img.link) {
				return Delivery{}, ErrUnsupported
			}
			body["photo"] = img.link
		} else {
			img.name = "photo"
			uploads = append(uploads, img.attachment)
		}
	default:
		method = "sendMediaGroup"
		var media []object
		for i, img := range images {
			src := img.link
			if src == "" {
				uploads = append(uploads, img.attachment)
				src = "attach://" + img.name
			} else if !validURL(src) {
				return Delivery{}, ErrUnsupported
			}
			item := object{"type": "photo", "media": src}
			if i == 0 {
				caption(item, "caption")
			}
			media = append(media, item)
		}
		body["media"] = media
	}
	return t.post(ctx, tr, method, body, uploads)
}
func (t Telegram) post(ctx context.Context, tr transport, method string, body object, uploads []attachment) (Delivery, error) {
	result, e := tr.json(ctx, request{endpoint: "https://api.telegram.org/bot" + t.Token + "/" + method, body: body, files: uploads})
	if e != nil {
		return Delivery{}, e
	}
	data := result["result"]
	if result["ok"] != true || data == nil {
		return Delivery{}, ErrUnconfirmed
	}
	if list, ok := data.([]any); ok {
		if len(list) == 0 {
			return Delivery{}, ErrUnconfirmed
		}
		data = list[0]
	}
	msg, ok := data.(object)
	if !ok {
		return Delivery{}, ErrUnconfirmed
	}
	return okReceipt("telegram", asText(msg["message_id"])), nil
}

// RichBlock is either a paragraph or an HTTPS image, never both.
type RichBlock struct{ Text, Image string }

// SendRich posts explicit ordered blocks in one Bot API request. Requires
// sendRichMessage support; no secondary messages are sent as a fallback.
func (t Telegram) SendRich(ctx context.Context, parts []RichBlock) (Delivery, error) {
	if len(parts) == 0 || !botToken.MatchString(t.Token) || !nonblank(t.ChatID) {
		return Delivery{}, safe("telegram", ErrConfig)
	}
	blocks := make([]object, 0, len(parts))
	for _, part := range parts {
		switch {
		case nonblank(part.Text) && part.Image == "":
			blocks = append(blocks, object{"type": "paragraph", "text": part.Text})
		case part.Text == "" && validURL(part.Image):
			blocks = append(blocks, object{"type": "photo", "photo": object{"type": "photo", "media": part.Image}})
		default:
			return Delivery{}, safe("telegram", ErrUnsupported)
		}
	}
	d, e := t.post(ctx, transport{name: "telegram"}, "sendRichMessage", object{"chat_id": t.ChatID, "rich_message": object{"blocks": blocks}}, nil)
	return d, safe("telegram", e)
}
