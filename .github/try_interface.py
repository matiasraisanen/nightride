# Starts the player's interface in a pretend terminal, lets it run for a few seconds, and exits
# with Alt-X. Fails if the player crashes, doesn't exit, or logs an error. The build workflow runs
# it on macOS, where nobody can try the player by hand.
#
#   python3 try_interface.py NIGHTRIDE_COMMAND LOG_FILE [TEXT_THAT_MUST_SHOW ...]
import fcntl
import os
import pty
import select
import struct
import subprocess
import sys
import termios
import time

command, log_file, *expected = sys.argv[1:]

main_fd, child_fd = pty.openpty()
# 80 by 25, like in the old days
fcntl.ioctl(child_fd, termios.TIOCSWINSZ, struct.pack("HHHH", 25, 80, 0, 0))
env = dict(os.environ, TERM="xterm-256color")
process = subprocess.Popen(
    [command], stdin=child_fd, stdout=child_fd, stderr=child_fd, env=env, start_new_session=True
)
os.close(child_fd)

output = b""


def read_for(seconds):
    # Reads what the player draws, so it never waits on a full terminal
    global output
    end = time.time() + seconds
    while time.time() < end and process.poll() is None:
        ready, _, _ = select.select([main_fd], [], [], 0.2)
        if ready:
            try:
                output += os.read(main_fd, 65536)
            except OSError:
                return


read_for(10)
if process.poll() is not None:
    sys.exit(f"The player stopped by itself (exit code {process.returncode})")
# Alt-X: exit right away
os.write(main_fd, b"\x1bx")
read_for(30)
try:
    # The terminal closes a moment before the player has exited
    process.wait(timeout=10)
except subprocess.TimeoutExpired:
    process.kill()
    sys.exit("The player did not exit on Alt-X")

text = output.decode(errors="replace")
log = open(log_file, encoding="utf-8", errors="replace").read()
print(log)
problems = []
if process.returncode != 0:
    problems.append(f"The player exited with code {process.returncode}")
if "Traceback" in log or "-[ERROR]:" in log or "-[CRITICAL]:" in log:
    problems.append("The log has errors")
for words in expected:
    if words not in text:
        problems.append(f"The screen never showed {words!r}")
if problems:
    print(text[-3000:])
    sys.exit("\n".join(problems))
print("OK")
