# Integrating a call

The test panel on the agent page is a client like any other. This page describes the
protocol it speaks, so you can build your own.

The shape is two steps:

1. **Your backend** mints a short-lived session token with your project API key.
2. **Your frontend** opens a WebSocket with that token and streams audio both ways.

The key never reaches the browser, and the token is useless a minute after it is issued.
A **run-only** key (the default [key type](../workflows/execute.md#key-types)) is all this
needs — don't use a project management key for it.

## 1. Mint a session token

```bash
curl -X POST https://app.assmblx.com/api/voice-agents/{voiceAgentId}/sessions \
  -H "Authorization: Bearer sk_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx" \
  -H "Content-Type: application/json" \
  -d '{"clientId": "your-end-user-id"}'
```

```json
{ "token": "eyJhbGciOi…", "expiresIn": 60 }
```

The body is optional. Its one field:

| Field | Meaning |
|---|---|
| `clientId` | Your own identifier for the end-user placing the call. Optional. |

Do this from your server, in response to a request from your own authenticated user —
the token authorizes exactly one call with one agent, and anyone holding it can place
that call. Mint it when the user presses the button, not when the page loads: it expires
in 60 seconds, and that short life is the whole security model.

The agent must be active; an inactive one returns `400`.

### Tying a call to one of your users

`clientId` is the same identifier `POST /api/executions` takes, and it means the same
thing here: everything done under it shares one **client session**, and therefore one
copy of your project state.

Pass it and it is sealed into the token, so it survives into the WebSocket — which
carries no body of its own. From there it lands on the call itself and on **every
analysis-hook workflow the call starts**, per-turn and final alike. A scoring workflow
then reads and writes the same project state your other workflows use for that user,
which is what makes cumulative scoring across calls and chats possible at all.

Omit it and the call is anonymous: the hooks still run, but with no client session, so
whatever they write to project state has nowhere to go.

## 2. Open the socket

```
wss://app.assmblx.com/api/voice-agents/sessions/{token}/stream
```

No headers, no auth — the token is in the path, which is what makes this work from a
browser (a WebSocket handshake cannot carry an `Authorization` header).

### What you send

| Frame | Meaning |
|---|---|
| **binary** | PCM16 mono, little-endian, at `inputSampleRate` |
| `{"type": "session.stop"}` | Hang up |

### What you receive

| Frame | Meaning |
|---|---|
| `{"type":"session.ready","inputSampleRate":N,"outputSampleRate":N}` | The provider is connected. **Do not send audio before this.** |
| **binary** | The agent's speech, PCM16 mono at `outputSampleRate` |
| `{"type":"transcript","role":"user"\|"assistant","text":"…","isFinal":bool}` | Live captions. Non-final frames replace the previous one; final frames are a completed line. |
| `{"type":"speech.started"}` | The caller cut in. **Drop everything you have queued for playback.** |
| `{"type":"turn.timings","firstAudioMs":N}` | Last inbound audio → first audio back, for this turn |
| `{"type":"error","code":…,"message":…,"isFatal":bool}` | A non-fatal error is worth logging and nothing more |
| `{"type":"session.closed","reason":"…"}` | Terminal. `user_hangup`, `timeout`, `error`, `completed` or `provider_closed`. |

## Sample rates are not a constant

`session.ready` tells you the rates, and they differ by provider: OpenAI Realtime is
24 kHz in both directions, Gemini Live listens at 16 kHz and answers at 24 kHz. Switching
an agent's provider changes them under you.

Do not resample. Build the capture graph at `inputSampleRate` and play back at
`outputSampleRate`, and the browser converts natively:

```js
const capture = new AudioContext({ sampleRate: inputSampleRate });
```

This is also why capture must start *after* `session.ready` rather than while the socket
is opening.

## Barge-in

An `AudioBufferSourceNode` plays to its end once started. Advancing your schedule
pointer is not enough — on `speech.started` you have to call `stop()` on every source
already queued, or the agent keeps talking over the caller for however many seconds you
had buffered. This one detail is the difference between a call that feels alive and one
that feels like a voicemail system.

## A working client

```js
async function call(voiceAgentId) {
  // 1. Your own backend, which holds the project key and mints the token.
  const { token } = await fetch(`/api/voice-token/${voiceAgentId}`).then(r => r.json());

  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true },
  });

  const socket = new WebSocket(
    `wss://app.assmblx.com/api/voice-agents/sessions/${token}/stream`
  );
  socket.binaryType = "arraybuffer";

  const playback = new AudioContext();
  let playAt = 0;
  const queued = new Set();

  const play = (pcm16, rate) => {
    const f32 = new Float32Array(pcm16.length);
    for (let i = 0; i < pcm16.length; i++) f32[i] = pcm16[i] / 32768;
    const buffer = playback.createBuffer(1, f32.length, rate);
    buffer.copyToChannel(f32, 0);

    const src = playback.createBufferSource();
    src.buffer = buffer;
    src.connect(playback.destination);
    queued.add(src);
    src.onended = () => queued.delete(src);

    const startAt = Math.max(playback.currentTime, playAt);
    src.start(startAt);
    playAt = startAt + buffer.duration;
  };

  const flush = () => {
    for (const src of queued) { try { src.stop(); } catch {} }
    queued.clear();
    playAt = 0;
  };

  let outputRate = 24000;

  socket.onmessage = async (event) => {
    if (event.data instanceof ArrayBuffer) {
      play(new Int16Array(event.data), outputRate);
      return;
    }
    const frame = JSON.parse(event.data);

    if (frame.type === "session.ready") {
      outputRate = frame.outputSampleRate;
      await startCapture(frame.inputSampleRate, stream, socket);
    } else if (frame.type === "speech.started") {
      flush();                                   // the caller cut in
    } else if (frame.type === "transcript" && frame.isFinal) {
      console.log(`${frame.role}: ${frame.text}`);
    } else if (frame.type === "session.closed") {
      stream.getTracks().forEach(t => t.stop());
      playback.close();
    }
  };

  return () => socket.send(JSON.stringify({ type: "session.stop" }));
}
```

`startCapture` builds an `AudioContext` at the given rate, loads an
[AudioWorklet](https://developer.mozilla.org/docs/Web/API/AudioWorklet) that converts
float samples to PCM16, and posts roughly 200 ms per frame to the socket. Keep it in a
worklet rather than a `ScriptProcessorNode`: capture on the main thread stutters the
moment your UI does anything.

Route the worklet through a **muted** gain node into the destination. A worklet only
runs while it is connected to the graph, but the captured microphone must never reach
the speakers.

## Avatar calls

When the agent has an avatar, the session response also carries `media`:

```json
{ "token": "…", "expiresIn": 60,
  "media": { "transport": "livekit", "url": "wss://rtc.example.com", "token": "…",
             "joinTimeoutSeconds": 45 } }
