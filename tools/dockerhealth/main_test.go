package main

import (
	"testing"
	"time"
)

func mk(running bool, code int, policy, started string) inspect {
	var in inspect
	in.State.Running, in.State.ExitCode, in.State.StartedAt = running, code, started
	in.HostConfig.RestartPolicy.Name = policy
	return in
}

func TestCompletedOneShot(t *testing.T) {
	ts := "2026-10-21T08:00:00.123456789Z"
	cases := []struct {
		name string
		in   inspect
		want bool
	}{
		{"spool-init finished", mk(false, 0, "no", ts), true},
		{"one-shot failed", mk(false, 1, "no", ts), false},
		{"service that crashed (restart policy)", mk(false, 0, "unless-stopped", ts), false},
		{"running service", mk(true, 0, "no", ts), false},
		{"never started", mk(false, 0, "no", "0001-01-01T00:00:00Z"), false},
	}
	for _, c := range cases {
		if got := completedOneShot(c.in); got != c.want {
			t.Errorf("%s: got %v want %v", c.name, got, c.want)
		}
	}
}

func TestHealerCircuitBreaker(t *testing.T) {
	h := newHealer(90*time.Second, time.Hour, 2)
	t0 := time.Date(2026, 10, 23, 8, 0, 0, 0, time.UTC)
	at := func(s int) time.Time { return t0.Add(time.Duration(s) * time.Second) }
	if h.decide("c", "unhealthy", true, at(0)) || h.decide("c", "unhealthy", true, at(60)) {
		t.Fatal("must wait HEAL_AFTER")
	}
	if !h.decide("c", "unhealthy", true, at(95)) {
		t.Fatal("first restart after 90s unhealthy")
	}
	if h.decide("c", "unhealthy", true, at(150)) {
		t.Fatal("restarted container gets a fresh grace period")
	}
	if !h.decide("c", "unhealthy", true, at(190)) {
		t.Fatal("second restart")
	}
	if h.decide("c", "unhealthy", true, at(300)) || !h.gaveUp["c"] {
		t.Fatal("breaker must stop at HEAL_MAX and flag it")
	}
	h.decide("c", "healthy", true, at(400))
	if h.gaveUp["c"] {
		t.Fatal("healthy again clears the flag")
	}
	if h.decide("one-shot", "unhealthy", false, at(0)) || h.decide("one-shot", "unhealthy", false, at(500)) {
		t.Fatal("ineligible containers are never restarted")
	}
	if h.decide("s", "starting", true, at(0)) || h.decide("s", "starting", true, at(1000)) {
		t.Fatal("starting is not unhealthy")
	}
}
