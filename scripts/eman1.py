import minescript
import math
import time

# --- CONFIG ---
EYE_HEIGHT = 1.62
TARGET_ID = "entity.minecraft.enderman"
BASE_DELAY = 0.005 
CURVE_STRENGTH = 1.2 
DEADZONE = 0.8      

# Combat/Movement Config
ATTACK_RANGE = 3.2
STOP_DISTANCE = 1.8
SPRINT_DISTANCE = 8.0

# --- STATE VARIABLES ---
locked_target_id = None
last_pos = (0, 0, 0)
last_pos_time = time.time()
stuck_timer = 0

def normalize(angle):
    while angle <= -180: angle += 360
    while angle > 180: angle -= 360
    return angle

def is_solid(x, y, z):
    b = minescript.get_block(x, y, z)
    return b != "minecraft:air" and b != "minecraft:water" and b != "minecraft:cave_air"

def handle_obstacles(yaw):
    """Detects blocks and manages stuck states."""
    global last_pos, last_pos_time, stuck_timer
    
    px, py, pz = minescript.player_position()
    rad = math.radians(yaw)
    nx, nz = -math.sin(rad) * 1.5, math.cos(rad) * 1.5
    
    # 1. Physical Collision Check
    blocked_feet = is_solid(px + nx, py, pz + nz)
    blocked_head = is_solid(px + nx, py + 1, pz + nz)

    # 2. Movement Progress Check (Stuck Detection)
    # Check distance traveled since last check
    dist_moved = math.sqrt((px - last_pos[0])**2 + (pz - last_pos[2])**2)
    current_time = time.time()
    
    if dist_moved < 0.1 and (current_time - last_pos_time) > 0.5:
        stuck_timer = 1.5 # Force strafe for 1.5 seconds if progress is zero
        last_pos_time = current_time
    
    last_pos = (px, py, pz)
    if current_time - last_pos_time > 0.5:
        last_pos_time = current_time

    # --- EXECUTION ---
    # If explicitly blocked by a wall or marked as 'stuck'
    if blocked_head or stuck_timer > 0:
        minescript.player_press_forward(False)
        minescript.player_press_left(True)
        if stuck_timer > 0:
            stuck_timer -= 0.1 # Tick down the force-strafe
        return "sliding"

    if blocked_feet:
        minescript.player_press_jump(True)
        time.sleep(0.02)
        minescript.player_press_jump(False)
        return "moving"

    minescript.player_press_left(False)
    return "clear"

def move_human_like(target):
    px, py, pz = minescript.player_position()
    yaw, pitch = minescript.player_orientation()
    
    tx, ty, tz = target.position
    dx, dy, dz = tx - px, (ty + 1.4) - (py + EYE_HEIGHT), tz - pz
    dist_3d = math.sqrt(dx**2 + dy**2 + dz**2)
    
    desired_yaw = -math.degrees(math.atan2(dx, dz))
    desired_pitch = -math.degrees(math.atan2(dy, math.hypot(dx, dz)))
    
    delta_y = normalize(desired_yaw - yaw)
    delta_p = desired_pitch - pitch
    total_diff = math.sqrt(delta_y**2 + delta_p**2)

    # Smart Movement
    status = handle_obstacles(yaw)
    if dist_3d > STOP_DISTANCE and status != "sliding":
        minescript.player_press_forward(True)
        minescript.player_press_sprint(dist_3d > SPRINT_DISTANCE)
    elif status != "sliding":
        minescript.player_press_forward(False)
        minescript.player_press_sprint(False)

    # Combat
    if dist_3d <= ATTACK_RANGE:
        minescript.player_press_attack(True)
        time.sleep(0.01)
        minescript.player_press_attack(False)

    # Sharp Aim
    if total_diff > DEADZONE:
        steps = max(2, int(total_diff / 5.0)) 
        for i in range(1, steps + 1):
            frac = i / steps
            curve = math.sin(math.pi * frac) * CURVE_STRENGTH
            py_off = (-delta_p / total_diff) * curve if total_diff > 0 else 0
            pp_off = (delta_y / total_diff) * curve if total_diff > 0 else 0
            minescript.player_set_orientation(yaw + delta_y * frac + py_off, pitch + delta_p * frac + pp_off)
            time.sleep(BASE_DELAY)

def main():
    global locked_target_id
    minescript.echo("§d[HumanBot] §bPersistent Pathfinding Enabled.")
    try:
        while True:
            entities = minescript.entities(sort="nearest", limit=20)
            current_target = None
            if locked_target_id:
                match = [e for e in entities if e.id == locked_target_id]
                if match: current_target = match[0]
                else: locked_target_id = None
            
            if not current_target:
                targets = [e for e in entities if e.type == TARGET_ID]
                if targets:
                    current_target = targets[0]
                    locked_target_id = current_target.id
            
            if current_target:
                move_human_like(current_target)
            else:
                minescript.player_press_forward(False)
                minescript.player_press_left(False)
                
            time.sleep(0.05) 
    except Exception as e:
        minescript.echo(f"§cError: {e}")

if __name__ == "__main__":
    main()