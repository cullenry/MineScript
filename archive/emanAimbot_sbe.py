import math
import time
import random
import minescript as ms

EYE_HEIGHT = 1.62
TARGET_NAME = "r1zzyd1zzy"  # your IGN

FOLLOW_STRENGTH = 0.82   # 1.0 = insta lock (detectable), 0.8 = tight human follow
MICRO_ADJUST = 0.02       # tiny randomness to avoid robotic perfection


def normalize(a):
    return (a + 180) % 360 - 180


def find_target():
    for e in ms.entities():
        if hasattr(e, "name") and e.name.lower() == TARGET_NAME.lower():
            return e
    return None


def aim_at(entity):
    px, py, pz = ms.player_position()
    yaw, pitch = ms.player_orientation()

    ex = px
    ey = py + EYE_HEIGHT
    ez = pz

    tx = entity.x
    ty = entity.y + 1.45  # aim slightly above chest for consistency
    tz = entity.z

    dx = tx - ex
    dy = ty - ey
    dz = tz - ez

    horiz = math.hypot(dx, dz)

    desired_yaw = -math.degrees(math.atan2(dx, dz))
    desired_pitch = -math.degrees(math.atan2(dy, horiz))

    delta_y = normalize(desired_yaw - yaw)
    delta_p = normalize(desired_pitch - pitch)

    # Smooth but extremely tight tracking
    next_y = yaw + (delta_y * FOLLOW_STRENGTH) + random.uniform(-MICRO_ADJUST, MICRO_ADJUST)
    next_p = pitch + (delta_p * FOLLOW_STRENGTH) + random.uniform(-MICRO_ADJUST, MICRO_ADJUST)

    ms.player_set_orientation(next_y, next_p)


ms.chat.send("§aTight Enderman Aim Assist Running...")


while True:
    target = find_target()

    if target:
        aim_at(target)

    time.sleep(0.01)
