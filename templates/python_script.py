"""TEMPLATE: one-line description of what this script does.

Usage:  \\template_name [arg1] [arg2]
Stop:   press END (or \\killjob <id>; see \\jobs)

Copy to scripts/<name>.py, rename, and fill in tick().
"""
import queue
import sys
import time

import minescript as m
from minescript import EventQueue, EventType

# --- CONFIG -----------------------------------------------------------------
TAG = "§b[template]§r"
STOP_KEY = 269          # GLFW_KEY_END  (see docs/quick-reference.md for key codes)
LOOP_DELAY = 0.05       # seconds; 0.05 = 1 game tick
# ----------------------------------------------------------------------------


def release_all_keys():
    """Release every simulated input so nothing stays held after the script stops."""
    for press in (m.player_press_forward, m.player_press_backward, m.player_press_left,
                  m.player_press_right, m.player_press_jump, m.player_press_sprint,
                  m.player_press_sneak, m.player_press_use, m.player_press_attack):
        press(False)


def stop_requested(events: EventQueue) -> bool:
    """Drain pending events without blocking; True if the stop key was pressed."""
    try:
        while True:
            ev = events.get(block=False)
            if ev.type == EventType.KEY and ev.key == STOP_KEY and ev.action == 1:
                return True
    except queue.Empty:
        return False


def tick(args) -> bool:
    """One unit of work. Return False to finish."""
    return True


def main(args):
    m.echo(f"{TAG} started. Press END to stop.")
    with EventQueue() as events:
        events.register_key_listener()
        try:
            while not stop_requested(events):
                if not tick(args):
                    break
                time.sleep(LOOP_DELAY)
        except Exception as e:  # show errors in chat, not just the log
            m.echo(f"{TAG} §cerror: {e}")
            raise
        finally:
            release_all_keys()
            m.echo(f"{TAG} stopped.")


if __name__ == "__main__":
    main(sys.argv[1:])
