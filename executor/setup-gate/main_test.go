package main

import (
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

// fakeExecutor answers like Executor's /api/auth/self-host/config, echoes the
// X-Forwarded-For and Host it got on every other path, and counts requests.
type fakeExecutor struct {
	setupNeeded atomic.Bool
	starting    atomic.Bool
	requests    atomic.Int32
}

func (f *fakeExecutor) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	f.requests.Add(1)
	switch {
	case f.starting.Load():
		http.Error(w, "Executor is starting", http.StatusServiceUnavailable)
	case r.URL.Path == "/api/auth/self-host/config":
		fmt.Fprintf(w, `{"setup":%t,"sso":false}`, f.setupNeeded.Load())
	default:
		fmt.Fprintf(w, "upstream %s xff=%s host=%s", r.URL.Path, r.Header.Get("X-Forwarded-For"), r.Host)
	}
}

func newTestGate(t *testing.T) (*Gate, *fakeExecutor, *[]string) {
	t.Helper()
	fake := &fakeExecutor{}
	fake.setupNeeded.Store(true)
	upstream := httptest.NewServer(fake)
	t.Cleanup(upstream.Close)
	target, _ := url.Parse(upstream.URL)
	var logs []string
	gate, err := NewGate(target, "https://executor.example.test", func(format string, args ...any) {
		logs = append(logs, fmt.Sprintf(format, args...))
	})
	if err != nil {
		t.Fatal(err)
	}
	return gate, fake, &logs
}

func do(gate *Gate, r *http.Request) (*http.Response, string) {
	w := httptest.NewRecorder()
	gate.ServeHTTP(w, r)
	response := w.Result()
	body, _ := io.ReadAll(response.Body)
	return response, string(body)
}

func get(path string, cookies ...*http.Cookie) *http.Request {
	r := httptest.NewRequest(http.MethodGet, "http://executor.example.test"+path, nil)
	for _, c := range cookies {
		r.AddCookie(c)
	}
	return r
}

func submit(code string) *http.Request {
	r := httptest.NewRequest(http.MethodPost, "http://executor.example.test"+SetupPath, strings.NewReader(url.Values{"code": {code}}.Encode()))
	r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	return r
}

func TestCode(t *testing.T) {
	gate, _, _ := newTestGate(t)
	if len(gate.code) != codeLength || strings.Trim(gate.code, codeAlphabet) != "" {
		t.Fatalf("code %q is not %d characters from the alphabet", gate.code, codeLength)
	}
	shown := gate.DisplayCode()
	if len(shown) != codeLength+2 || strings.Count(shown, "-") != 2 {
		t.Fatalf("display code %q", shown)
	}
	if normalize(" "+strings.ToLower(shown)+" ") != gate.code {
		t.Fatalf("normalize(%q) != %q", shown, gate.code)
	}
	other, _, _ := newTestGate(t)
	if other.code == gate.code || other.session == gate.session {
		t.Fatal("two gates made the same code or session")
	}
}

func TestClosedGate(t *testing.T) {
	gate, fake, logs := newTestGate(t)
	if gate.Poll() {
		t.Fatal("gate opened while setup is needed")
	}
	if len(*logs) == 0 || !strings.Contains(strings.Join(*logs, "\n"), "setup code: "+gate.DisplayCode()) {
		t.Fatalf("log does not show the code: %q", *logs)
	}
	gate.Poll()
	if n := strings.Count(strings.Join(*logs, "\n"), "  setup code: "); n != 1 {
		t.Fatalf("code logged %d times, want once", n)
	}

	before := fake.requests.Load()
	for _, path := range []string{"/", "/api/auth/self-host/setup", "/mcp", "/health/../api", SetupPath + "x"} {
		response, body := do(gate, get(path))
		if response.StatusCode != http.StatusForbidden || !strings.Contains(body, "setup code") {
			t.Errorf("GET %s: %d %q, want 403 with the setup page", path, response.StatusCode, body)
		}
	}
	if fake.requests.Load() != before {
		t.Error("a gated request reached Executor")
	}

	response, body := do(gate, get("/health"))
	if response.StatusCode != http.StatusOK || !strings.HasPrefix(body, "upstream /health") {
		t.Errorf("/health: %d %q, want it forwarded", response.StatusCode, body)
	}

	forged := &http.Cookie{Name: CookieName, Value: strings.Repeat("0", len(gate.session))}
	if response, _ := do(gate, get("/", forged)); response.StatusCode != http.StatusForbidden {
		t.Errorf("a made-up cookie got %d, want 403", response.StatusCode)
	}

	if response, _ := do(gate, get(SetupPath)); response.StatusCode != http.StatusSeeOther {
		t.Errorf("GET %s: %d, want a redirect to the form", SetupPath, response.StatusCode)
	}
}

