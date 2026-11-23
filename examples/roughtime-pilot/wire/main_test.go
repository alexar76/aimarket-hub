package main

import (
	"bytes"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"io"
	"strings"
	"testing"
	"time"
)

func TestFixtureVerification(t *testing.T) {
	nonce := bytes.Repeat([]byte{1}, nonceSize)
	nonceHex := hex.EncodeToString(nonce)
	var output bytes.Buffer
	if err := run([]string{"fixture", nonceHex}, strings.NewReader(""), &output); err != nil {
		t.Fatal(err)
	}
	var original sample
	if err := json.Unmarshal(output.Bytes(), &original); err != nil {
		t.Fatal(err)
	}
	if !bytes.HasPrefix(original.Proof, []byte("ROUGHTIM")) {
		t.Fatal("proof is not a framed RFC response")
	}
	key := base64.StdEncoding.EncodeToString(original.PublicKey)
	proof := base64.StdEncoding.EncodeToString(original.Proof) + "\n"
	output.Reset()
	if err := run([]string{"verify", nonceHex, key}, strings.NewReader(proof), &output); err != nil {
		t.Fatal(err)
	}
	var got timing
	if err := json.Unmarshal(output.Bytes(), &got); err != nil {
		t.Fatal(err)
	}
	want := timing{MidpointUS: time.Date(2026, time.November, 23, 12, 0, 0, 0, time.UTC).UnixMicro(), RadiusUS: 3_000_000}
	if got != want || original.timing != want {
		t.Fatalf("verified %+v and reported %+v, want %+v", got, original.timing, want)
	}
	wrongNonce := hex.EncodeToString(bytes.Repeat([]byte{2}, nonceSize))
	if err := run([]string{"verify", wrongNonce, key}, strings.NewReader(proof), io.Discard); err == nil {
		t.Fatal("proof replayed against a different nonce")
	}
	wrongKey := base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{3}, 32))
	if err := run([]string{"verify", nonceHex, wrongKey}, strings.NewReader(proof), io.Discard); err == nil {
		t.Fatal("proof accepted against a different root key")
	}
	tampered := bytes.Clone(original.Proof)
	tampered[len(tampered)-1] ^= 1
	if _, err := verify(nonce, original.PublicKey, tampered); err == nil {
		t.Fatal("tampered proof accepted")
	}
}
