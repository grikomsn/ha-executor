// setup-gate stands in front of Executor and keeps its first-run setup private.
//
// A fresh Executor makes whoever opens it first the owner of the instance,
// with no setup secret. Through the built-in Cloudflare Tunnel or Tailscale
// Funnel the address is public from the first start, so until Executor reports
// that setup is done (GET /api/auth/self-host/config answers "setup": false),
// every request except /health needs a cookie that only someone who can read
// the app's log can get: the log shows a one-time setup code, and entering it
// on the page served here sets the cookie.
//
// Once setup is done it forwards everything unchanged. It always appends the
// connecting address to X-Forwarded-For, so Executor, which trusts only
// 127.0.0.1 to set that header, sees each visitor's address behind cloudflared
// and Tailscale Serve, and a LAN client's own address on the host port.
//
// Usage: setup-gate LISTEN UPSTREAM ORIGIN
//
//	setup-gate :4400 http://127.0.0.1:4401 https://executor.example.com
package main

import (
	"crypto/rand"
	"crypto/subtle"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"html/template"
	"io"
	"log"
	"math/big"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

const (
	// SetupPath receives the setup code form. It is answered only while the
	// gate is closed; afterwards Executor gets the path like any other.
	SetupPath  = "/.ha-setup-gate"
	CookieName = "ha_executor_setup"
	// Unambiguous letters and digits: no 0/O or 1/I. 12 of them are 60 bits.
	codeAlphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
	codeLength   = 12
	// Wrong codes allowed per window before the form refuses for a while.
	maxFailures   = 10
	failureWindow = 10 * time.Minute
)

type Gate struct {
	upstream *url.URL
	origin   string
	proxy    *httputil.ReverseProxy
	client   *http.Client
	code     string // without dashes
	session  string // cookie value
	logf     func(format string, args ...any)

	open      atomic.Bool
	announced bool // only touched by Poll

	mu       sync.Mutex
	failures []time.Time
	now      func() time.Time
}

func NewGate(upstream *url.URL, origin string, logf func(string, ...any)) (*Gate, error) {
	code, err := randomCode()
	if err != nil {
		return nil, err
	}
	session := make([]byte, 32)
	if _, err := rand.Read(session); err != nil {
		return nil, err
	}
	proxy := httputil.NewSingleHostReverseProxy(upstream)
	// MCP's streamable HTTP and the dashboard's live updates stream responses.
	proxy.FlushInterval = -1
	proxy.ErrorHandler = func(w http.ResponseWriter, r *http.Request, err error) {
		http.Error(w, "Executor is not answering yet. Try again in a moment.", http.StatusBadGateway)
	}
	return &Gate{
		upstream: upstream,
		origin:   origin,
		proxy:    proxy,
		// /health and every other request can wait behind a storage commit on
		// a slow disk; upstream documents up to about 30 seconds.
		client:  &http.Client{Timeout: 30 * time.Second},
		code:    code,
		session: hex.EncodeToString(session),
		logf:    logf,
		now:     time.Now,
	}, nil
}

func randomCode() (string, error) {
	var b strings.Builder
	limit := big.NewInt(int64(len(codeAlphabet)))
	for i := 0; i < codeLength; i++ {
		n, err := rand.Int(rand.Reader, limit)
		if err != nil {
			return "", err
		}
		b.WriteByte(codeAlphabet[n.Int64()])
	}
	return b.String(), nil
}

// DisplayCode is the code as the log shows it: ABCD-EFGH-JKLM.
func (g *Gate) DisplayCode() string {
	var parts []string
	for i := 0; i < len(g.code); i += 4 {
		parts = append(parts, g.code[i:min(i+4, len(g.code))])
	}
	return strings.Join(parts, "-")
}

func normalize(code string) string {
	code = strings.ToUpper(code)
	return strings.NewReplacer("-", "", " ", "", "\t", "").Replace(code)
}

// setupDone asks Executor whether its first-run setup has happened.
func (g *Gate) setupDone() (bool, error) {
	response, err := g.client.Get(g.upstream.JoinPath("/api/auth/self-host/config").String())
	if err != nil {
		return false, err
	}
	defer response.Body.Close()
	if response.StatusCode != http.StatusOK {
		return false, fmt.Errorf("status %d", response.StatusCode)
	}
	var config struct {
		Setup *bool `json:"setup"`
	}
	if err := json.NewDecoder(io.LimitReader(response.Body, 64<<10)).Decode(&config); err != nil {
		return false, err
	}
	if config.Setup == nil {
		return false, errors.New(`no "setup" field`)
	}
	return !*config.Setup, nil
}

// Poll checks Executor once and reports whether the gate is open. It opens
// for good the first time Executor says setup is done: going back would need
// an empty database, which only a restart can bring.
func (g *Gate) Poll() bool {
	if g.open.Load() {
		return true
	}
	done, err := g.setupDone()
	switch {
	case err != nil:
		// Still starting (503), or busy: ask again.
	case done:
		g.open.Store(true)
		if g.announced {
			g.logf("Setup is done. The gate is open and forwards everything to Executor.")
		} else {
			g.logf("Executor is already set up. The gate is open and forwards everything.")
		}
	case !g.announced:
		g.announced = true
		g.logf("Executor has no owner yet, and whoever sets it up becomes its owner.")
		g.logf("Until that is done, %s asks for this one-time setup code:", g.origin)
		g.logf("  setup code: %s", g.DisplayCode())
		g.logf("Open %s, enter the code, then create your administrator account.", g.origin)
	}
	return g.open.Load()
}

func (g *Gate) Watch(interval time.Duration) {
	for !g.Poll() {
		time.Sleep(interval)
	}
}

func (g *Gate) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	if g.open.Load() || r.URL.Path == "/health" {
		g.proxy.ServeHTTP(w, r)
		return
	}
	if r.URL.Path == SetupPath {
		g.submit(w, r)
		return
	}
	if cookie, err := r.Cookie(CookieName); err == nil &&
		subtle.ConstantTimeCompare([]byte(cookie.Value), []byte(g.session)) == 1 {
		g.proxy.ServeHTTP(w, r)
		return
	}
	g.page(w, http.StatusForbidden, "")
}

