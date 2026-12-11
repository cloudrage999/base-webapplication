package main

import (
	"encoding/json"
	"errors"
	"net/http"
	"strconv"

	"marketsim/hubd/mmtp"
)

// GET /v1/sessions/{id}/events?after=N&max=M -> {events:[...], head:N}: the session's diagnostic history.
func (a *API) events(w http.ResponseWriter, r *http.Request) {
	e, err := a.m.Get(r.PathValue("id"))
	if err != nil {
		fail(w, 404, err)
		return
	}
	after, _ := strconv.ParseUint(r.URL.Query().Get("after"), 10, 64)
	max, _ := strconv.Atoi(r.URL.Query().Get("max"))
	evs, head := e.sess.Events(after, max)
	if evs == nil {
		evs = []mmtp.Event{}
	}
	writeJSON(w, 200, map[string]any{"events": evs, "head": head})
}

// POST /v1/sessions/{id}/fault {"fault":"skip_seq","param":0}
func (a *API) fault(w http.ResponseWriter, r *http.Request) {
	e, err := a.m.Get(r.PathValue("id"))
	if err != nil {
		fail(w, 404, err)
		return
	}
	var req struct {
		Fault string `json:"fault"`
		Param int    `json:"param"`
	}
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1<<16)).Decode(&req); err != nil {
		fail(w, 400, err)
		return
	}
	if !a.m.FaultsAllowed() {
		fail(w, 403, errors.New("fault injection is disabled on this hubd (HUBD_ALLOW_FAULTS)"))
		return
	}
	if err := e.sess.ArmFault(req.Fault, req.Param); err != nil {
		code := 400
		if errors.Is(err, mmtp.ErrFaultsDisabled) {
			code = 403
		}
		fail(w, code, err)
		return
	}
	writeJSON(w, 200, map[string]any{"ok": true, "armed": e.sess.ArmedFaults()})
}

// GET /v1/faults -> the catalog and whether this daemon allows injection.
func (a *API) faults(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, 200, map[string]any{"enabled": a.m.FaultsAllowed(), "faults": mmtp.FaultCatalog()})
}

// GET /v1/explain[?kind=conx_nack&code=3]: the reason tables, or one entry.
func (a *API) explain(w http.ResponseWriter, r *http.Request) {
	kind := r.URL.Query().Get("kind")
	if kind == "" {
		writeJSON(w, 200, mmtp.AllReasons())
		return
	}
	if _, ok := mmtp.AllReasons()[kind]; !ok {
		fail(w, 400, errors.New("unknown kind (conx_nack, start_nack, dcnx, err_ind)"))
		return
	}
	code, err := strconv.Atoi(r.URL.Query().Get("code"))
	if err != nil {
		fail(w, 400, errors.New("code must be a number"))
		return
	}
	writeJSON(w, 200, mmtp.Explain(kind, code))
}
