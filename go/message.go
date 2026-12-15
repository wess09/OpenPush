package openpush

import (
	"bytes"
	"encoding/base64"
	"errors"
	"strings"
	"unicode/utf8"
)

const (
	maxImage  = 10 << 20
	maxImages = 25 << 20
)

var errImage = errors.New("openpush: expected a Base64 PNG, JPEG, GIF or WebP (10 MiB per image, 25 MiB total)")

type segment struct {
	Type string      `json:"type"`
	Data segmentData `json:"data"`
}
type segmentData struct {
	Text string `json:"text,omitempty"`
	File string `json:"file,omitempty"`
}

func (m Message) segments() ([]segment, error) {
	if !utf8.ValidString(m.Title) || !utf8.ValidString(m.Text) {
		return nil, errors.New("openpush: invalid UTF-8")
	}
	if strings.TrimSpace(m.Title) == "" && strings.TrimSpace(m.Text) == "" {
		return nil, errors.New("openpush: a title or text is required")
	}
	text := m.Title
	if m.Title != "" && m.Text != "" {
		text += "\n\n"
	}
	text += m.Text
	out := []segment{{Type: "text", Data: segmentData{Text: text}}}
	total := 0
	for _, image := range m.Images {
		if validURL(image) {
			out = append(out, segment{Type: "image", Data: segmentData{File: image}})
			continue
		}
		body, size, err := normalize(image)
		if err != nil || size > maxImages-total {
			return nil, errImage
		}
		total += size
		out = append(out, segment{Type: "image", Data: segmentData{File: "base64://" + body}})
	}
	return out, nil
}

// normalize checks the image signature, not the full image contents. No
// filename or external URL is resolved by this SDK or passed to OneBot.
func normalize(s string) (string, int, error) {
	var mime string
	if rest, ok := strings.CutPrefix(s, "data:"); ok {
		var found bool
		mime, s, found = strings.Cut(rest, ";base64,")
		if !found || mime == "" {
			return "", 0, errImage
		}
	} else {
		s = strings.TrimPrefix(s, "base64://")
	}
	// Strict ignores CR/LF; reject these too for canonical Base64.
	if len(s) > base64.StdEncoding.EncodedLen(maxImage) || strings.ContainsAny(s, "\r\n") {
		return "", 0, errImage
	}
	raw, err := base64.StdEncoding.Strict().DecodeString(s)
	if err != nil || len(raw) > maxImage {
		return "", 0, errImage
	}
	actual := signature(raw)
	if actual == "" || mime != "" && mime != actual {
		return "", 0, errImage
	}
	return s, len(raw), nil
}

func signature(raw []byte) string {
	switch {
	case bytes.HasPrefix(raw, []byte("\x89PNG\r\n\x1a\n")):
		return "image/png"
	case bytes.HasPrefix(raw, []byte("\xff\xd8\xff")):
		return "image/jpeg"
	case bytes.HasPrefix(raw, []byte("GIF87a")) || bytes.HasPrefix(raw, []byte("GIF89a")):
		return "image/gif"
	case len(raw) >= 12 && string(raw[:4]) == "RIFF" && string(raw[8:12]) == "WEBP":
		return "image/webp"
	}
	return ""
}
