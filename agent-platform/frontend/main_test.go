package main

import (
	"bufio"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
	"time"
)

func TestProxyPreservesStatusAndUsesBackendToken(t *testing.T) {
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer backend-secret" {
			t.Error("backend token missing")
		}
		if r.URL.Path != "/chat" {
			t.Errorf("unexpected path: %s", r.URL.Path)
		}
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(422)
		io.WriteString(w, `{"detail":"invalid request"}`)
	}))
	defer backend.Close()
	target, _ := url.Parse(backend.URL)
	handler := newHandler(target, "backend-secret", "admin", "password")
	request := httptest.NewRequest("POST", "/api/chat", strings.NewReader(`{}`))
	request.SetBasicAuth("admin", "password")
	recorder := httptest.NewRecorder()
	handler.ServeHTTP(recorder, request)
	if recorder.Code != 422 || !strings.Contains(recorder.Body.String(), "invalid request") {
		t.Fatalf("status/body changed: %d %s", recorder.Code, recorder.Body)
	}
}

func TestAuthenticationOriginAndEmbeddedAssets(t *testing.T) {
	target, _ := url.Parse("http://127.0.0.1:1")
	handler := newHandler(target, "", "admin", "password")
	unauthorized := httptest.NewRecorder()
	handler.ServeHTTP(unauthorized, httptest.NewRequest("GET", "/", nil))
	if unauthorized.Code != 401 {
		t.Fatal("page is not protected")
	}
	for _, item := range []struct{ path, contentType string }{
		{"/", "text/html"}, {"/static/app.js", "javascript"}, {"/static/style.css", "text/css"},
	} {
		r := httptest.NewRequest("GET", item.path, nil)
		r.SetBasicAuth("admin", "password")
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, r)
		if w.Code != 200 || !strings.Contains(w.Header().Get("Content-Type"), item.contentType) {
			t.Errorf("asset %s failed: %d %s", item.path, w.Code, w.Header())
		}
	}
	r := httptest.NewRequest("POST", "/api/chat", strings.NewReader(`{}`))
	r.SetBasicAuth("admin", "password")
	r.Header.Set("Origin", "https://other.example")
	w := httptest.NewRecorder()
	handler.ServeHTTP(w, r)
	if w.Code != 403 {
		t.Fatal("cross-origin write accepted")
	}
	removed := httptest.NewRecorder()
	r = httptest.NewRequest("GET", "/uploads/private.pdf", nil)
	r.SetBasicAuth("admin", "password")
	handler.ServeHTTP(removed, r)
	if removed.Code != 404 {
		t.Fatal("uploads still publicly served")
	}
}

func TestProxyFlushesBeforeBackendFinishes(t *testing.T) {
	release := make(chan struct{})
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/event-stream")
		io.WriteString(w, "data: {\"type\":\"thinking\"}\n\n")
		w.(http.Flusher).Flush()
		select {
		case <-release:
		case <-r.Context().Done():
		}
	}))
	defer backend.Close()
	defer close(release)
	target, _ := url.Parse(backend.URL)
	frontend := httptest.NewServer(newHandler(target, "", "", ""))
	defer frontend.Close()
	client := &http.Client{Timeout: 2 * time.Second}
	response, err := client.Post(frontend.URL+"/api/chat/stream", "application/json", strings.NewReader(`{}`))
	if err != nil {
		t.Fatal(err)
	}
	defer response.Body.Close()
	line, err := bufio.NewReader(response.Body).ReadString('\n')
	if err != nil || !strings.Contains(line, "thinking") {
		t.Fatalf("stream was buffered: %q %v", line, err)
	}
}

func TestUploadProxyAndBodyLimit(t *testing.T) {
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/files/upload" || !strings.HasPrefix(r.Header.Get("Content-Type"), "multipart/form-data") {
			t.Error("upload was not forwarded intact")
		}
		io.WriteString(w, `{"success":true}`)
	}))
	defer backend.Close()
	target, _ := url.Parse(backend.URL)
	handler := newHandler(target, "", "", "")
	r := httptest.NewRequest("POST", "/api/chat/upload", strings.NewReader("test"))
	r.Header.Set("Content-Type", "multipart/form-data; boundary=test")
	w := httptest.NewRecorder()
	handler.ServeHTTP(w, r)
	if w.Code != 200 {
		t.Fatal(w.Code)
	}
	r = httptest.NewRequest("POST", "/api/chat/upload", nil)
	r.ContentLength = 52 << 20
	w = httptest.NewRecorder()
	handler.ServeHTTP(w, r)
	if w.Code != 413 {
		t.Fatal("large upload accepted")
	}
}

func TestProxyPropagatesClientCancellation(t *testing.T) {
	canceled := make(chan struct{})
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/event-stream")
		io.WriteString(w, "data: thinking\n\n")
		w.(http.Flusher).Flush()
		<-r.Context().Done()
		close(canceled)
	}))
	defer backend.Close()
	target, _ := url.Parse(backend.URL)
	frontend := httptest.NewServer(newHandler(target, "", "", ""))
	defer frontend.Close()
	response, err := http.Post(frontend.URL+"/api/chat/stream", "application/json", strings.NewReader(`{}`))
	if err != nil {
		t.Fatal(err)
	}
	bufio.NewReader(response.Body).ReadString('\n')
	response.Body.Close()
	select {
	case <-canceled:
	case <-time.After(2 * time.Second):
		t.Fatal("client cancellation did not reach backend")
	}
}

