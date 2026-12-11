// Package main: the order-encoding core. A line-for-line port of backend/app/order_generator.py::_build_order_lines
// (+ SLEMessageParser.build) driven by layout.json, which scripts/gen_golden.py exports from the Python definitions.
// encode_test.go proves byte-for-byte equality with Python on fixed inputs.
package main

import (
	_ "embed"
	"encoding/json"
	"fmt"
	"math"
	"math/rand/v2"
	"strconv"
	"strings"
)

//go:embed layout.json
var layoutJSON []byte

type leaf struct {
	key      string
	off, len int
}
type variant struct {
	size   int
	leaves []leaf
}
type layoutT struct {
	plain, cross                    variant
	adminSize, brokerOff, brokerLen int
}

var layout layoutT

func init() {
	var raw struct {
		Plain, Cross struct {
			Size   int
			Leaves [][3]json.RawMessage
		}
		AdminSize int `json:"admin_size"`
		BrokerOff int `json:"broker_off"`
		BrokerLen int `json:"broker_len"`
	}
	if err := json.Unmarshal(layoutJSON, &raw); err != nil {
		panic(err)
	}
	conv := func(s struct {
		Size   int
		Leaves [][3]json.RawMessage
	}) variant {
		v := variant{size: s.Size}
		for _, l := range s.Leaves {
			var k string
			var o, n int
			_ = json.Unmarshal(l[0], &k)
			_ = json.Unmarshal(l[1], &o)
			_ = json.Unmarshal(l[2], &n)
			v.leaves = append(v.leaves, leaf{k, o, n})
		}
		return v
	}
	layout = layoutT{conv(raw.Plain), conv(raw.Cross), raw.AdminSize, raw.BrokerOff, raw.BrokerLen}
}

// Meta is everything about a job that is the same for every chunk.
type Meta struct {
	QtyBound          map[string]*float64 `json:"qty_bound_by_side"`
	PriceDecimals     int                 `json:"price_decimals"`
	PriceIsBlank      bool                `json:"price_is_blank"`
	PriceQtick        float64             `json:"price_qtick"`
	StopPriceDecimals int                 `json:"stop_price_decimals"`
	StopPriceIsBlank  bool                `json:"stop_price_is_blank"`
	StopPriceQtick    float64             `json:"stop_price_qtick"`
	ISIN              string              `json:"isin"`
	DateStr           string              `json:"date_str"`
	DatetimeStr       string              `json:"datetime_str"`
	Overrides         map[string]string   `json:"overrides"`
	AccountsPool      []string            `json:"accounts_pool"`
	NamePrefix        string              `json:"name_prefix"`
}

// Chunk holds the sampled numbers for a slice of orders.
type Chunk struct {
	Sides         string    `json:"sides"`
	Qty           []float64 `json:"qty"`
	Price         []float64 `json:"price"`
	Stop          []float64 `json:"stop"`
	CounterOffset int       `json:"counter_offset"`
	// Acct / AcctBuy: the client of every order, dealt out evenly by the backend (plan_accounts in order_generator.py). When present they
	// replace the random pick below, so Go and Python give every client the same number of orders.
	Acct    []string `json:"acct,omitempty"`
	AcctBuy []string `json:"acct_buy,omitempty"`
}

// ---- Python-compatible helpers (strings are sequences of characters, not bytes) -------------------------------

func runes(s string) []rune { return []rune(s) }

func head(s string, n int) string {
	r := runes(s)
	if len(r) > n {
		r = r[:n]
	}
	return string(r)
}

func ljust(s string, n int, pad rune) string {
	r := runes(s)
	for len(r) < n {
		r = append(r, pad)
	}
	return string(r)
}

// pyZfill mirrors str.zfill (sign-aware).
func pyZfill(s string, n int) string {
	if len(s) >= n {
		return s
	}
	sign := ""
	if s != "" && (s[0] == '-' || s[0] == '+') {
		sign, s = s[:1], s[1:]
	}
	return sign + strings.Repeat("0", n-len(sign)-len(s)) + s
}

func tail(s string, n int) string {
	r := runes(s)
	if len(r) > n {
		r = r[len(r)-n:]
	}
	return string(r)
}

func roundInt(f float64) (int64, error) {
	if math.IsNaN(f) || math.IsInf(f, 0) {
		return 0, fmt.Errorf("cannot round %v", f)
	}
	return int64(math.RoundToEven(f)), nil
}