func TestSetupCode(t *testing.T) {
	gate, _, _ := newTestGate(t)
	gate.Poll()

	response, body := do(gate, submit("WRONG-CODE-0000"))
	if response.StatusCode != http.StatusForbidden || !strings.Contains(body, "not the setup code") || len(response.Cookies()) != 0 {
		t.Fatalf("wrong code: %d %q %v", response.StatusCode, body, response.Cookies())
	}

	response, _ = do(gate, submit(strings.ToLower(gate.DisplayCode())))
	if response.StatusCode != http.StatusSeeOther || response.Header.Get("Location") != "/" {
		t.Fatalf("right code: %d, location %q", response.StatusCode, response.Header.Get("Location"))
	}
	cookies := response.Cookies()
	if len(cookies) != 1 || cookies[0].Name != CookieName || !cookies[0].HttpOnly || !cookies[0].Secure || cookies[0].Value != gate.session {
		t.Fatalf("cookie %+v", cookies)
	}

	response, body = do(gate, get("/api/auth/self-host/setup", cookies[0]))
	if response.StatusCode != http.StatusOK || !strings.HasPrefix(body, "upstream /api/auth/self-host/setup") {
		t.Fatalf("with the cookie: %d %q, want it forwarded", response.StatusCode, body)
	}
}

func TestTooManyWrongCodes(t *testing.T) {
	gate, _, _ := newTestGate(t)
	now := time.Unix(1_000_000, 0)
	gate.now = func() time.Time { return now }
	for i := 0; i < maxFailures; i++ {
		do(gate, submit("WRONG"))
	}
	if response, _ := do(gate, submit(gate.code)); response.StatusCode != http.StatusTooManyRequests || len(response.Cookies()) != 0 {
		t.Fatalf("after %d wrong codes the right one got %d, want 429", maxFailures, response.StatusCode)
	}
	now = now.Add(failureWindow)
	if response, _ := do(gate, submit(gate.code)); response.StatusCode != http.StatusSeeOther {
		t.Fatalf("after the window the right code got %d, want 303", response.StatusCode)
	}
}

func TestOpensWhenSetupIsDone(t *testing.T) {
	gate, fake, logs := newTestGate(t)
	fake.starting.Store(true)
	if gate.Poll() {
		t.Fatal("gate opened while Executor was starting")
	}
	if len(*logs) != 0 {
		t.Fatalf("logged while Executor was starting: %q", *logs)
	}
	fake.starting.Store(false)
	gate.Poll()
	fake.setupNeeded.Store(false)
	if !gate.Poll() {
		t.Fatal("gate stayed closed after setup")
	}
	if !strings.Contains((*logs)[len(*logs)-1], "Setup is done") {
		t.Fatalf("last log line %q", (*logs)[len(*logs)-1])
	}

	response, body := do(gate, get("/mcp"))
	if response.StatusCode != http.StatusOK || !strings.HasPrefix(body, "upstream /mcp") {
		t.Fatalf("open gate: %d %q", response.StatusCode, body)
	}
	// Even an Executor path that happens to be the gate's form path.
	if response, body := do(gate, get(SetupPath)); !strings.HasPrefix(body, "upstream "+SetupPath) {
		t.Fatalf("open gate, %s: %d %q", SetupPath, response.StatusCode, body)
	}

	// Open for good: Executor going back to "setup needed" changes nothing.
	fake.setupNeeded.Store(true)
	if !gate.Poll() {
		t.Fatal("gate closed again")
	}
}

func TestAlreadySetUp(t *testing.T) {
	gate, fake, logs := newTestGate(t)
	fake.setupNeeded.Store(false)
	if !gate.Poll() {
		t.Fatal("gate closed for an Executor that is set up")
	}
	all := strings.Join(*logs, "\n")
	if strings.Contains(all, "setup code") || !strings.Contains(all, "already set up") {
		t.Fatalf("log %q", all)
	}
}

func TestForwarding(t *testing.T) {
	gate, fake, _ := newTestGate(t)
	fake.setupNeeded.Store(false)
	gate.Poll()

	r := get("/mcp")
	r.RemoteAddr = "127.0.0.1:50000"
	r.Header.Set("X-Forwarded-For", "203.0.113.9")
	_, body := do(gate, r)
	if !strings.Contains(body, "xff=203.0.113.9, 127.0.0.1 ") {
		t.Errorf("behind a local proxy: %q, want the proxy's header with 127.0.0.1 appended", body)
	}
	if !strings.Contains(body, "host=executor.example.test") {
		t.Errorf("Host not kept: %q", body)
	}

	r = get("/mcp")
	r.RemoteAddr = "192.168.1.50:50000"
	r.Header.Set("X-Forwarded-For", "127.0.0.1")
	_, body = do(gate, r)
	if !strings.Contains(body, "xff=127.0.0.1, 192.168.1.50 ") {
		t.Errorf("LAN client: %q, want its own address last", body)
	}
}

func TestUpstreamDown(t *testing.T) {
	target, _ := url.Parse("http://127.0.0.1:1")
	gate, err := NewGate(target, "http://executor.local:4400", func(string, ...any) {})
	if err != nil {
		t.Fatal(err)
	}
	if gate.Poll() {
		t.Fatal("gate opened without an Executor")
	}
	if response, _ := do(gate, get("/health")); response.StatusCode != http.StatusBadGateway {
		t.Fatalf("/health with no Executor: %d, want 502", response.StatusCode)
	}
	response, _ := do(gate, submit(gate.code))
	if cookies := response.Cookies(); len(cookies) != 1 || cookies[0].Secure {
		t.Fatalf("plain-HTTP origin: cookie %+v, want one without Secure", cookies)
	}
}
