import minescript
import math
import time

# --- CONFIG ---
EYE_HEIGHT = 1.62
# Updated to target Zombies instead of Endermen
TARGET_ID = "minecraft:zombie" 
BASE_DELAY = 0.012
CURVE_STRENGTH = 2.0
DEADZONE = 1.5

# Combat/Movement Config
ATTACK_RANGE = 3.2
STOP_DISTANCE = 1.8
SPRINT_DISTANCE = 8.0

def normalize(angle):
    """Normalize angle to be between -180 and 180 degrees."""
    while angle <= -180: angle += 360
    while angle > 180: angle -= 360
    return angle

def move_human_like(target_pos):
    # Retrieve current player data in v5.0b9
    px, py, pz = minescript.player_position()
    yaw, pitch = minescript.player_orientation()
    
    tx, ty, tz = target_pos
    # Target zombie's upper torso/head area
    dx, dy, dz = tx - px, (ty + 1.4) - (py + EYE_HEIGHT), tz - pz
    horiz = math.hypot(dx, dz)
    dist_total_3d = math.sqrt(dx**2 + dy**2 + dz**2)
    
    desired_yaw = -math.degrees(math.atan2(dx, dz))
    desired_pitch = -math.degrees(math.atan2(dy, horiz))
    
    delta_y = normalize(desired_yaw - yaw)
    delta_p = desired_pitch - pitch
    total_diff = math.sqrt(delta_y**2 + delta_p**2)

    # 1. MOVEMENT SYSTEM
    if dist_total_3d > STOP_DISTANCE:
        minescript.player_press_forward(True)
        # Use player_press_sprint for version 5.0b9 compatibility
        if dist_total_3d > SPRINT_DISTANCE:
            minescript.player_press_sprint(True)
        else:
            minescript.player_press_sprint(False)
    else:
        minescript.player_press_forward(False)
        minescript.player_press_sprint(False)

    # 2. COMBAT SYSTEM
    if dist_total_3d <= ATTACK_RANGE:
        minescript.player_press_attack(True)
        time.sleep(0.05)
        minescript.player_press_attack(False)

    # 3. STEADY AIM (Sinusoidal Panning)
    # Skip panning if we are already within the deadzone to prevent shaking
    if total_diff < DEADZONE:
        return

    perp_yaw = -delta_p
    perp_pitch = delta_y
    steps = max(4, int(total_diff / 2.5)) 

    # Implement sinusoidal curve logic for human-like acceleration/deceleration
    for i in range(1, steps + 1):
        frac = i / steps
        base_yaw = yaw + delta_y * frac
        base_pitch = pitch + delta_p * frac
        
        # Calculate the curve "bow" using a sine wave
        curve_factor = math.sin(math.pi * frac) * CURVE_STRENGTH
        
        if total_diff > 0:
            curve_y = (perp_yaw / total_diff) * curve_factor
            curve_p = (perp_pitch / total_diff) * curve_factor
        else:
            curve_y = curve_p = 0
            
        # Update orientation without using /tp commands to avoid argument errors
        minescript.player_set_orientation(base_yaw + curve_y, base_pitch + curve_p)
        time.sleep(BASE_DELAY)

def main():
    minescript.echo("§2[ZombieBot] §fHunting Zombies with Smooth Aim...")
    try:
        while True:
            # Sort nearest to ensure we hunt the closest threat first
            entities = minescript.entities(sort="nearest", limit=5)
            targets = [e for e in entities if e.type == TARGET_ID]
            
            if targets:
                move_human_like(targets[0].position)
            else:
                minescript.player_press_forward(False)
                minescript.player_press_sprint(False)
            
            time.sleep(0.05)
    except Exception as e:
        minescript.echo(f"§cError: {e}")
    except KeyboardInterrupt:
        minescript.player_press_forward(False)
        minescript.player_press_sprint(False)

if __name__ == "__main__":
    main()