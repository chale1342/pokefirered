#!/usr/bin/env python3
'''Headless driver for pokefirered: runs the built ROM in libmgba (no window)
with tools/mgba/bridge.lua loaded, and talks to the bridge over TCP.

Run from the repo root:  python3 .claude/skills/run-pokefirered/driver.py <command>
'''
import argparse
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent
REPO = SKILL_DIR.parents[2]
HOST_SRC = SKILL_DIR / 'mgba-headless.c'
HOST_BIN = SKILL_DIR / 'bin' / 'mgba-headless'
RUN_DIR = SKILL_DIR / 'run'
PID_FILE = RUN_DIR / 'host.pid'
LOG_FILE = RUN_DIR / 'host.log'
PORT_FILE = RUN_DIR / 'port'
BRIDGE = REPO / 'tools' / 'mgba' / 'bridge.lua'
ROM = REPO / 'pokefirered.gba'
ELF = REPO / 'pokefirered.elf'
DEFAULT_SAV = REPO / 'pokefirered.sav'
# 8888 is what the user's interactive mgba-qt bridge uses; stay off it.
DEFAULT_PORT = 8889
FRAME_S = 280896 / 16777216

_syms = None


def port():
    if 'MGBA_BRIDGE_PORT' in os.environ:
        return int(os.environ['MGBA_BRIDGE_PORT'])
    if PORT_FILE.exists():
        return int(PORT_FILE.read_text())
    return DEFAULT_PORT


def send(line, timeout=10):
    with socket.create_connection(('127.0.0.1', port()), timeout=timeout) as s:
        s.sendall((line + '\n').encode())
        data = b''
        while not data.endswith(b'\n'):
            chunk = s.recv(65536)
            if not chunk:
                break
            data += chunk
    resp = data.decode().strip()
    if resp.startswith('err'):
        raise RuntimeError(f'{line!r} -> {resp}')
    return resp


def sym(name):
    global _syms
    if _syms is None:
        _syms = {}
        out = subprocess.run(['arm-none-eabi-nm', str(ELF)], capture_output=True, text=True, check=True).stdout
        for ln in out.splitlines():
            parts = ln.split()
            if len(parts) == 3:
                _syms.setdefault(parts[2], int(parts[0], 16))
    if name not in _syms:
        raise KeyError(f'symbol {name} not found in {ELF.name}')
    return _syms[name]


def addr(text):
    try:
        return int(text, 0)
    except ValueError:
        base, _, off = text.partition('+')
        return sym(base) + (int(off, 0) if off else 0)


def frame():
    return int(send('frame'))


def wait(frames):
    target = frame() + frames
    while frame() < target:
        time.sleep(FRAME_S)


def read(width, a):
    return int(send(f'read{width} {a:#x}'), 16)


def callback2_name():
    cb = read(32, sym('gMain') + 4) & ~1
    sym('gMain')
    names = [n for n, v in _syms.items() if v & ~1 == cb and not n.startswith('$')]
    return names[0] if names else f'{cb:#x}'


def build_host():
    if HOST_BIN.exists() and HOST_BIN.stat().st_mtime >= HOST_SRC.stat().st_mtime:
        return
    HOST_BIN.parent.mkdir(exist_ok=True)
    subprocess.run(['gcc', '-O2', '-Wall', '-o', str(HOST_BIN), str(HOST_SRC), '-lmgba'], check=True)
    print(f'built {HOST_BIN.relative_to(REPO)}')


def running_pid():
    if not PID_FILE.exists():
        return None
    pid = int(PID_FILE.read_text())
    try:
        os.kill(pid, 0)
        return pid
    except ProcessLookupError:
        return None


def cmd_start(a):
    build_host()
    if running_pid():
        sys.exit('already running; use stop first')
    RUN_DIR.mkdir(exist_ok=True)
    p = a.port or DEFAULT_PORT
    PORT_FILE.write_text(str(p))
    os.environ['MGBA_BRIDGE_PORT'] = str(p)
    argv = [str(HOST_BIN)]
    if not a.no_sav:
        src = Path(a.sav) if a.sav else DEFAULT_SAV
        if src.exists():
            # Work on a copy so in-game saves never touch the user's real .sav.
            dst = RUN_DIR / 'session.sav'
            shutil.copyfile(src, dst)
            argv += ['--sav', str(dst)]
        else:
            print(f'no save at {src}; starting fresh')
    if a.fast:
        argv.append('--fast')
    argv += [str(Path(a.rom).resolve()), str(BRIDGE)]
    log = open(LOG_FILE, 'w')
    proc = subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT, start_new_session=True, env=os.environ)
    PID_FILE.write_text(str(proc.pid))
    for _ in range(100):
        time.sleep(0.05)
        if proc.poll() is not None:
            sys.exit(f'host exited:\n{LOG_FILE.read_text()}')
        try:
            print(f'pid {proc.pid} port {p} title {send("title", timeout=1)}')
            return
        except OSError:
            pass
    sys.exit(f'bridge never came up:\n{LOG_FILE.read_text()}')


