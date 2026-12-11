// hubd -- owns the MMTP hub connections of the market simulator.
//
// The Python backends used to open the sender/receiver sockets themselves, which welded a user's hub
// session to one backend process and put the whole wire protocol (framing, windows, SYNC) on a Python
// event loop. hubd moves that into a small Go daemon. Backends become thin HTTP clients:
//
//	POST   /v1/sessions                    open a sender/receiver session (blocks until START handshake is done)
//	POST   /v1/sessions/{id}/orders        send a batch (window-aware, one write per window)
//	GET    /v1/sessions/{id}/responses     long-poll the received hub responses (cursor based)
//	DELETE /v1/sessions/{id}               graceful DCNX-REQ and close
//
// Config (env): HUBD_LISTEN (default 127.0.0.1:9300), HUBD_TOKEN or HUBD_TOKEN_FILE (bearer token; required
// unless listening on loopback), HUBD_RING (responses buffered per receiver, default 200000),
// HUBD_ALLOW_FAULTS=1 (permit protocol fault injection, test hubs only).
package main

import (
	"context"
	"errors"
	"log"
	"net"
	"net/http"
	"os"
	"os/signal"
	"strconv"
	"strings"
	"syscall"
	"time"
)

func env(k, d string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return d
}

func secret(name string) string {
	if p := os.Getenv(name + "_FILE"); p != "" {
		b, err := os.ReadFile(p)
		if err != nil {
			log.Fatalf("%s_FILE: %v", name, err)
		}
		return strings.TrimSpace(string(b))
	}
	return os.Getenv(name)
}

func isLoopback(addr string) bool {
	host, _, err := net.SplitHostPort(addr)
	if err != nil {
		return false
	}
	ip := net.ParseIP(host)
	return host == "localhost" || (ip != nil && ip.IsLoopback())
}

func main() {
	if len(os.Args) > 1 && os.Args[1] == "-healthcheck" { // for the scratch image (no curl)
		_, port, _ := net.SplitHostPort(env("HUBD_LISTEN", "127.0.0.1:9300"))
		resp, err := http.Get("http://127.0.0.1:" + port + "/healthz")
		if err != nil || resp.StatusCode != 200 {
			os.Exit(1)
		}
		return
	}
	listen := env("HUBD_LISTEN", "127.0.0.1:9300")
	token := secret("HUBD_TOKEN")
	if token == "" && !isLoopback(listen) {
		log.Fatal("refusing to listen on " + listen + " without HUBD_TOKEN / HUBD_TOKEN_FILE")
	}
	ringCap, _ := strconv.Atoi(env("HUBD_RING", "200000"))
	if ringCap < 1000 {
		ringCap = 1000
	}
	m := NewManager(ringCap)
	if ra := env("RESPD_ADDR", ""); ra != "" {
		rs, _ := strconv.Atoi(env("RESPD_RETRY_SECONDS", "5"))
		m.EnablePush(ra, time.Duration(rs)*time.Second)
		log.Printf("response push to respd at %s enabled", ra)
	}
	if env("HUBD_ALLOW_FAULTS", "") == "1" {
		m.AllowFaults(true)
		log.Print("WARNING: protocol fault injection is ENABLED (HUBD_ALLOW_FAULTS=1); never use against a production hub")
	}
	api := &API{m: m, token: token, start: time.Now()}
	srv := &http.Server{Addr: listen, Handler: api.Handler(), ReadHeaderTimeout: 10 * time.Second}

	go func() {
		log.Printf("hubd listening on %s (ring %d, auth %v)", listen, ringCap, token != "")
		if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
			log.Fatal(err)
		}
	}()
	sig := make(chan os.Signal, 1)
	signal.Notify(sig, syscall.SIGINT, syscall.SIGTERM)
	<-sig
	log.Print("shutting down: closing hub sessions gracefully")
	m.CloseAll()
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	srv.Shutdown(ctx)
}
