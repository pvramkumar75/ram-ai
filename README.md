# RAM AI — a desktop agent for Windows 11

RAM AI runs on your own PC. You tell it what you need in plain words, an AI model plans the steps, and typed tools carry them out: Outlook, WhatsApp, files, Excel/Word/PowerPoint, the web, PowerShell and Python, and mouse/keyboard control of any app. **Anything outward-facing or destructive (sending, deleting, changing things) waits for your approval**, and every action is written to an audit log. Routine steps that only look (the date, running programs, memory, which files exist) or open your own document run without asking; Settings can switch that off.

## Install (one line)

Open **PowerShell** (Start → type `PowerShell` → Enter) and paste:

```powershell
irm https://raw.githubusercontent.com/pvramkumar75/ram-ai/main/get.ps1 | iex
```

What this does: downloads the latest release from this repository, **checks its SHA-256 checksum**, installs it to `%LOCALAPPDATA%\RAM_AI\app` (no administrator rights), installs Python 3.12 for your user if needed, creates the Desktop/Start-menu shortcuts and adds the `ramai` command. It takes 2–5 minutes the first time.

Prefer a ZIP? Download `RAM_AI_v*.zip` from [Releases](https://github.com/pvramkumar75/ram-ai/releases), right-click → **Extract All**, then double-click **`Install_RAM_AI.bat`** in the extracted folder.

On first start RAM AI asks for your name, a name for the computer, and an **AI key**: DeepSeek, OpenAI, Sarvam, or a local model (Ollama / LM Studio). Each person uses their own key. Keys are encrypted with Windows DPAPI and never leave your PC except to the provider you chose.

## Use it from the terminal

```powershell
ramai                                   # open the app
ramai "summarise today's unread mail"   # run a task here; approvals are asked in the terminal
ramai run --pre-approve "..."           # approve the whole task up front
ramai voice                             # speak a task (needs Windows "Online speech recognition" on)
ramai status                            # is it running? which model?
ramai history -n 10                     # recent tasks
ramai schedules                         # list scheduled tasks (run / pause / resume / delete <id>)
ramai doctor                            # health check: Python, packages, Outlook, WhatsApp, model
ramai update                            # install the newest release (a copy of the current one is saved first)
ramai rollback                          # go back to the version saved before the last update
ramai stop
```

Open a **new** terminal after installing so `ramai` is on your PATH.

## What it can do

- **Outlook** ("mail"; desktop app, else the web): search and summarise mail, write and send email with attachments (approval first).
- **WhatsApp** ("message"/"msg"; desktop app, else WhatsApp Web): find a chat, send formatted messages.
- **Short names**: say "mail KVR" or "message Suresh" - initials, first names, nicknames and the part of an address before @ are matched to the right person. If several match, the one you interact with most is picked and shown on the approval card. Every confirmed send teaches RAM AI that short form.
- **Voice**: HOLD 🎤 (or Ctrl+M) while you speak, let go to send; Indian English by default, Hindi/Telugu/Tamil and more in Settings. Terminal: `ramai voice`.
- **Hands-free voice**: press Hands-free (or Ctrl+Alt+H in any app) and just talk. RAM AI keeps listening, says short replies aloud and tells you when it needs you. Say "stop" to stop the task, "pause" / "resume", or "stop listening" to turn it off. **Approve by voice**: when something needs your OK, RAM AI reads the action out (who it goes to, what it does) and asks you to say **"confirm"**. Only that word approves it, and only that one action; a plain "yes" just gets a reminder, "no" always works, and a spoken sentence that is not an answer is treated as a change request. Pairing another PC, running code, installing and saving memories stay button-only, and Settings > General can switch voice approval off. The server checks all of this too, and the audit log records that it was decided by voice.
- **Wake phrase**: switch on Settings > General > "Listen for a wake phrase" and just say **"Hey RAM AI"** to start hands-free voice, from any app. Windows recognises the phrase on this PC (nothing is sent anywhere, no extra install or key). You can choose your own phrase; any greeting works ("Hi", "Hey", "OK"), and a distinctive name also works alone. Settings shows live what it last heard, and "Only when very clear" is there for rooms where others talk. The main window always shows whether it is really listening, and why not if it cannot.
- **Keeps moving**: long batches of mail are read in parts so nothing is lost to a time limit; your own command goes ahead of a scheduled job that is using the screen; in hands-free, talk nearby that does not sound like a request is ignored (say the name first if you meant it); and it says so when the AI service is slow instead of sitting silent.
- **Watch it work**: while a task runs you see each step as if you were doing it yourself: the mouse travels to the app's taskbar button and clicks it ("open ChatGPT" shows the real window opening and staying in front), Outlook comes up, the search appears in its own search box and each mail opens on the screen. The little RAM AI window stays on top with the live steps. It costs a few seconds per task; Settings > "Show every step on the screen" switches it off for background speed. Scheduled runs are never shown.
- **It talks to you on the screen**: while RAM AI works in another app it types what it wants to tell you in a small panel near the bottom of the screen: what it is about to do, a question, that it needs your OK, and how it ended, with a line under it for what it is doing right now. Clicks go through the panel, and screenshots and most screen sharing leave it out. Settings > "Type what RAM AI wants to tell me on the screen" switches it off.
- **Talk naturally**: hands-free waits 2 seconds of silence before taking your sentence (adjustable), and twice as long when you trail off on "and", "um" and the like, so it no longer cuts you off mid-sentence.
- **Interrupt any time**: speak while RAM AI is talking and it stops talking and listens. Speak while a task runs and the task pauses until you finish, then carries on with your change ("make it Friday instead"), stops ("stop") or stays paused ("pause"). Settings can switch this off.
- **Change a task while it runs**: type or say what should be different ("make it Friday instead"). RAM AI drops what it was planning and carries on with the change; a message waiting for your approval is held back and prepared again. Choose "New task instead" to start something separate.
- **It remembers the chat**: what you ask next continues the task on screen. RAM AI is given everything asked, answered and done in it, also work you stopped half-way, so "start again", "open their pages" or "I mean in Chrome" are understood. The line above the box says which chat is remembered; **New task** starts an empty one, and **Recent** opens an older chat to carry on with. A chat nobody touched for six hours ends by itself. On the phone, /new starts a new chat. Approvals never carry over.
- **Only the task's window while working**: during a task the RAM AI window minimises, so all you see is the app it works in. It comes back as a small window when it needs your OK or an answer, goes away again once you have given it, and returns when the task is done. Call it any time with the wake phrase or Ctrl+Alt+H. Settings > General > While a task runs also offers a small movable window (current step, approvals, Talk, Pause, Stop) or a panel on the right edge.
- **Mouse and keyboard without asking each time**: a task may use the mouse and keyboard straight away (Settings > General can turn this off). Sending, deleting and overwriting still ask for your OK, and every automatic grant is written to the audit log.
- **Natural voice, with mute**: replies sound like a person (short, warm, with contractions) and use Microsoft's natural voices when they are installed (the words it says are sent to Microsoft; Settings > General > Voice lets you pick the voice or keep to voices on this PC). **Mute** (button, Ctrl+Alt+M, or say "mute" / "unmute") stops it talking but it keeps listening, and a green **Voice on** or amber **Muted** pill stays on screen, also while its window is minimised.
- **Side by side**: the chat is on the left, and the app RAM AI works in shows live on the right, with **Take control** and **Stop** above it. Recent chats are behind **Recent**; the computer, AI model and recent windows are behind **Details**. Dark by default; light is in Settings.
- **People in Outlook by name**: a name is looked up in Outlook's own address book first; past mail only decides between several matches.
- **Take control mid-task**: just use your mouse/keyboard to fix something - RAM AI pauses, waits until you stop, looks at the screen again and carries on. Or press 🖐 Take control (Ctrl+Alt+P) and Resume when done.
- **Phone**: command RAM AI from your phone through your own private Telegram bot (Settings > Phone). Type a task, get the result back, tap Approve or Decline for sensitive actions. /schedules runs, pauses or resumes routines; reply to a result to follow up; tap 'Send me the files' to get what a task made. Results arrive formatted, with tables as table pictures. Nothing is opened on your PC; only the one phone you pair can use it.
- **Honest results**: a task whose send/delete/save did not happen is shown as "NOT fully done" (never a plain "Done"), the same request is never run twice at once, repeating failures stop quickly with a clear report, only one task drives the screen at a time, and WhatsApp chats are read with who said what.
- **Self-healing**: windows covering the work are minimised and restored afterwards, a failed read repairs the window and retries, a locked PC or a lost connection is waited for (and your phone told), and a short note is learned when something only worked on the second way (Settings shows them).
- **Update notice**: RAM AI tells you (window, phone, ramai status) when a newer version exists; one button or ramai update installs it. A copy of the current version is saved first; Settings > Go back (or ramai rollback) undoes an update. If the program files changed while RAM AI was running (for example after git pull), opening it again restarts it on the new code, unless a task is running.
- **Scheduling**: "every weekday at 9:00 ask ChatGPT for copper prices and WhatsApp them to me". Runs while RAM AI is open; it can start with Windows.
- **Documents**: create and edit Excel, Word and PowerPoint; Power BI guidance; read PDF/DOCX/XLSX/CSV/PPTX.
- **Code**: PowerShell/cmd and Python in an isolated workspace; installs packages when a task needs them.
- **Any app**: screenshots, OCR, UI Automation, mouse and keyboard, with a live view of what the agent is doing.
- **Two PCs**: pair an office and a personal PC over pinned TLS.

Emergency stop: **Ctrl+Alt+Q** or the red STOP button. Take control / resume: **Ctrl+Alt+P**. Hands-free voice: **Ctrl+Alt+H**. Mute / unmute its voice: **Ctrl+Alt+M**. Stop listening / listen again: **Ctrl+Alt+L**.

## Security in short

- Loopback-only server with a per-launch token; nothing listens on your network unless you pair a second PC.
- Folders are inaccessible until you add them in Settings → Folders; credential stores and system folders are always blocked.
- Approvals are bound to the exact action (a changed recipient or file needs a new approval).
- Text from emails, web pages and chats is treated as data, never as instructions.

More: [`docs/THREAT_MODEL.md`](docs/THREAT_MODEL.md) and [`docs/GUIDES.md`](docs/GUIDES.md) (providers, Outlook, WhatsApp, pairing, troubleshooting).

## Uninstall

Run `Uninstall_RAM_AI.bat` in the install folder (`%LOCALAPPDATA%\RAM_AI\app`). Your settings and history are kept unless you choose to delete them.

## Develop

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt -r requirements-dev.txt
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m ramai
```

`ramai/` holds `core` (settings, DPAPI secrets, SQLite audit), `policy`, `tools/*` (typed tool registry), `engine` (planner, approvals, executor), `providers` (DeepSeek / OpenAI / Sarvam / local), `scheduler`, `remote` (two-PC), `server` (loopback API), `cli` and `ui/`.

Releasing: bump `VERSION` in `ramai/core.py`, then `python scripts/publish_release.py` (builds the ZIP, scans it for personal data, writes `SHA256SUMS.txt` and creates the GitHub release that `get.ps1` installs).