def cmd_stop(a):
    pid = running_pid()
    if pid:
        os.kill(pid, signal.SIGTERM)
        print(f'stopped {pid}')
    PID_FILE.unlink(missing_ok=True)


def cmd_raw(a):
    print(send(' '.join(a.words)))


def cmd_press(a):
    for key in a.keys:
        send(f'press {key.upper()} {a.hold}')
        wait(a.hold + a.gap)
    print('ok')


def cmd_wait(a):
    wait(a.frames)
    print(frame())


def cmd_ss(a):
    path = Path(a.path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    send(f'screenshot {path}')
    print(path)


def cmd_sym(a):
    print(f'{sym(a.name):#010x}')


def cmd_read(a):
    w = a.width
    print(f'{read(w, addr(a.addr)):#x}')


def cmd_state(a):
    sb1 = read(32, sym('gSaveBlock1Ptr'))
    raw = bytes.fromhex(send(f'range {sb1:#x} 8'))
    x = int.from_bytes(raw[0:2], 'little', signed=True)
    y = int.from_bytes(raw[2:4], 'little', signed=True)
    print(f'callback2={callback2_name()} map={raw[4]}.{raw[5]} pos=({x},{y}) '
          f'party={read(8, sym("gPlayerPartyCount"))} frame={frame()}')


def cmd_boot(a):
    '''Title screen -> CONTINUE -> overworld. Needs a save loaded.'''
    deadline = time.time() + a.timeout
    while time.time() < deadline:
        if callback2_name() == 'CB2_Overworld':
            # CONTINUE first replays "Previously on your quest..." inside the
            # overworld callback; B skips it. A here would talk to things.
            if read(8, sym('gQuestLogState')) in (2, 3):
                send('press B 4')
                wait(30)
                continue
            wait(90)  # let the fade-in finish before anyone presses keys
            cmd_state(a)
            return
        send('press A 4')
        wait(30)
    sys.exit(f'never reached overworld (callback2={callback2_name()})')


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('start', help='build host if needed and launch ROM headless')
    s.add_argument('--rom', default=str(ROM))
    s.add_argument('--sav', help='save file to copy in (default: pokefirered.sav)')
    s.add_argument('--no-sav', action='store_true', help='boot with no save (new game)')
    s.add_argument('--port', type=int)
    s.add_argument('--fast', action='store_true', help='run unthrottled')
    s.set_defaults(fn=cmd_start)
    sub.add_parser('stop').set_defaults(fn=cmd_stop)
    s = sub.add_parser('boot', help='mash A from title to overworld (needs save)')
    s.add_argument('--timeout', type=float, default=60)
    s.set_defaults(fn=cmd_boot)
    s = sub.add_parser('press', help='tap keys in sequence')
    s.add_argument('keys', nargs='+')
    s.add_argument('--hold', type=int, default=4, help='frames held')
    s.add_argument('--gap', type=int, default=16, help='frames waited after release')
    s.set_defaults(fn=cmd_press)
    s = sub.add_parser('wait')
    s.add_argument('frames', type=int)
    s.set_defaults(fn=cmd_wait)
    s = sub.add_parser('ss', help='screenshot to PNG')
    s.add_argument('path')
    s.set_defaults(fn=cmd_ss)
    s = sub.add_parser('sym', help='symbol address from pokefirered.elf (statics included)')
    s.add_argument('name')
    s.set_defaults(fn=cmd_sym)
    s = sub.add_parser('read', help='read memory; addr may be SYMBOL or SYMBOL+off')
    s.add_argument('width', type=int, choices=(8, 16, 32))
    s.add_argument('addr')
    s.set_defaults(fn=cmd_read)
    sub.add_parser('state', help='callback2, map, position, party count').set_defaults(fn=cmd_state)
    s = sub.add_parser('raw', help='send a raw bridge.lua command')
    s.add_argument('words', nargs='+')
    s.set_defaults(fn=cmd_raw)
    a = ap.parse_args()
    a.fn(a)


if __name__ == '__main__':
    main()
