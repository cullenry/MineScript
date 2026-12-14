import minescript
import time
import math

TARGET_NAME = "r1zzyd1zzy"
MAX_RANGE = 45
LOCK_TIMEOUT = 6.0
FOLLOW_STRENGTH = 0.55

current_target = None
last_seen = 0
enabled = False
caps_held = False
last_status = 0


def normalize(a):
    return (a + 180) % 360 - 180


def precise_smooth_aim(tx, ty, tz):
    px, py, pz = minescript.player_position()
    yaw, pitch = minescript.player_orientation()

    ex, ey, ez = px, py + 1.6, pz
    dx = tx - ex
    dy = ty - ey
    dz = tz - ez
    horiz = math.hypot(dx, dz)

    desired_yaw = -math.degrees(math.atan2(dx, dz))
    desired_pitch = -math.degrees(math.atan2(dy, horiz))

    dyaw = normalize(desired_yaw - yaw)
    dpitch = normalize(desired_pitch - pitch)

    yaw += dyaw * FOLLOW_STRENGTH
    pitch += dpitch * FOLLOW_STRENGTH

    minescript.player_set_orientation(yaw, pitch)


def find_target():
    ents = minescript.entities(sort="nearest", limit=25)

    for e in ents:
        try:
            etype = (e.get("id") or e.get("type") or "").lower()
            name = (e.get("name") or "").lower()

            if "enderman" not in etype:
                continue
            if TARGET_NAME.lower() not in name:
                continue

            x = e.get("x")
            y = e.get("y")
            z = e.get("z")
            if x is None:
                continue

            return (x, y + 1.4, z)

        except:
            continue

    return None


def handle_toggle():
    global enabled, caps_held, last_status

    if minescript.is_key_pressed("caps_lock"):
        if not caps_held:
            enabled = not enabled
            caps_held = True
            last_status = 0  # resets status timer

            if enabled:
                minescript.echo("§a[AimBot] Aimlock ENABLED — NOW ACTIVE")
            else:
                minescript.echo("§c[AimBot] Aimlock DISABLED")
    else:
        caps_held = False


def status_reminder():
    global last_status

    if not enabled:
        return

    if time.time() - last_status >= 3:
        minescript.echo("§b[AimBot] Running — Locked Aim Active")
        last_status = time.time()


def main():
    global current_target, last_seen

    minescript.echo("§bTight Aim Enderman Lock Loaded (Press CAPS to toggle)")

    try:
        while True:
            handle_toggle()
            status_reminder()

            if not enabled:
                time.sleep(0.02)
                continue

            if (not current_target) or (time.time() - last_seen > LOCK_TIMEOUT):
                current_target = find_target()

            if current_target:
                last_seen = time.time()
                tx, ty, tz = current_target
                precise_smooth_aim(tx, ty, tz)

            time.sleep(0.02)

    except KeyboardInterrupt:
        minescript.echo("§c[AimBot] Stopped safely.")
    except Exception as e:
        minescript.echo(f"§cError: {e}")


if __name__ == "__main__":
    main()