func zfillNumericF(v float64, length int) (string, error) {
	n, err := roundInt(v)
	if err != nil {
		return "", err
	}
	return tail(pyZfill(strconv.FormatInt(n, 10), length), length), nil
}

// zfillNumericS: value arrives as a string override; unparsable -> 0 (as Python's try/except).
func zfillNumericS(v string, length int) (string, error) {
	f, err := strconv.ParseFloat(strings.TrimSpace(v), 64)
	if err != nil {
		f = 0
	}
	return zfillNumericF(f, length)
}

func encodePrice(value float64, decimals int, qtick float64) (string, string, error) {
	neg := value < 0
	scaledF := math.Abs(value) * math.Pow10(decimals)
	scaled, err := roundInt(scaledF)
	if err != nil {
		return "", "", err
	}
	gran, _ := roundInt(qtick * math.Pow10(decimals))
	if gran > 0 {
		q, err := roundInt(float64(scaled) / float64(gran))
		if err != nil {
			return "", "", err
		}
		scaled = q * gran
	}
	if decimals < 0 || decimals > 9 {
		return "", "", fmt.Errorf("price decimals out of range: %d", decimals)
	}
	ift := "0123456789"
	if neg {
		ift = "ABCDEFGHIJ"
	}
	return string(ift[decimals]), tail(pyZfill(strconv.FormatInt(scaled, 10), 9), 9), nil
}

func lrfIntAdfMsg(prefix string, counter int) string {
	if prefix == "" {
		prefix = "ORD"
	}
	name := ljust(head(prefix, 6), 6, '0')
	w := 16 - len(runes(name))
	return name + tail(pyZfill(strconv.Itoa(counter), w), w)
}

func deriveBroker(account string) string { return head(ljust(head(account, 3), 3, ' ')+"     ", 8) }
func deriveCidNgSai(broker, cvil, csec string) string {
	return head(ljust(head(broker, 3), 3, ' ')+cvil+csec, 8)
}
func deriveCbq(broker string) string { return head(ljust(head(broker, 3), 3, ' ')+"-", 4) }

// ---- encoder ---------------------------------------------------------------------------------------------------

type ovEntry struct {
	k     int
	v     string
	cross bool // key exists only on cross orders
}

type Encoder struct {
	meta  Meta
	rng   *rand.Rand
	keyIx map[string]int // every leaf key of either variant -> index into vals
	vals  []string
	lv    [2][]int // per variant: key index of each leaf
	ovs   []ovEntry
}

func NewEncoder(m Meta, rng *rand.Rand) *Encoder {
	e := &Encoder{meta: m, rng: rng, keyIx: map[string]int{}}
	plainKeys := map[string]bool{}
	for vi, v := range []variant{layout.plain, layout.cross} {
		for _, l := range v.leaves {
			ix, ok := e.keyIx[l.key]
			if !ok {
				ix = len(e.keyIx)
				e.keyIx[l.key] = ix
			}
			e.lv[vi] = append(e.lv[vi], ix)
			if vi == 0 {
				plainKeys[l.key] = true
			}
		}
	}
	e.vals = make([]string, len(e.keyIx))
	for k, v := range m.Overrides {
		if ix, ok := e.keyIx[k]; ok {
			e.ovs = append(e.ovs, ovEntry{ix, v, !plainKeys[k]})
		}
	}
	return e
}

func isASCII(s string) bool {
	for i := 0; i < len(s); i++ {
		if s[i] >= 0x80 {
			return false
		}
	}
	return true
}

func (e *Encoder) choice(pool []string) string { return pool[e.rng.IntN(len(pool))] }

func (e *Encoder) qtyBound(side byte) *float64 {
	if side == 'A' {
		return e.meta.QtyBound["buy"]
	}
	return e.meta.QtyBound["sell"]
}

func (e *Encoder) ov(key, def string) string {
	if v, ok := e.meta.Overrides[key]; ok {
		return v
	}
	return def
}

