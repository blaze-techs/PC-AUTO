# Wire protocol (v1)

Everything is JSON over WebSocket text frames, plus two binary frame types.
`pcauto/protocol.py` is the reference implementation; the Android client and the
browser console implement the same contract.

## HTTP

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/` | no | browser console |
| GET | `/api/health` | no | liveness probe |
| GET | `/api/info` | no | pairing code, LAN addresses, stats |
| POST | `/api/pair` | code | `{code, client}` → `{token}` |
| POST | `/api/upload` | token | multipart file → `{upload_id, kind, name, size}` |
| POST | `/api/command` | token | `{text, mode}` or `{upload_id, kind, text}` |
| POST | `/api/control` | token | `{action: start\|pause\|stop\|takeover\|approve\|deny}` |
| GET | `/api/state` | token | agent snapshot + hub stats |
| GET | `/api/screenshot.jpg` | token | single JPEG frame |
| GET | `/api/gamepad` | token | pad backend, held buttons, sticks, triggers, active profile |
| POST | `/api/gamepad` | token | `{kind: button\|dpad\|stick\|trigger\|reset, ...}` |
| POST | `/api/gamepad/profile` | token | multipart `.vcd`/`.json` profile → activates it |
| GET | `/api/remote/anydesk` | token | `{installed, id, version, running}` |
| POST | `/api/remote/anydesk` | token | `{action: start\|status, password?}` → `{id, password, ready}` |
| GET | `/api/upload/{id}` | token | upload metadata |
| WS | `/ws/remote` | token | phone / browser |
| WS | `/ws/desktop` | token | reserved for a detached desktop agent |

Auth is `Authorization: Bearer <token>` or `?token=<token>` for WebSockets.

## WebSocket: client → PC

| `t` | Payload | Meaning |
|---|---|---|
| `prompt` | `{text, mode: "auto"\|"script"}` | queue a task |
| `upload` | `{upload_id, kind?, text?}` | run an uploaded script/video/prompt |
| `voice_text` | `{text}` | already-transcribed instruction |
| `control` | `{action}` | start / pause / stop / takeover / approve / deny |
| `tap` | `{x, y}` | click at PC coordinates (from the preview) |
| `pad` | `{kind, button?, direction?, stick?, x?, y?, trigger?, value?, pressed?}` | virtual gamepad input |
| `annotate` | `{shape}` | draw on the PC overlay |
| `ping` | `{}` | keepalive |
| *binary* | raw PCM16 16 kHz mono | microphone audio, 100 ms chunks |

## WebSocket: PC → client

| `t` | Payload |
|---|---|
| `state` | `{state: idle\|running\|paused\|waiting_approval}` |
| `task` | `{task_id, goal, source, status, summary, plan, steps}` |
| `step` | `{task_id, index, action, description, result, error}` |
| `log` | `{level, text}` (`debug`, `info`, `user`, `warn`, `error`) |
| `approval_request` | `{request_id, action, reason, description, timeout}` |
| `frame_meta` | `{w, h, quality, fps, full_w, full_h}` |
| `pong` | `{echo}` |
| `error` | `{text}` |

## Binary frames

```
FRAME <seq> <width> <height> <quality> <mode>\n<jpeg bytes>
```

`mode` is `key` for a full frame. Clients split on the first `\n`, then decode
the remainder as JPEG. `width`/`height` are the encoded size; the full desktop
size arrives in `frame_meta.full_w/full_h` and is what `tap` coordinates use.

## Example session

```
← {"t":"state","state":"idle","v":1}
← {"t":"frame_meta","w":1600,"h":900,"quality":70,"fps":12}
→ {"t":"prompt","text":"open notepad and type hello","mode":"auto"}
← {"t":"task","task_id":"ab12","goal":"open notepad and type hello","status":"pending","plan":[...]}
← {"t":"state","state":"running"}
← {"t":"step","index":0,"description":"open notepad","result":"started notepad","error":""}
← {"t":"step","index":1,"description":"type 'hello'","result":"typed 5 chars","error":""}
← {"t":"task","task_id":"ab12","status":"done","summary":""}
← {"t":"state","state":"idle"}
```

## VirtualController JSON-lines

One JSON object per line over TCP `127.0.0.1:47801`; the first line must carry
`token` (read from `~/.pcauto/vcontroller.token`).

```
{"op":"status"}
{"op":"move","x":100,"y":200,"duration":0.2}
{"op":"click","x":100,"y":200,"button":"left"}
{"op":"doubleclick","x":10,"y":20}
{"op":"type","text":"hello"}
{"op":"key","keys":"ctrl+s"}
{"op":"scroll","dy":-3}
{"op":"screenshot"}
{"op":"quit"}
```

Responses are `{"ok":true,...}` or `{"ok":false,"error":"..."}`.
