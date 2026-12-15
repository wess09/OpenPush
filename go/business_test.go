package openpush

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func contractPath() string {
	if path := os.Getenv("OPENPUSH_CONTRACT"); path != "" {
		return path
	}
	return filepath.Join("..", "tests", "fixtures", "provider-contract.json")
}

func TestBusinessRejections(t *testing.T) {
	rows := map[string]contractCase{}
	for _, row := range cases(t) {
		rows[row.Name] = row
	}
	raw, err := os.ReadFile(filepath.Join(filepath.Dir(contractPath()), "provider-errors.json"))
	var failures []struct {
		Case, Outcome string
		Response      struct {
			Status int
			JSON   object
		}
	}
	if err != nil || json.Unmarshal(raw, &failures) != nil || len(failures) < 34 {
		t.Fatal("missing provider error fixtures")
	}
	for _, failure := range failures {
		t.Run(failure.Case, func(t *testing.T) {
			row, ok := rows[failure.Case]
			if !ok || len(row.Requests) == 0 || failure.Outcome != "error" {
				t.Fatal("missing provider fixture")
			}
			reply := &row.Requests[len(row.Requests)-1].Response
			reply.JSON, reply.Status = failure.Response.JSON, failure.Response.Status
			row.Outcome = failure.Outcome
			runProviderCase(t, row)
		})
	}
}