// Build returns the lines and the (de-duplicated) warnings of one chunk.
func (e *Encoder) Build(c Chunk) ([]string, []string, error) {
	m := e.meta
	n := len(c.Sides)
	if len(c.Qty) != n || len(c.Price) != n || len(c.Stop) != n {
		return nil, nil, fmt.Errorf("chunk arrays have different lengths")
	}
	var warnings []string
	warned := false
	lines := make([]string, 0, n)
	sides := runes(c.Sides)
	for i := 0; i < n; i++ {
		side := byte(sides[i])
		q := c.Qty[i]
		if b := e.qtyBound(side); b != nil && *b < q {
			q = *b
		}
		if q < 0 {
			q = 0
		}
		var sellAccount, account, broker string
		if len(c.Acct) == n {
			account = c.Acct[i]
			if side == '2' {
				sellAccount = account
				if len(c.AcctBuy) == n && c.AcctBuy[i] != "" {
					account = c.AcctBuy[i]
				}
				broker = deriveBroker(sellAccount)
			} else {
				broker = deriveBroker(account)
			}
		} else if side == '2' {
			if len(m.AccountsPool) > 0 {
				sellAccount = e.choice(m.AccountsPool)
			}
			broker = deriveBroker(sellAccount)
			prefix := ""
			if sellAccount != "" {
				prefix = head(sellAccount, 3)
			}
			var match []string
			if prefix != "" {
				for _, a := range m.AccountsPool {
					if head(a, 3) == prefix && a != sellAccount {
						match = append(match, a)
					}
				}
			}
			if len(match) == 0 {
				if prefix != "" {
					for _, a := range m.AccountsPool {
						if head(a, 3) == prefix {
							match = append(match, a)
						}
					}
				} else {
					match = m.AccountsPool
				}
				if len(m.AccountsPool) > 0 && !warned {
					warnings = append(warnings, "Cross orders need at least two DIFFERENT accounts sharing the same broker prefix in "+
						"the loaded pool — some cross orders may reuse the same account on both legs. Load a "+
						"broader query (e.g. matching more NCPTEOMSB values under that broker) to fix this.")
					warned = true
				}
			}
			if len(match) > 0 {
				account = e.choice(match)
			} else {
				account = sellAccount
			}
		} else {
			if len(m.AccountsPool) > 0 {
				account = e.choice(m.AccountsPool)
			}
			broker = deriveBroker(account)
		}

		cvil, ok := m.Overrides["AdonCompOmAplKL_CBIC_CVilMbr"]
		if !ok {
			cvil = []string{"98", "96"}[e.rng.IntN(2)]
		}
		csec, ok := m.Overrides["AdonCompOmAplKL_CBIC_CSec"]
		if !ok {
			csec = "001"
		}

		ift, qmt := " ", strings.Repeat(" ", 9)
		if !m.PriceIsBlank {
			var err error
			if ift, qmt, err = encodePrice(c.Price[i], m.PriceDecimals, m.PriceQtick); err != nil {
				return nil, nil, err
			}
		}
		sIft, sQmt := " ", strings.Repeat(" ", 9)
		if !m.StopPriceIsBlank {
			var err error
			if sIft, sQmt, err = encodePrice(c.Stop[i], m.StopPriceDecimals, m.StopPriceQtick); err != nil {
				return nil, nil, err
			}
		}
		qtyS, err := zfillNumericF(q, 12)
		if err != nil {
			return nil, nil, err
		}
		zf := func(key string) (string, error) {
			if v, ok := m.Overrides[key]; ok {
				return zfillNumericS(v, 12)
			}
			return strings.Repeat("0", 12), nil
		}
		qMin, err := zf("QTitMinOM")
		if err != nil {
			return nil, nil, err
		}
		qDvl, err := zf("QTitDvlOM")
		if err != nil {
			return nil, nil, err
		}
		qRest, err := zf("QRestModAtd")
		if err != nil {
			return nil, nil, err
		}

		cpy := e.ov("AdonCompOmAplKL_CBIC_CPyMbr", "IR")
		dh := e.ov("AdonCompOmAplKL_DHSaiOmAdf", m.DatetimeStr)
		vals := e.vals
		for j := range vals {
			vals[j] = ""
		}
		set := func(k, v string) { vals[e.keyIx[k]] = v }
		set("LRfIntAdfMsg", lrfIntAdfMsg(m.NamePrefix, c.CounterOffset+i+1))
		set("CFon", "0001")
		set("DSaiOM", e.ov("DSaiOM", m.DateStr))
		set("NSeqOM", "000000")
		set("CValISIN", m.ISIN)
		set("ISensOM", string(side))
		set("QTitTotOM", qtyS)
		set("YPLimSaiOM", e.ov("YPLimSaiOM", "L"))
		set("PLimSaiOM_IFt", ift)
		set("PLimSaiOM_QMt", qmt)
		set("YValiOmNSC", e.ov("YValiOmNSC", "J"))
		set("DValiOM", e.ov("DValiOM", m.DateStr))
		set("QTitMinOM", qMin)
		set("QTitDvlOM", qDvl)
		set("CIdAdfEmet", broker)
		set("YOM", e.ov("YOM", " "))
		set("ICfmOM", e.ov("ICfmOM", "0"))
		set("IOMTrtPov", e.ov("IOMTrtPov", "0"))
		set("PDchOmStop_IFt", e.ov("PDchOmStop_IFt", sIft))
		set("PDchOmStop_QMt", e.ov("PDchOmStop_QMt", sQmt))
		set("QRestModAtd", qRest)
		set("AdonCompOmAplKL_CIdNgSai", deriveCidNgSai(broker, cvil, csec))
		set("AdonCompOmAplKL_YCpteOM", e.ov("AdonCompOmAplKL_YCpteOM", "1"))
		set("AdonCompOmAplKL_NCptePosIptOm", account)
		set("AdonCompOmAplKL_CIdOmNg", e.ov("AdonCompOmAplKL_CIdOmNg", ""))
		set("AdonCompOmAplKL_DHSaiOmAdf", dh)
		set("AdonCompOmAplKL_CBIC_CBq", deriveCbq(broker))
		set("AdonCompOmAplKL_CBIC_CPyMbr", cpy)
		set("AdonCompOmAplKL_CBIC_CVilMbr", cvil)
		set("AdonCompOmAplKL_CBIC_CSec", csec)
		set("AdonCompOmAplKL_LSaiOM", e.ov("AdonCompOmAplKL_LSaiOM", ""))
		set("AdonCompOmAplKL_CIdMbrDestGupOm", e.ov("AdonCompOmAplKL_CIdMbrDestGupOm", ""))
		if side == '2' {
			set("CIdNgSai_cross", deriveCidNgSai(broker, cvil, csec))
			set("YCpteOM_cross", e.ov("YCpteOM_cross", "1"))
			set("NCptePosIptOm_cross", sellAccount)
			set("CIdOmNg_cross", e.ov("CIdOmNg_cross", ""))
			set("DHSaiOmAdf_cross", dh)
			set("CBq_cross", deriveCbq(broker))
			set("CPyMbr_cross", cpy)
			set("CVilMbr_cross", cvil)
			set("CSec_cross", csec)
			set("LSaiOM_cross", e.ov("LSaiOM_cross", ""))
			set("CIdMbrDestGupOm_cross", e.ov("CIdMbrDestGupOm_cross", ""))
		}
		for _, o := range e.ovs { // manual overrides win over everything computed above
			if o.cross && side != '2' {
				continue
			}
			vals[o.k] = o.v
		}

		v, vi := layout.plain, 0
		if side == '2' {
			v, vi = layout.cross, 1
		}
		lines = append(lines, e.assemble(v, e.lv[vi], vals, broker))
		continue
	}
	return lines, warnings, nil
}

