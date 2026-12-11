package main

import (
	"bufio"
	"errors"
	"fmt"
	"io"
	"net"
	"strconv"
	"sync"
	"time"
)

// Minimal RESP2 client: pooled connections, AUTH, pipelining. Only what respd needs.
type redisPool struct {
	addr, password, db string
	free               chan *redisConn
}
type redisConn struct {
	c net.Conn
	r *bufio.Reader
}

func newPool(addr, password, db string, n int) *redisPool {
	return &redisPool{addr: addr, password: password, db: db, free: make(chan *redisConn, n)}
}

func (p *redisPool) get() (*redisConn, error) {
	select {
	case c := <-p.free:
		return c, nil
	default:
	}
	nc, err := net.DialTimeout("tcp", p.addr, 3*time.Second)
	if err != nil {
		return nil, err
	}
	if tc, ok := nc.(*net.TCPConn); ok {
		_ = tc.SetNoDelay(true)
	}
	c := &redisConn{c: nc, r: bufio.NewReaderSize(nc, 1<<16)}
	if p.password != "" {
		if _, err := c.do(30*time.Second, "AUTH", p.password); err != nil {
			nc.Close()
			return nil, err
		}
	}
	if p.db != "" && p.db != "0" {
		if _, err := c.do(30*time.Second, "SELECT", p.db); err != nil {
			nc.Close()
			return nil, err
		}
	}
	return c, nil
}
func (p *redisPool) put(c *redisConn, ok bool) {
	if !ok {
		c.c.Close()
		return
	}
	select {
	case p.free <- c:
	default:
		c.c.Close()
	}
}

func appendCmd(b []byte, args ...[]byte) []byte {
	b = append(b, '*')
	b = strconv.AppendInt(b, int64(len(args)), 10)
	b = append(b, '\r', '\n')
	for _, a := range args {
		b = append(b, '$')
		b = strconv.AppendInt(b, int64(len(a)), 10)
		b = append(b, '\r', '\n')
		b = append(b, a...)
		b = append(b, '\r', '\n')
	}
	return b
}

var errRedis = errors.New("redis error reply")

// readReply returns string/[]byte/int64/nil/[]any, or an error for an error reply.
func (c *redisConn) readReply() (any, error) {
	line, err := c.r.ReadBytes('\n')
	if err != nil {
		return nil, err
	}
	if len(line) < 3 {
		return nil, io.ErrUnexpectedEOF
	}
	body := line[1 : len(line)-2]
	switch line[0] {
	case '+':
		return string(body), nil
	case '-':
		return nil, fmt.Errorf("%w: %s", errRedis, body)
	case ':':
		n, _ := strconv.ParseInt(string(body), 10, 64)
		return n, nil
	case '$':
		n, _ := strconv.Atoi(string(body))
		if n < 0 {
			return nil, nil
		}
		buf := make([]byte, n+2)
		if _, err := io.ReadFull(c.r, buf); err != nil {
			return nil, err
		}
		return buf[:n], nil
	case '*':
		n, _ := strconv.Atoi(string(body))
		if n < 0 {
			return nil, nil
		}
		out := make([]any, n)
		var first error
		for i := range out {
			v, err := c.readReply()
			if err != nil {
				if errors.Is(err, errRedis) {
					if first == nil {
						first = err
					}
					continue
				}
				return nil, err
			}
			out[i] = v
		}
		return out, first
	}
	return nil, fmt.Errorf("bad RESP prefix %q", line[0])
}

func (c *redisConn) do(timeout time.Duration, args ...string) (any, error) {
	bs := make([][]byte, len(args))
	for i, a := range args {
		bs[i] = []byte(a)
	}
	_ = c.c.SetDeadline(time.Now().Add(timeout))
	if _, err := c.c.Write(appendCmd(nil, bs...)); err != nil {
		return nil, err
	}
	return c.readReply()
}

var _ = sync.Mutex{}
