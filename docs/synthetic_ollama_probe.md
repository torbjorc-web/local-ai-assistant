# Synthetic Ollama probe

This opt-in probe sends one fixed synthetic message through the shared model
call. It does not exercise the `/chat` route, RAG, SQLite, conversation history,
JobAgent, or Oda. It is not production-ready and must not be used without
separate runtime approval.

The probe is disabled unless `--confirm-synthetic` is supplied together with
an explicit model, numeric IPv4 target, and matching `--allowed-ip`. It accepts
no user prompt. The model must already be present; the probe never downloads it.
Its HTTPX client does not use Ollama SDK credentials, proxies, redirects, or
transport retries. Output contains status codes only.

After separate runtime approval, the explicit interface is
`python -B -m src.synthetic_ollama_probe --confirm-synthetic --model MODEL
--target-ip VERIFIED_IP --allowed-ip VERIFIED_IP`. The two IP arguments must
match; no hostname, URL, user prompt, or environment fallback is accepted.

Matching addresses are an operator confirmation, not an independent security
boundary. Before runtime, independently verify the Ollama container identity
and apply OS-level egress rules permitting only its approved IP and port 11434.
Block other traffic, including DNS and IPv6, and use no production data.
The existing Docker bridge alone does not provide this isolation. HTTP between
the probe and Ollama is unencrypted and unauthenticated.

The async client has a 20-second overall deadline and closes its connection on
timeout. A non-cooperative dependency can prevent timely cancellation, and
disconnecting does not prove Ollama stopped inference. A separately approved
process-level timeout and runtime isolation are required. No runtime mechanism
is started or configured by this change.

The probe itself does not persist data, but host/container logging and the
Ollama server are outside its control. Verify their storage, logging, scheduler,
and network behavior separately. The existing container image must be updated
under separate approval before it can contain this code.