// assemble writes the admin block + SLE message. ASCII (always, in practice) takes the byte path; anything else falls
// back to character (rune) semantics exactly like Python's str.
func (e *Encoder) assemble(v variant, lv []int, vals []string, broker string) string {
	ascii := isASCII(broker)
	for _, ix := range lv {
		if ascii && !isASCII(vals[ix]) {
			ascii = false
		}
	}
	if !ascii {
		return assembleRunes(v, lv, vals, broker)
	}
	buf := make([]byte, layout.adminSize+v.size)
	for j := range buf {
		buf[j] = ' '
	}
	bl := broker
	if len(bl) > layout.brokerLen {
		bl = bl[:layout.brokerLen]
	}
	copy(buf[layout.brokerOff:], bl)
	base := layout.adminSize
	for li, l := range v.leaves {
		val := vals[lv[li]]
		if len(val) > l.len {
			val = val[:l.len]
		}
		for k := 0; k < len(val); k++ {
			if p := l.off + k; p < v.size {
				buf[base+p] = val[k]
			}
		}
	}
	return string(buf)
}

func assembleRunes(v variant, lv []int, vals []string, broker string) string {
	msg := make([]rune, v.size)
	for j := range msg {
		msg[j] = ' '
	}
	for li, l := range v.leaves {
		for k, ch := range []rune(ljust(vals[lv[li]], l.len, ' '))[:l.len] {
			if p := l.off + k; p < v.size {
				msg[p] = ch
			}
		}
	}
	admin := make([]rune, layout.adminSize)
	for j := range admin {
		admin[j] = ' '
	}
	for j, ch := range []rune(ljust(head(broker, layout.brokerLen), layout.brokerLen, ' ')) {
		admin[layout.brokerOff+j] = ch
	}
	return string(admin) + string(msg)
}
