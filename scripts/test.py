import minescript
import time, math, random

# --- Config ---
SCAN_RANGE = 5
EYE_HEIGHT = 1.62
BASE_DELAY = 0.015
STEPS = 20
CURVE_STRENGTH = 0.3

TARGET_BLOCKS = [
    "minecraft:diamond_ore",
    "minecraft:emerald_ore",
    "minecraft:gold_ore",
    "minecraft:iron_ore",
    "minecraft:coal_ore",
    "minecraft:redstone_ore",
    "minecraft:lapis_ore"
]

# --- Helpers ---
def normalize(angle):
    angle = angle % 360
    if angle > 180:
        angle -= 360
    return angle

def scan_blocks():
    px, py, pz = [int(round(c)) for c in minescript.player_position()]
    found = []
    for dx in range(-SCAN_RANGE, SCAN_RANGE + 1):
        for dy in range(-SCAN_RANGE, SCAN_RANGE + 1):
            for dz in range(-SCAN_RANGE, SCAN_RANGE + 1):
                x, y, z = px + dx, py + dy, pz + dz
                block = minescript.getblock(x, y, z)
                if block in TARGET_BLOCKS:
                    found.append((x, y, z))
    return found

def get_relative_angles(block):
    px, py, pz = minescript.player_position()
    yaw0, pitch0 = minescript.player_orientation()
    ex, ey, ez = px, py + EYE_HEIGHT, pz
    x, y, z = block
    dx, dy, dz = x + 0.5 - ex, y + 0.5 - ey, z + 0.5 - ez
    horiz = math.hypot(dx, dz)
    rel_yaw = normalize(-math.degrees(math.atan2(dx, dz)) - yaw0)
    rel_pitch = normalize(-math.degrees(math.atan2(dy, horiz)) - pitch0)
    return rel_yaw, rel_pitch

def smooth_aim_curved(block):
    px, py, pz = minescript.player_position()
    yaw, pitch = minescript.player_orientation()
    delta_y, delta_p = get_relative_angles(block)

    perp_yaw = -delta_p
    perp_pitch = delta_y

    for i in range(1, STEPS + 1):
        frac = i / STEPS
        base_yaw = yaw + delta_y * frac
        base_pitch = pitch + delta_p * frac

        curve_factor = math.sin(math.pi * frac) * CURVE_STRENGTH
        curve_yaw = perp_yaw * curve_factor
        curve_pitch = perp_pitch * curve_factor

        jitter_yaw = random.uniform(-0.12, 0.12)
        jitter_pitch = random.uniform(-0.12, 0.12)

        next_y = base_yaw + curve_yaw + jitter_yaw
        next_p = base_pitch + curve_pitch + jitter_pitch
        minescript.player_set_orientation(next_y, next_p)
        time.sleep(BASE_DELAY + random.uniform(-0.001, 0.001))

def mine_block(block):
    """Mine until block is gone, then move to next"""
    smooth_aim_curved(block)
    while True:
        current_block = minescript.getblock(*block)
        if current_block not in TARGET_BLOCKS:
            break  # block broken, move on
        minescript.player_press_attack(True)
        time.sleep(0.05)
        minescript.player_press_attack(False)
        # keep aiming slightly in case block moves
        smooth_aim_curved(block)

# --- Main loop ---
while True:
    targets = scan_blocks()
    if targets:
        px, py, pz = minescript.player_position()
        targets.sort(key=lambda b: (b[0]-px)**2 + (b[1]-py)**2 + (b[2]-pz)**2)
        for block in targets:
            mine_block(block)
    else:
        time.sleep(0.2)
