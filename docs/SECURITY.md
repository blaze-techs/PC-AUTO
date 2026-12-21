# Security

PC Auto gives software control of your mouse and keyboard. Treat it like a
remote-access tool: assume the network is hostile until proven otherwise.

## Threat model

| Threat | Mitigation |
|---|---|
| Someone on the LAN drives your PC | 6-digit pairing code, per-device bearer tokens, 12 attempts/minute rate limit |
| Token theft | tokens are 32-byte `secrets.token_urlsafe`, stored `0600` in `~/.pcauto/tokens.json`, revocable individually |
| Malicious command from the model | risk classifier: destructive actions are blocked, consequential ones need human approval |
| Prompt injection inside a web page or document the agent reads | approvals still gate shell/file/installer actions; use `--guard strict` when browsing untrusted content |
| Packet capture on the LAN | optional TLS (`--tls-cert` / `--tls-key`); recommend Tailscale/WireGuard instead of exposing the port |
| Another local process injecting input | `VirtualController.exe` binds `127.0.0.1` only and requires its own token file |
| Credential leakage into logs | typed text is truncated in logs; credential-shaped typing requires approval |

## What is never done

* No telemetry, no analytics, no cloud storage of frames or audio.
* Frames and audio live only in memory; uploads and screenshots stay under
  `~/.pcauto/` on your machine.
* No `curl | bash`, no `format`, no `rm -rf /`, no registry wipes — these are
  refused even in `auto` mode.

## Pairing

```
PC:   Pairing code : 481920
Phone: 192.168.1.20:8765  +  481920   →  token
```

* The code is regenerated every start unless `PCAUTO_PAIRING_CODE` or `--code`
  pins it (useful for kiosk setups, risky otherwise).
* Tokens survive restarts; list and revoke them with
  `python -m pcauto.cli devices` / `--revoke <token>`.
* `POST /api/pair` is the only unauthenticated write endpoint and is rate
  limited; `/api/info` exposes the code, so **do not publish the port to the
  internet**.

## Hardening checklist

1. Run `PCAuto.exe` as a **standard user**, not administrator. The agent then
   cannot touch system settings even if it tries.
2. Use `--guard confirm` (default) or `--guard strict`.
3. Prefer WireGuard/Tailscale over port forwarding. If you must expose it, set
   `PCAUTO_TLS_CERT`/`PCAUTO_TLS_KEY` and front it with a reverse proxy that
   requires its own auth.
4. Keep the model key in the environment, not in `config.json`.
5. Review `~/.pcauto/logs/pcauto.log` after unattended runs.
6. Revoke tokens for devices you no longer use.

## Reporting

This is a personal-automation prototype, not a hardened product. If you deploy it
for others, add: per-user accounts, audit export, screen-region redaction, and a
kill switch that is independent of the agent process.
