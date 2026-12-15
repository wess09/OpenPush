// This runs entirely against a throwaway loopback OneBot receiver. No credentials needed.
package main

import (
	"encoding/json"
	"fmt"
	openpush "github.com/wess09/OpenPush/go"
	"log"
	"net/http"
	"net/http/httptest"
)

const tinyPNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="

func main() {
	fixture := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var payload struct {
			Group    int `json:"group_id"`
			Messages []struct {
				Type string
				Data struct{ Text, File string }
			} `json:"message"`
		}
		if err := json.NewDecoder(r.Body).Decode(&payload); err != nil ||
			r.URL.Path != "/send_group_msg" || r.Method != "POST" || payload.Group != 123 ||
			len(payload.Messages) != 2 || payload.Messages[0].Type != "text" || payload.Messages[0].Data.Text != "Login page ready" ||
			payload.Messages[1].Type != "image" || payload.Messages[1].Data.File != "base64://"+tinyPNG {
			http.Error(w, "unexpected payload", 400)
			return
		}
		fmt.Fprint(w, `{"status":"ok","retcode":0,"data":{"message_id":42}}`)
	}))
	defer fixture.Close()

	client := openpush.OneBotV11{Endpoint: fixture.URL, GroupID: "123"}
	receipt, err := client.Send(openpush.Message{Text: "Login page ready", Images: []string{tinyPNG}})
	if err != nil {
		log.Fatal(err)
	}
	if receipt.MessageID != "42" {
		log.Fatal("wrong receipt")
	}
	fmt.Printf("%s %s: message %s (local fixture, text + PNG)\n", receipt.Provider, receipt.State, receipt.MessageID)
}
