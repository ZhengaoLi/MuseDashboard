# Muse Monitor (wall display)

A read-only page for a 1920×1080 screen on this machine. Nothing to click or scroll: the clock, the recommendation, who/what needs you, today and tomorrow, deadlines, tasks, waiting items, projects, later this week and today's papers are all on one screen.

- Address: `http://127.0.0.1:5050/static/monitor.html` (the normal dashboard stays at `/`).
- Data: `GET /api/state` every 10 s; the clock ticks every second. It makes no other request and sends nothing.
- If a panel has more rows than fit, the rest is summarised as "+N more" (never scrolls).
- Header: counts of what needs you / is due within 3 days / is to do / is on today; a dot shows how recently Muse updated (amber/red when stale or the connection is lost; the last data stays on screen, dimmed).
- A window that is not 1920×1080 is scaled to fit. The mouse pointer is hidden. The page reloads itself once a day around 04:00 so a new release is picked up.

Open it full-screen in a kiosk browser, for example:

    chromium --kiosk --noerrdialogs --disable-infobars --incognito http://127.0.0.1:5050/static/monitor.html

## Focus view (one thread, full screen)
Press **Show on wall** on a thread card (or on the recommendation) in the dashboard — or tell Muse "next I'll work on X" — and the wall switches from the overview (ambient mode) to a full-screen view of that thread. Nothing else is on it: no counts, no unrelated deadlines, no ordinary alerts.
- **Hero:** the thread's own name (it never changes when the current task does). Underneath, the changing focus: Muse's recommended focus *if it is about this thread* (with its reason), or the task you picked.
- **Do this now:** the task you picked, else the one Muse recommends, else a task planned today/overdue. With none of those, the thread's recorded next step, labelled **Next step** (a recorded step is not an instruction); only its first top-level step is large, the following ones are quiet. The card carries `data-kind`/`data-ref` and an unused `.cta` slot, so a future "Continue working" flow attaches there; today it only points at the task.
- **Quiet side:** **Decided** (journal notes of kind `decision` on this thread, and choices you made on inbox items — each with date and who: Muse or you), **Blocked by** (the project's `blockers` and blocked tasks, word for word — no impact is ever claimed), **Where it stands** (the thread summary), **Waiting on**. A section with no recorded data is left out; the least important one is dropped first when space runs out.
- **Where you left off:** the latest journal note on this thread.
- **Interruptions:** one pill at the top, only for an event starting within 15 minutes, a deadline within 3 hours, or an open alert (a sensitive one shows only "An alert needs you"). The bottom line says "Nothing urgent elsewhere · checked HH:MM" only when Muse is reporting normally and nothing is urgent; otherwise it says how stale the data is, or that the connection is lost.
- **Never shown:** objectives, time estimates, materials or dependencies (nothing records them), and sensitive inbox items.
It goes back to the overview after 6 hours or at 04:00, when the thread is archived, or when you press **Back to overview** (the header chip on the dashboard). Switching takes up to 10 seconds. The wall stays read-only, and choosing what to show changes no commitment (the recommended focus and the thread are untouched).

## Self-reload after a deploy
The page fetches its own three files (`monitor.html`, `.css`, `.js`) once a minute and reloads itself as soon as any of them differs from what it loaded, so a frontend deploy shows up on the wall without touching the screen. A failed or partial fetch changes nothing. The 04:00 reload stays as a safety net.

## Blocks take the wall by themselves (v3.0)
A **confirmed** calendar event linked to a thread (20 min – 3 h) takes the screen from 10 minutes before it starts to 5 minutes after it ends, with a small "AUTO · … · now" label so it is never mistaken for your own choice. A thread you put on the wall yourself always wins. Muse's **tentative** (proposed) blocks never take the screen: they appear as a dashed "PROPOSED … waiting for your OK" strip on the overview until you say yes. Nothing is stored for this; it is worked out from the schedule on every poll.
