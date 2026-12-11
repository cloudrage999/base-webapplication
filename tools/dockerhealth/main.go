// dockerhealth: Prometheus exporter for container state (up/down, health, restarts, OOM).
// Talks to the Docker API through a READ-ONLY socket proxy (DOCKER_HOST=http://dockerproxy:2375),
// never to the raw socket. Standard library only.
package main

import (
	"encoding/json"
	"fmt"
	"log"
	"net/http"
	"os"
	"sort"
	"strings"
	"time"
)

type container struct {
	ID    string   `json:"Id"`
	Names []string `json:"Names"`
	State string   `json:"State"`
}
type inspect struct {
	RestartCount int `json:"RestartCount"`
	HostConfig   struct {
		RestartPolicy struct{ Name string } `json:"RestartPolicy"`
	} `json:"HostConfig"`
	State struct {
		Running   bool                     `json:"Running"`
		OOMKilled bool                     `json:"OOMKilled"`
		ExitCode  int                      `json:"ExitCode"`
		StartedAt string                   `json:"StartedAt"`
		Health    *struct{ Status string } `json:"Health"`
	} `json:"State"`
}

var (
	host   = env("DOCKER_HOST", "http://dockerproxy:2375")
	prefix = env("NAME_PREFIX", "marketsim-")
	client = &http.Client{Timeout: 5 * time.Second}
)

func env(k, d string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return d
}

func get(path string, out any) error {
	r, err := client.Get(strings.TrimRight(strings.Replace(host, "tcp://", "http://", 1), "/") + path)
	if err != nil {
		return err
	}
	defer r.Body.Close()
	if r.StatusCode != 200 {
		return fmt.Errorf("%s: HTTP %d", path, r.StatusCode)
	}
	return json.NewDecoder(r.Body).Decode(out)
}

func healthCode(s string) int { // 2 healthy, 1 starting, 0 unhealthy, -1 no healthcheck
	switch s {
	case "healthy":
		return 2
	case "starting":
		return 1
	case "unhealthy":
		return 0
	}
	return -1
}

// completedOneShot: a container that is MEANT to run once and stop (restart: "no", e.g. spool-init) and exited with
// code 0. It is finished, not down.
func completedOneShot(in inspect) bool {
	return !in.State.Running && in.State.ExitCode == 0 && in.HostConfig.RestartPolicy.Name == "no" && in.State.StartedAt != "" &&
		!strings.HasPrefix(in.State.StartedAt, "0001-")
}

func metrics(w http.ResponseWriter, _ *http.Request) {
	var list []container
	if err := get("/containers/json?all=1", &list); err != nil {
		w.WriteHeader(502)
		fmt.Fprintf(w, "# docker api error: %v\nmarketsim_dockerhealth_up 0\n", err)
		return
	}
	sort.Slice(list, func(i, j int) bool { return list[i].Names[0] < list[j].Names[0] })
	var b strings.Builder
	b.WriteString("marketsim_dockerhealth_up 1\n")
	for _, c := range list {
		name := strings.TrimPrefix(c.Names[0], "/")
		if !strings.HasPrefix(name, prefix) && name != "redpanda" {
			continue
		}
		var in inspect
		if err := get("/containers/"+c.ID+"/json", &in); err != nil {
			continue
		}
		h := "none"
		if in.State.Health != nil {
			h = in.State.Health.Status
		}
		l := fmt.Sprintf(`{container=%q}`, name)
		up := 0
		if in.State.Running {
			up = 1
		}
		hc := healthCode(h)
		done := completedOneShot(in)
		if done { // a finished one-shot is OK: up/healthy, plus an explicit marker so dashboards can show "completed"
			up, hc = 1, 2
		}
		fmt.Fprintf(&b, "marketsim_container_up%s %d\n", l, up)
		fmt.Fprintf(&b, "marketsim_container_health%s %d\n", l, hc)
		completed := 0
		if done {
			completed = 1
		}
		fmt.Fprintf(&b, "marketsim_container_completed%s %d\n", l, completed)
		fmt.Fprintf(&b, "marketsim_container_restarts%s %d\n", l, in.RestartCount)
		oom := 0
		if in.State.OOMKilled {
			oom = 1
		}
		fmt.Fprintf(&b, "marketsim_container_oom_killed%s %d\n", l, oom)
		fmt.Fprintf(&b, "marketsim_container_exit_code%s %d\n", l, in.State.ExitCode)
		if t, err := time.Parse(time.RFC3339Nano, in.State.StartedAt); err == nil && in.State.Running {
			fmt.Fprintf(&b, "marketsim_container_uptime_seconds%s %.0f\n", l, time.Since(t).Seconds())
		}
	}
	healMetrics(&b)
	w.Header().Set("Content-Type", "text/plain; version=0.0.4")
	fmt.Fprint(w, b.String())
}

// ---- self-healing ------------------------------------------------------------------------------------------------
// Docker restarts a container that EXITS (restart policy) but never one that stays "unhealthy". This loop restarts such
// containers after they have been unhealthy for HEAL_AFTER, with a circuit breaker: at most HEAL_MAX restarts per
// HEAL_WINDOW per container, then it stops trying (a restart loop only hides the fault) and reports it as a metric the alert
// rules page on. Only containers that have a restart policy and are not one-shots are touched. HEAL=0 turns it off.

