package mmtp

import "fmt"

// Reason explains one refusal / disconnect / error-indicator code in plain words.
type Reason struct {
	Code    int    `json:"code"`
	Name    string `json:"name"`
	Meaning string `json:"meaning"`
	Hint    string `json:"hint"`
}

// Reason kinds (the keys of the generated table).
const (
	KindConxNack  = "conx_nack"
	KindStartNack = "start_nack"
	KindDcnx      = "dcnx"
	KindErrInd    = "err_ind"
)

// Explain returns the entry for code (an UNKNOWN entry when the hub sent a code we do not know).
func Explain(kind string, code int) Reason {
	for _, r := range reasonTables[kind] {
		if r.Code == code {
			return r
		}
	}
	return Reason{Code: code, Name: "UNKNOWN", Meaning: fmt.Sprintf("The hub sent a %s code (%d) this client does not know.", kind, code),
		Hint: "Look the code up in the hub's own documentation or log."}
}

// AllReasons returns every table (for the API / UI).
func AllReasons() map[string][]Reason { return reasonTables }

// Text renders "NAME (code N): meaning Hint".
func (r Reason) Text() string {
	return fmt.Sprintf("%s (code %d): %s %s", r.Name, r.Code, r.Meaning, r.Hint)
}