func (g *Gate) submit(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		http.Redirect(w, r, "/", http.StatusSeeOther)
		return
	}
	g.mu.Lock()
	now := g.now()
	recent := g.failures[:0]
	for _, t := range g.failures {
		if now.Sub(t) < failureWindow {
			recent = append(recent, t)
		}
	}
	g.failures = recent
	if len(g.failures) >= maxFailures {
		g.mu.Unlock()
		g.page(w, http.StatusTooManyRequests, "Too many wrong codes. Wait a few minutes, then try again.")
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, 4<<10)
	given := normalize(r.PostFormValue("code"))
	if subtle.ConstantTimeCompare([]byte(given), []byte(g.code)) != 1 {
		g.failures = append(g.failures, now)
		g.mu.Unlock()
		g.logf("A wrong setup code was entered.")
		g.page(w, http.StatusForbidden, "That is not the setup code. Copy it from the app's Log tab.")
		return
	}
	g.mu.Unlock()
	http.SetCookie(w, &http.Cookie{
		Name:     CookieName,
		Value:    g.session,
		Path:     "/",
		MaxAge:   int((12 * time.Hour).Seconds()),
		HttpOnly: true,
		Secure:   strings.HasPrefix(g.origin, "https://"),
		SameSite: http.SameSiteLaxMode,
	})
	g.logf("The setup code was entered. Create the administrator account at %s to finish setup.", g.origin)
	http.Redirect(w, r, "/", http.StatusSeeOther)
}

var pageTemplate = template.Must(template.New("page").Parse(`<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Set up Executor</title>
<style>
  :root { color-scheme: light dark; font-family: system-ui, sans-serif; }
  body { margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 1rem; box-sizing: border-box; }
  main { max-width: 26rem; }
  h1 { font-size: 1.4rem; margin: 0 0 .75rem; }
  p { line-height: 1.5; }
  form { display: flex; gap: .5rem; flex-wrap: wrap; margin-top: 1rem; }
  input { flex: 1 1 12rem; font: inherit; font-family: ui-monospace, monospace; letter-spacing: .08em; padding: .55rem .7rem; text-transform: uppercase; }
  button { font: inherit; padding: .55rem 1rem; cursor: pointer; }
  .error { color: #dc2626; }
</style>
</head>
<body>
<main>
  <h1>Set up Executor</h1>
  <p>This Executor has no owner yet. To make sure the owner is you, enter the
  setup code from the <strong>Log</strong> tab of the Executor app in Home
  Assistant.</p>
  {{if .Message}}<p class="error" role="alert">{{.Message}}</p>{{end}}
  <form method="post" action="{{.Action}}">
    <input name="code" placeholder="ABCD-EFGH-JKLM" autocomplete="off" autocapitalize="characters" spellcheck="false" required autofocus aria-label="Setup code">
    <button type="submit">Continue</button>
  </form>
  <p><small>A new code is made each time the app starts.</small></p>
</main>
</body>
</html>
`))

func (g *Gate) page(w http.ResponseWriter, status int, message string) {
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("X-Frame-Options", "DENY")
	w.Header().Set("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'")
	w.WriteHeader(status)
	_ = pageTemplate.Execute(w, struct{ Action, Message string }{SetupPath, message})
}

func main() {
	logger := log.New(os.Stdout, "[setup-gate] ", 0)
	if len(os.Args) != 4 {
		logger.Fatal("usage: setup-gate LISTEN UPSTREAM ORIGIN")
	}
	upstream, err := url.Parse(os.Args[2])
	if err != nil || upstream.Host == "" {
		logger.Fatalf("invalid upstream %q", os.Args[2])
	}
	gate, err := NewGate(upstream, os.Args[3], logger.Printf)
	if err != nil {
		logger.Fatal(err)
	}
	go gate.Watch(time.Second)
	server := &http.Server{
		Addr:              os.Args[1],
		Handler:           gate,
		ReadHeaderTimeout: 10 * time.Second,
		// Proxy errors from clients that went away are not worth a log line.
		ErrorLog: log.New(io.Discard, "", 0),
	}
	logger.Fatal(server.ListenAndServe())
}