```

`joinTimeoutSeconds` is how long the server waits for your caller and the avatar to
join (`AVATAR_JOIN_TIMEOUT_SECONDS`) before it ends the call with `avatar_unavailable`.
If your client has its own connect timeout, keep it longer than this.

The call's audio and video then flow through LiveKit, and the WebSocket carries
only control frames (`session.ready` has `"media": "livekit"`; no binary audio is
sent either way). Your client talks only to your Assemblix deployment.

1. Join the room and publish the microphone:

   ```ts
   import { Room, RoomEvent, Track } from "livekit-client";

   const room = new Room();
   room.on(RoomEvent.TrackSubscribed, (track, _pub, participant) => {
     if (participant.identity !== "avatar") return;
     if (track.kind === Track.Kind.Video) track.attach(videoElement);
     else document.body.appendChild(track.attach());
   });
   await room.connect(media.url, media.token);
   await room.localParticipant.setMicrophoneEnabled(true);
   ```

2. Open the WebSocket with `token` exactly as for a voice call and handle the
   same control frames. Hang up with `session.stop`; the server closes the room.

If the avatar cannot start, `session.closed` arrives with reason `avatar_busy`
(the avatar provider's concurrency limit) or `avatar_unavailable`.

Interrupting the avatar is most reliable with OpenAI realtime voices; with Gemini
Live the avatar can only be interrupted while the model is still generating its
reply.

### bitHuman avatars

Besides Anam, a voice agent can use a [bitHuman](https://www.bithuman.ai) avatar. It
runs in bitHuman's cloud and joins the call exactly like Anam's, so nothing above
changes for your client.

1. Create an API secret at <https://www.bithuman.ai/developer/api-keys> and add it to
   the project as a **bitHuman API Secret** credential.
2. Create an agent in the bitHuman console. Only your account's own agents are
   listed, and the free plan can't create agents, so you need a paid plan or
   purchased credits.
3. In the voice agent, pick **bitHuman**, the credential, a model, then an agent. Only
   agents that have the chosen model generated are listed.

bitHuman bills per talking minute and caps concurrent sessions per plan; a call over
the cap ends with `avatar_busy`. bitHuman avatars are available in voice agents only,
not in workflow avatars, and self-hosted (local) bitHuman rendering is not supported.

### LiveAvatar avatars

A voice agent can also use a [LiveAvatar](https://www.liveavatar.com) (HeyGen) avatar.
It runs in LiveAvatar's LITE mode: LiveAvatar renders the face, and the agent's own
voice drives it. It joins the call like the other avatars, so nothing above changes
for your client.

1. Create an API key at <https://app.liveavatar.com/developers> and add it to the
   project as a **LiveAvatar API Key** credential.
2. In the voice agent, pick **LiveAvatar**, the credential, the **LITE** model, then an
   avatar. Your own avatars are listed first, then LiveAvatar's stock avatars.

LiveAvatar caps the length of one session by plan (Free 2 minutes, Essential 20,
Business 60). A call that runs longer ends with `avatar_unavailable`. The free plan
also allows only one session at a time. LiveAvatar avatars are available in voice
agents only, not in workflow avatars.

## Reading the call back

Every call is recorded, whoever placed it:

```
GET /api/voice-agents/{voiceAgentId}/sessions?page=1&limit=50
GET /api/voice-sessions/{voiceSessionId}
```

The detail response carries the transcript, duration, cost, and every analysis workflow
the call started — each with an execution id you can open through the normal execution
API. See [Analysis hooks](analysis.md) for what those workflows receive.

Calls placed with a project API key are marked as real; calls placed from the editor are
marked `isDebug`, so your dashboards can tell rehearsals from customers.

## Limits

- One token, one call. Re-mint for each.
- A call is capped by the server's session wall-clock limit; when it hits, you get
  `session.closed` with `reason: "timeout"`.
- No telephony (SIP) and no drop-in widget yet. The protocol above is what there is.
