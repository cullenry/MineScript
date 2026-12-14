import minescript
import math
import random
import time

# --- CONFIG FROM YOUR SNIPPET ---
PAN_TICK = 0.02
BASE_REACTION = (0.08, 0.25)
# Target IDs from your diagnostic logs
VALID_IDS = ["minecraft:enderman", "entity.minecraft.enderman"]

# Internal state tracking since player_look() is missing
cur_yaw = 0.0
cur_pitch = 0.0

def _vec_to_angles(dx, dy, dz):
    dist_xz = math.sqrt(dx*dx + dz*dz) + 1e-9
    yaw = -math.degrees(math.atan2(dx, dz))
    pitch = -math.degrees(math.atan2(dy, dist_xz))
    return yaw, pitch

def main():
    global cur_yaw, cur_pitch
    minescript.echo("§d[HumanBot] §bBezier Movement Fixed. Hunting...")
    
    try:
        while True:
            px, py, pz = minescript.player_position()
            all_entities = minescript.entities(sort="nearest", limit=20)
            
            # Filter for Endermen
            targets = [e for e in all_entities if e.type in VALID_IDS]
            
            if targets:
                target = targets[0]
                tx, ty, tz = target.position
                dist = math.sqrt((tx-px)**2 + (ty-py)**2 + (tz-pz)**2)
                
                # 1. MOVEMENT LOGIC
                # We must trigger movement before the panning loop starts
                if dist > 2.0 and dist < 30:
                    minescript.player_press_forward(True)
                else:
                    minescript.player_press_forward(False)

                # 2. AIMING LOGIC (Simplified Bezier Pan)
                dx, dy, dz = tx - px, (ty + 1.4) - (py + 1.6), tz - pz
                target_yaw, target_pitch = _vec_to_angles(dx, dy, dz)

                # Calculate the "Nudge"
                # Instead of a full Bezier loop which freezes the script, 
                # we move a small 'step' every tick.
                diff_y = (target_yaw - cur_yaw + 180) % 360 - 180
                diff_p = target_pitch - cur_pitch
                
                # Smooth interpolation (The 'Mouse Glide')
                cur_yaw += diff_y * 0.2 
                cur_pitch += diff_p * 0.2
                
                # Round to fix the 'Incorrect argument' error
                ry = round(cur_yaw, 1)
                rp = round(cur_pitch, 1)
                
                minescript.execute(f"tp ~ ~ ~ {ry} {rp}")

                # 3. ATTACK LOGIC
                if dist <= 3.2:
                    minescript.player_press_attack(True)
                    time.sleep(0.05)
                    minescript.player_press_attack(False)
            else:
                minescript.player_press_forward(False)
            
            time.sleep(0.05) # Loop speed
            
    except Exception as e:
        minescript.echo(f"§cError: {e}")
    except KeyboardInterrupt:
        minescript.player_press_forward(False)

if __name__ == "__main__":
    main()