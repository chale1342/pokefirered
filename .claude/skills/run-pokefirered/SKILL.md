---
name: run-pokefirered
description: Build, run, drive, and screenshot the pokefirered ROM headlessly in mGBA. Use when asked to run/launch/start the game, test a change in-game, take a screenshot, press buttons, walk around, read game memory, or check that a ROM change actually works.
---

# Run pokefirered

Paths are relative to the repo root. The agent path is `driver.py`: it compiles a tiny libmgba host
(`mgba-headless.c`), runs `pokefirered.gba` with **no window**, loads `tools/mgba/bridge.lua` into it,
and talks to the bridge over TCP port **8889**. No Xvfb, no mgba-qt, no manual "Tools > Scripting" step.

## Prerequisites (Arch / CachyOS)

```fish
sudo pacman -S --needed arm-none-eabi-binutils libmgba gcc python
```

`tools/agbcc` (built from pret/agbcc) must already be installed in the repo; it is on this machine.

## Build

```fish
make -j(nproc)
```

Incremental rebuilds take under a second. Output: `pokefirered.gba` + `pokefirered.elf` (the driver
reads symbols from the `.elf`, so always rebuild before launching).

## Run (agent path)

```fish
set D .claude/skills/run-pokefirered/driver.py
python3 $D start            # builds bin/mgba-headless on first use, boots ROM with a COPY of pokefirered.sav
python3 $D boot             # title -> CONTINUE -> skips "Previously on your quest" -> overworld (~14 s)
python3 $D state            # callback2=CB2_Overworld map=3.0 pos=(15,8) party=1 frame=860
python3 $D press LEFT LEFT --hold 16   # --hold 16 walks one tile; default hold 4 only turns
python3 $D press START --gap 30
python3 $D ss /tmp/claude-1000/menu.png   # 240x160 PNG; use Read to look at it
python3 $D press B
python3 $D stop
```

Other commands:

| Command | Does |
|---|---|
| `start --fast` | unthrottled (~2000 fps); `boot` takes 0.5 s. Use for anything not timing-sensitive |
| `start --no-sav` | fresh cart, lands in `CB2_Intro`; `boot` will not work (new game needs naming) |
| `start --sav FILE` | copy a different save in |
| `wait N` | block until N emulated frames pass |
| `sym NAME` | address from `pokefirered.elf` (includes `static` symbols, unlike `pokefirered.map`) |
| `read 8\|16\|32 ADDR` | ADDR is hex or `SYMBOL` / `SYMBOL+0x10`, e.g. `read 8 gPlayerPartyCount` |
| `raw <bridge cmd>` | anything in `tools/mgba/bridge.lua`: `write8/16/32`, `range`, `hold`/`release`, `eval <lua>`, `burst <prefix> <n>`, `savestate`/`loadstate <slot or path>`, `reset` |

Keys: `A B SELECT START RIGHT LEFT UP DOWN R L`. `press` is synchronous (waits hold+gap frames);
`raw press` is not.

Fast iteration on a change: get to the spot once, `raw savestate /abs/path.ss0`, then after each
rebuild `stop`, `start`, `raw loadstate /abs/path.ss0`. Savestates embed the old ROM's RAM layout; if
the change moves EWRAM/IWRAM symbols, re-create the state with `boot`.

Files: `run/host.log` (host stderr + Lua `console:log`), `run/session.sav` (the save the game writes
to), `run/host.pid`. `bin/` and `run/` are gitignored.

## Run (human path)

`mgba-qt pokefirered.gba`, then Tools > Scripting > console: `dofile("tools/mgba/bridge.lua")` (absolute
path). That bridge listens on 8888 and `python3 tools/mgba/cmd.py <cmd>` talks to it. **Before
launching mgba-qt, run `pgrep -af mgba`**: a second `mgba-qt` call hands the ROM to the existing
window and resets the user's live session. The headless host does not have this problem and does
not touch 8888.

## Test

No unit tests. `make compare` cannot pass (this is a modified ROM). Verification = build + drive.

## Gotchas

- libmgba 0.10's `mScriptContextLoadFile` only compiles the Lua chunk and silently never runs it; the
  host calls the Lua engine's `load` + `run` itself and prints `getError`. If you change the host,
  keep that.
- libmgba also never fires the Lua `frame` callback on its own (mgba-qt does); the host triggers it
  after every `runFrame`. Without it, socket `received` callbacks and `press` releases never happen.
- Lua `console:log` only reaches `run/host.log` because the host attaches its logger; it filters
  everything below WARN except the `Scripting` category (GBA DMA INFO logs are thousands per second).
- `mCoreLoadFile` does not autoload `pokefirered.sav`; the driver passes a copy via `--sav`. The
  user's real save is never written.
- After CONTINUE, `gMain.callback2` is already `CB2_Overworld` while the quest-log recap plays.
  "Really in the overworld" = `CB2_Overworld` **and** `gQuestLogState` not 2/3. Pressing A during the
  recap advances it; B skips it.
- `bridge.lua` port comes from `MGBA_BRIDGE_PORT` (default 8888); the driver sets 8889.
- `pkill -f mgba-headless` kills your own shell if the command line contains that string; use
  `driver.py stop` or `pkill -x mgba-headless`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `ConnectionRefusedError` on port 8888 from `tools/mgba/cmd.py` | that client is for the mgba-qt bridge; use `driver.py raw ...` (8889) |
| `script error: ...` on `start` | Lua error in `tools/mgba/bridge.lua`; message has the line |
| `already running; use stop first` | `python3 $D stop` |
| `symbol X not found` | rebuild (`make`), the `.elf` is stale or the symbol was renamed |