func TestKnowledgeImportAndSourceRoutes(t *testing.T) {
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		io.Copy(io.Discard, r.Body)
		w.Header().Set("Content-Type", "application/json")
		fmt.Fprintf(w, `{"path":%q}`, r.URL.Path)
	}))
	defer backend.Close()
	target, _ := url.Parse(backend.URL)
	handler := newHandler(target, "", "", "")
	for _, route := range []struct{ method, path string }{
		{"POST", "/knowledge/preview"},
		{"POST", "/knowledge/import"},
		{"GET", "/knowledge/sources"},
		{"GET", "/knowledge/sources/KB-1234567890abcdef"},
		{"DELETE", "/knowledge/sources/KB-1234567890abcdef"},
		{"DELETE", "/knowledge/files"},
		{"GET", "/modes"},
		{"PATCH", "/conversations/11111111-1111-1111-1111-111111111111"},
		{"DELETE", "/conversations/11111111-1111-1111-1111-111111111111"},
		{"GET", "/conversations/11111111-1111-1111-1111-111111111111/messages"},
	} {
		r := httptest.NewRequest(route.method, "/api"+route.path, strings.NewReader("{}"))
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, r)
		if w.Code != 200 || !strings.Contains(w.Body.String(), route.path) {
			t.Fatalf("route failed: %s %s %d", route.method, route.path, w.Code)
		}
	}
	convDisallowed := httptest.NewRecorder()
	handler.ServeHTTP(convDisallowed, httptest.NewRequest("POST", "/api/conversations/11111111-1111-1111-1111-111111111111", nil))
	if convDisallowed.Code != 405 || convDisallowed.Header().Get("Allow") != "PATCH, DELETE" {
		t.Fatalf("unexpected conversation method handling: %d %q", convDisallowed.Code, convDisallowed.Header().Get("Allow"))
	}
	convCrossOrigin := httptest.NewRequest("DELETE", "/api/conversations/11111111-1111-1111-1111-111111111111", nil)
	convCrossOrigin.Header.Set("Origin", "https://other.example")
	convCrossRec := httptest.NewRecorder()
	handler.ServeHTTP(convCrossRec, convCrossOrigin)
	if convCrossRec.Code != 403 {
		t.Fatalf("cross-origin conversation delete accepted: %d", convCrossRec.Code)
	}
	disallowed := httptest.NewRecorder()
	handler.ServeHTTP(disallowed, httptest.NewRequest("POST", "/api/knowledge/sources/KB-1234567890abcdef", nil))
	if disallowed.Code != 405 || disallowed.Header().Get("Allow") != "GET, DELETE" {
		t.Fatalf("unexpected method handling: %d %q", disallowed.Code, disallowed.Header().Get("Allow"))
	}
	nested := httptest.NewRecorder()
	handler.ServeHTTP(nested, httptest.NewRequest("DELETE", "/api/knowledge/sources/KB-1234567890abcdef/extra", nil))
	if nested.Code != 404 {
		t.Fatalf("nested source path should be 404, got %d", nested.Code)
	}
	crossOriginDelete := httptest.NewRequest("DELETE", "/api/knowledge/sources/KB-1234567890abcdef", nil)
	crossOriginDelete.Header.Set("Origin", "https://other.example")
	crossRecorder := httptest.NewRecorder()
	handler.ServeHTTP(crossRecorder, crossOriginDelete)
	if crossRecorder.Code != 403 {
		t.Fatalf("cross-origin delete accepted: %d", crossRecorder.Code)
	}
	for _, route := range []struct {
		path     string
		expected int
	}{
		{"/api/knowledge/preview", 200}, {"/api/knowledge/import", 413},
	} {
		r := httptest.NewRequest("POST", route.path, strings.NewReader(strings.Repeat("x", 3<<20)))
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, r)
		if w.Code != route.expected {
			t.Fatalf("body limit: %s %d", route.path, w.Code)
		}
	}
	for _, approvePath := range []string{"/api/chat/approve", "/api/chat/approve/stream", "/api/modes/reload"} {
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, httptest.NewRequest("POST", approvePath, strings.NewReader(`{"approval_id":"1","decision":"approved"}`)))
		if w.Code != 200 {
			t.Fatalf("post route failed: %s %d", approvePath, w.Code)
		}
		badMethod := httptest.NewRecorder()
		handler.ServeHTTP(badMethod, httptest.NewRequest("GET", approvePath, nil))
		if badMethod.Code != 405 {
			t.Fatalf("post route GET should be 405: %s %d", approvePath, badMethod.Code)
		}
	}
	for _, tc := range []struct {
		method string
		path   string
		want   int
	}{
		{"GET", "/api/models/presets", 200},
		{"POST", "/api/models/presets", 200},
		{"DELETE", "/api/models/presets/deepseek-v3", 200},
		{"POST", "/api/models/presets/deepseek-v3/test", 200},
		{"GET", "/api/models/presets/deepseek-v3/test", 405},
		{"GET", "/api/memories", 200},
		{"POST", "/api/memories", 200},
		{"PATCH", "/api/memories/mem-1", 200},
		{"DELETE", "/api/memories/mem-1", 200},
		{"PUT", "/api/memories/mem-1", 405},
		{"POST", "/api/skills/custom", 200},
		{"GET", "/api/skills/custom", 405},
		{"DELETE", "/api/skills/custom/weekly-report", 200},
		{"POST", "/api/skills/custom/weekly-report", 405},
		{"GET", "/api/skills/weekly-report", 200},
		{"DELETE", "/api/skills/weekly-report", 405},
	} {
		w := httptest.NewRecorder()
		handler.ServeHTTP(w, httptest.NewRequest(tc.method, tc.path, strings.NewReader(`{}`)))
		if w.Code != tc.want {
			t.Fatalf("model preset route %s %s: got %d want %d", tc.method, tc.path, w.Code, tc.want)
		}
	}
}
