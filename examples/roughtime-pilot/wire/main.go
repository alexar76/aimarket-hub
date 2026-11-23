package main

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"os"
	"strconv"
	"time"

	"github.com/tannerryan/roughtime"
	"github.com/tannerryan/roughtime/protocol"
)

const (
	nonceSize    = 32
	maxPacket    = 1024 + 12 // Strict request length, including the RFC frame.
	queryTimeout = 4 * time.Second
)

var versions = []protocol.Version{protocol.Version1}

type timing struct {
	MidpointUS int64 `json:"midpoint_us"`
	RadiusUS   int64 `json:"radius_us"`
}

type sample struct {
	PublicKey []byte `json:"public_key"`
	Proof     []byte `json:"proof"`
	timing
}

func buildRequest(nonce, publicKey []byte) ([]byte, error) {
	return protocol.CreateRequestWithNonce(versions, nonce, protocol.ComputeSRV(publicKey))
}

func verify(nonce, publicKey, proof []byte) (timing, error) {
	if len(proof) == 0 || len(proof) > maxPacket {
		return timing{}, errors.New("invalid Roughtime proof length")
	}
	request, err := buildRequest(nonce, publicKey)
	if err != nil {
		return timing{}, err
	}
	// RFC v1 authenticates the nonce and a Merkle leaf derived from the full request packet.
	midpoint, radius, err := protocol.VerifyReply(versions, proof, publicKey, nonce, request)
	if err != nil {
		return timing{}, fmt.Errorf("Roughtime proof verification failed: %w", err)
	}
	return timing{MidpointUS: midpoint.UnixMicro(), RadiusUS: radius.Microseconds()}, nil
}

func fixture(nonce []byte) (sample, error) {
	// These public seeds are for an offline test fixture only.
	rootSeed := sha256.Sum256([]byte("AIMarket Roughtime pilot fixture root"))
	onlineSeed := sha256.Sum256([]byte("AIMarket Roughtime pilot fixture online"))
	root := ed25519.NewKeyFromSeed(rootSeed[:])
	online := ed25519.NewKeyFromSeed(onlineSeed[:])
	publicKey := root.Public().(ed25519.PublicKey)
	midpoint := time.Date(2026, time.November, 23, 12, 0, 0, 0, time.UTC)
	cert, err := protocol.NewCertificate(midpoint.Add(-time.Hour), midpoint.Add(time.Hour), online, root)
	if err != nil {
		return sample{}, err
	}
	defer cert.Wipe()
	request, err := buildRequest(nonce, publicKey)
	if err != nil {
		return sample{}, err
	}
	parsed, err := protocol.ParseRequest(request)
	if err != nil {
		return sample{}, err
	}
	replies, err := protocol.CreateReplies(protocol.Version1, []protocol.Request{*parsed}, midpoint, 3*time.Second, cert)
	if err != nil {
		return sample{}, err
	}
	values, err := verify(nonce, publicKey, replies[0])
	return sample{PublicKey: publicKey, Proof: replies[0], timing: values}, err
}

func query(nonce []byte, address string, publicKey []byte) (sample, error) {
	host, portText, err := net.SplitHostPort(address)
	port, portErr := strconv.Atoi(portText)
	if err != nil || host == "" || portErr != nil || port < 1 || port > 65535 {
		return sample{}, errors.New("expected a host and numeric port")
	}
	ctx, cancel := context.WithTimeout(context.Background(), queryTimeout)
	defer cancel()
	client := &roughtime.Client{Mode: protocol.Strict, Timeout: queryTimeout, MaxAttempts: 1}
	reply, err := client.QueryWithNonce(ctx, roughtime.Server{
		PublicKey: publicKey,
		Addresses: []roughtime.Address{{Transport: "udp", Address: address}},
	}, nonce)
	if err != nil {
		return sample{}, fmt.Errorf("Roughtime query failed: %w", err)
	}
	values, err := verify(nonce, publicKey, reply.Reply)
	return sample{PublicKey: publicKey, Proof: reply.Reply, timing: values}, err
}

func decodeKey(text string) ([]byte, error) {
	key, err := base64.StdEncoding.Strict().DecodeString(text)
	if err != nil || len(key) != ed25519.PublicKeySize {
		return nil, errors.New("expected a base64 32-byte Ed25519 public key")
	}
	return key, nil
}

func readProof(input io.Reader) ([]byte, error) {
	maxEncoded := base64.StdEncoding.EncodedLen(maxPacket)
	encoded, err := io.ReadAll(io.LimitReader(input, int64(maxEncoded+3)))
	if err != nil {
		return nil, err
	}
	if len(encoded) > maxEncoded+2 {
		return nil, errors.New("Roughtime proof is too large")
	}
	proof, err := base64.StdEncoding.Strict().DecodeString(string(bytes.TrimSpace(encoded)))
	if err != nil {
		return nil, errors.New("expected a base64 Roughtime proof on stdin")
	}
	return proof, nil
}

func run(args []string, input io.Reader, output io.Writer) error {
	if len(args) < 2 {
		return errors.New("usage: roughtime-wire fixture NONCE_HEX | query NONCE_HEX HOST:PORT KEY_B64 | verify NONCE_HEX KEY_B64")
	}
	nonce, err := hex.DecodeString(args[1])
	if err != nil || len(nonce) != nonceSize {
		return errors.New("expected a 32-byte nonce encoded as hex")
	}
	var result any
	switch args[0] {
	case "fixture":
		if len(args) != 2 {
			return errors.New("usage: roughtime-wire fixture NONCE_HEX")
		}
		result, err = fixture(nonce)
	case "query":
		if len(args) != 4 {
			return errors.New("usage: roughtime-wire query NONCE_HEX HOST:PORT KEY_B64")
		}
		key, keyErr := decodeKey(args[3])
		if keyErr != nil {
			return keyErr
		}
		result, err = query(nonce, args[2], key)
	case "verify":
		if len(args) != 3 {
			return errors.New("usage: roughtime-wire verify NONCE_HEX KEY_B64")
		}
		key, keyErr := decodeKey(args[2])
		if keyErr != nil {
			return keyErr
		}
		proof, proofErr := readProof(input)
		if proofErr != nil {
			return proofErr
		}
		result, err = verify(nonce, key, proof)
	default:
		return fmt.Errorf("unknown roughtime-wire command %q", args[0])
	}
	if err != nil {
		return err
	}
	return json.NewEncoder(output).Encode(result)
}

func main() {
	if err := run(os.Args[1:], os.Stdin, os.Stdout); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
