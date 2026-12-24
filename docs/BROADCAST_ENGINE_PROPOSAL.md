# Continuous Esports Broadcast Engine — Audit + Proposal

Date: 2026-12-24 · Baseline: `056ba70` + Kokoro series (`db2f855`, 226 tests)
Gate note: Kokoro voice validation (listening test) is still pending on the
user's Windows PC. This milestone is implemented as a **separate, reviewable**
set of commits that **does not touch any Kokoro file** and can be disabled
with one setting (`broadcast_enabled=false`). Content tuning after the
listening test remains possible without redesigning anything below.

## Audit: what exists today (verified in code)

| Capability | Current state | Gap vs spec |
|---|---|---|
| Event commentary | Orchestrator decides per verified event; template + Groq providers; name guard + repetition guard | Depends entirely on events; quiet phases get one static inactivity template pair |
| Continuous conversation | Inactivity heartbeat in `process_frame` fires a single fixed template after `silence_tolerance_sec` (45s) | No topic variety, no MatchState-driven discussion (strategy/performance/count trends), no audience prompts, cadence tied to event silence only |
| Two-caster coordination | Template emits A+B pairs; orchestrator alternation via providers | Background beats don't exist, so no turn-taking during quiet play |
| Priority | **No priority field anywhere.** Queue is pure FIFO; `max_queue` check in orchestrator drops non-emergency uniformly | Critical cannot jump ahead or replace queued low-priority speech |
| Fast response | TTS already async (mixer worker thread); per-stage latency in snapshot `performance` | No stale-line expiry (a 2-minute-old background line still gets spoken), queue internally unbounded (`queue.Queue()`), no per-line event→audio latency |
| Audience engagement | Nothing | No verbal prompts; (correctly) no fake chat |
| Stability | Capture worker, TTS worker, OBS reconnect, LLM timeouts, emergency stop all exist | `MatchMemory.events` grows unbounded over a long session; `_last_by_key`, player-count history unbounded |

## Smallest compatible changes (extend-only, no redesign)

1. **Priority classes** — add `priority` (`critical|high|normal|background`)
   + `source_event_ts` to `CommentaryLine`; mapping from event type in one
   place (`priority_for_event`), stamped by the orchestrator after
   generation (providers unchanged). Spec mapping: critical = Booyah,
   confirmed elimination, match end; high = knock, multi-engagement,
   final zone; normal = zone/count/feed-change; background = inactivity
   + audience prompts.
2. **Bounded priority queue** — replace the mixer's internal FIFO with a
   bounded pending list (single worker, still strictly sequential = never
   overlapping). Insertion by priority; enqueueing critical drops queued
   background (safe preemption — the currently speaking line always
   finishes); exceeding `queue_max_depth` evicts lowest-priority oldest;
   dequeue drops stale `normal`/`background` lines older than
   `stale_after_sec`. Counters (`stale_dropped`, `preempted_dropped`,
   `max_depth_seen`, wait/event→audio averages) exposed in mixer status.
3. **BroadcastDirector** (new small module `brain/broadcast.py`) — pure,
   deterministic beat generator over MatchState facts only: live player
   count, confirmed-elimination totals (memory counters), verified-name
   spotlight (feed-confirmed names only), zone/strategy discussion
   (generic, hedged, no invented positions), and audience prediction
   prompts (verbal questions only — no fake replies/statistics).
   A-statement/B-reaction turn-taking; lines pass the existing
   name-guard + repetition-guard path before enqueue.
4. **Engine cadence** — extend the existing frame-driven heartbeat:
   when `broadcast_enabled`, queue is near-empty, and the background
   interval elapsed, ask the director for a beat. No new threads.
5. **Latency stamps** — `queued_at` at enqueue; mixer measures queue
   wait and event→audio per line (rolling averages in status/performance).
6. **Long-session bounds** — `MatchMemory` retains last 1000 events with
   lifetime `event_counts` counters preserved (MatchState gains
   `event_counts`); player-count history and commentary lists capped.

Deliberately NOT changed: provider ABCs, Kokoro/ElevenLabs/Piper/Edge
code, S1 name-safety semantics, MatchState truth lanes, detector,
OBS source, spectator vision, UI structure (snapshot gains additive keys).

## Settings (all defaults preserve current behaviour in busy play)

CommentarySettings: `broadcast_enabled=True`, `background_interval_sec=30`.
AudioSettings: `queue_max_depth=8`, `stale_after_sec=20`.

## Verification plan (`tests/test_broadcast.py`)

Priority ordering + safe preemption; stale discard (critical exempt);
bounded-queue eviction; simulated-pause engine run (beats fire, only
verified names/real counts spoken, guard-clean); audience prompt has no
fake replies/stats; per-line latency stamps; 3000-event long-session
memory bound with correct counters; full-suite regression.
