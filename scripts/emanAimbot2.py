import math
import time
import random
import minescript as ms

# --- CONFIGURATION ---
EYE_HEIGHT = 1.62
TARGET_NAME = "r1zzyd1zzy"  # The specific name tag to look for
FOLLOW_STRENGTH = 0.82      # 1.0 = instant, lower = smoother
MICRO_ADJUST = 0.02         # Human-like jitter
# ---------------------

ms.echo("§e[AimAssist] Searching for: " + TARGET_NAME)

def normalize(a):
    """Keep angles between -180 and 180."""
    return (a + 180) % 360 - 180

def find_target():
    """Returns the entity only if the name matches exactly."""
    for e in ms.entities():
        # Using getattr to safely handle potential missing attributes
        name = getattr(e, "name", "")
        if name and name.lower() == TARGET_NAME.lower():
            return e
    return None

def aim_at(entity):
    """Calculates the vector and applies orientation."""
    px, py, pz = ms.player_position()
    yaw, pitch = ms.player_orientation()

    # Accessing the .position list to fix the AttributeError
    tx = entity.position[0]
    ty = entity.position[1] + 1.45 # Aiming at upper chest/head
    tz = entity.position[2]

    dx = tx - px
    dy = ty - (py + EYE_HEIGHT)
    dz = tz - pz

    horiz = math.hypot(dx, dz)

    # The Trigonometry core:
    # atan2(dx, dz) gives the horizontal angle (Yaw)
    # atan2(dy, horiz) gives the vertical angle (Pitch)
    desired_yaw = -math.degrees(math.atan2(dx, dz))
    desired_pitch = -math.degrees(math.atan2(dy, horiz))

    # Calculate difference and apply smoothing
    delta_y = normalize(desired_yaw - yaw)
    delta_p = normalize(desired_pitch - pitch)

    next_y = yaw + (delta_y * FOLLOW_STRENGTH) + random.uniform(-MICRO_ADJUST, MICRO_ADJUST)
    next_p = pitch + (delta_p * FOLLOW_STRENGTH) + random.uniform(-MICRO_ADJUST, MICRO_ADJUST)

    ms.player_set_orientation(next_y, next_p)

# --- MAIN ENGINE ---
try:
    while True:
        target = find_target()
        
        if target:
            # ONLY takes control if the target is found
            aim_at(target)
        
        # If no target is found, the script does nothing here,
        # allowing your normal mouse movements to work.
        
        time.sleep(0.01) # 100Hz refresh rate
except KeyboardInterrupt:
    ms.echo("§cAimAssist Stopped.")