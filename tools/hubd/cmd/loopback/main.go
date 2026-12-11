// loopback: a hub that answers its own orders. See internal/loopback.
//
//	loopback -in :20010 -out :20020 -mode fill -delay 5ms
//	loopback -accounts "USER1=pw1,USER2=pw2"      (default: open, any user/password)
package main

import (
	"flag"
	"fmt"
	"log"
	"os"
	"strings"
	"time"

	"marketsim/hubd/internal/loopback"
)

func main() {
	in := flag.String("in", ":20010", "orders-in listener (the app's SENDER connects here)")
	out := flag.String("out", ":20020", "responses-out listener (the app's RECEIVER connects here)")
	mode := flag.String("mode", "ack", "ack | fill | reject | echo | drop")
	delay := flag.Duration("delay", 0, "delay before a response is produced")
	rej := flag.String("reject-type", "0144", "type of the reject response")
	acc := flag.String("accounts", os.Getenv("LOOPBACK_ACCOUNTS"), "USER=pw,USER=pw (empty = open)")
	flag.Parse()
	m, err := loopback.ParseMode(*mode)
	if err != nil {
		log.Fatal(err)
	}
	cfg := loopback.Config{InAddr: *in, OutAddr: *out, Mode: m, Delay: *delay, RejectType: *rej}
	if *acc != "" {
		cfg.Accounts = map[string]string{}
		for _, kv := range strings.Split(*acc, ",") {
			u, p, _ := strings.Cut(strings.TrimSpace(kv), "=")
			cfg.Accounts[u] = p
		}
	}
	h, err := loopback.Start(cfg)
	if err != nil {
		log.Fatal(err)
	}
	fmt.Printf("loopback hub: orders-in %s, responses-out %s, mode %s\n", h.InAddr(), h.OutAddr(), m)
	var prev loopback.Stats
	for range time.Tick(time.Second) {
		s := h.Stats()
		if s != prev {
			fmt.Printf("in=%d out=%d queued=%d dropped=%d seqerr=%d conns(in/out)=%d/%d\n",
				s.OrdersIn, s.ResponsesOut, s.Queued, s.Dropped, s.SeqErrors, s.InConns, s.OutConns)
			prev = s
		}
	}
}