type healer struct {
	after, window time.Duration
	max           int
	since         map[string]time.Time   // first moment seen unhealthy
	restarts      map[string][]time.Time // restart times inside the window
	total         map[string]int
	failed        map[string]int
	gaveUp        map[string]bool
}

func newHealer(after, window time.Duration, max int) *healer {
	return &healer{after: after, window: window, max: max, since: map[string]time.Time{}, restarts: map[string][]time.Time{},
		total: map[string]int{}, failed: map[string]int{}, gaveUp: map[string]bool{}}
}

// decide is called once per container per tick; it returns true when the container should be restarted now.
func (h *healer) decide(name, health string, eligible bool, now time.Time) bool {
	if health != "unhealthy" || !eligible {
		delete(h.since, name)
		if health == "healthy" {
			delete(h.gaveUp, name)
		}
		return false
	}
	t0, seen := h.since[name]
	if !seen {
		h.since[name] = now
		return false
	}
	if now.Sub(t0) < h.after {
		return false
	}
	recent := h.restarts[name][:0]
	for _, r := range h.restarts[name] {
		if now.Sub(r) < h.window {
			recent = append(recent, r)
		}
	}
	h.restarts[name] = recent
	if len(recent) >= h.max {
		h.gaveUp[name] = true
		return false
	}
	h.restarts[name] = append(recent, now)
	h.since[name] = now // give the restarted container a full HEAL_AFTER to become healthy
	return true
}

func post(path string) error {
	r, err := client.Post(strings.TrimRight(strings.Replace(host, "tcp://", "http://", 1), "/")+path, "application/json", nil)
	if err != nil {
		return err
	}
	defer r.Body.Close()
	if r.StatusCode != 204 && r.StatusCode != 200 {
		return fmt.Errorf("%s: HTTP %d", path, r.StatusCode)
	}
	return nil
}

var heal *healer

func healLoop(every time.Duration) {
	for range time.Tick(every) {
		var list []container
		if err := get("/containers/json?all=1", &list); err != nil {
			continue
		}
		for _, c := range list {
			name := strings.TrimPrefix(c.Names[0], "/")
			if !strings.HasPrefix(name, prefix) && name != "redpanda" {
				continue
			}
			var in inspect
			if err := get("/containers/"+c.ID+"/json", &in); err != nil || in.State.Health == nil {
				continue
			}
			eligible := in.State.Running && in.HostConfig.RestartPolicy.Name != "no" && name != "marketsim-dockerproxy"
			if heal.decide(name, in.State.Health.Status, eligible, time.Now()) {
				log.Printf("heal: %s unhealthy for %s -> restarting", name, heal.after)
				if err := post("/containers/" + c.ID + "/restart?t=20"); err != nil {
					log.Printf("heal: restart %s failed: %v", name, err)
					heal.failed[name]++
				} else {
					heal.total[name]++ // counted only when Docker accepted the restart
				}
			}
		}
	}
}

func healMetrics(b *strings.Builder) {
	if heal == nil {
		return
	}
	names := make([]string, 0, len(heal.total))
	for n := range heal.total {
		names = append(names, n)
	}
	for n := range heal.gaveUp {
		if _, ok := heal.total[n]; !ok {
			names = append(names, n)
		}
	}
	for n := range heal.failed {
		if _, ok := heal.total[n]; !ok && !heal.gaveUp[n] {
			names = append(names, n)
		}
	}
	sort.Strings(names)
	for _, n := range names {
		g := 0
		if heal.gaveUp[n] {
			g = 1
		}
		fmt.Fprintf(b, "marketsim_heal_restarts_total{container=%q} %d\nmarketsim_heal_restart_failures_total{container=%q} %d\nmarketsim_heal_gave_up{container=%q} %d\n", n, heal.total[n], n, heal.failed[n], n, g)
	}
}

func main() {
	if len(os.Args) > 1 && os.Args[1] == "-healthcheck" { // for the container HEALTHCHECK (no curl in scratch)
		r, err := client.Get("http://127.0.0.1:9101/healthz")
		if err != nil || r.StatusCode != 200 {
			os.Exit(1)
		}
		return
	}
	if env("HEAL", "1") == "1" {
		after, _ := time.ParseDuration(env("HEAL_AFTER", "90s"))
		window, _ := time.ParseDuration(env("HEAL_WINDOW", "1h"))
		max := 3
		fmt.Sscanf(env("HEAL_MAX", "3"), "%d", &max)
		heal = newHealer(after, window, max)
		go healLoop(10 * time.Second)
		log.Printf("self-healing on: restart after %s unhealthy, at most %d per %s", after, max, window)
	}
	http.HandleFunc("/metrics", metrics)
	http.HandleFunc("/healthz", func(w http.ResponseWriter, _ *http.Request) { fmt.Fprint(w, "ok") })
	log.Printf("dockerhealth on :9101 (docker=%s)", host)
	log.Fatal(http.ListenAndServe(":9101", nil))
}
