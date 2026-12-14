import minescript
import time
import random
import math

# --- CONFIGURATION ---
TARGET_NAME = "Fanatic"  # Matches "Voiding Fanatic" or "Voidling Fanatic"
TARGET_ID = "minecraft:enderman"
SEARCH_RADIUS = 30
MAX_ATTACK_DIST = 3.2    # Slightly less than max range to be safe
MIN_FOLLOW_DIST = 2.0    # Stop moving forward when this close

def get_distance(p1, p2):
    return math.sqrt(sum((a - b) ** 2 for a, b in zip(p1, p2)))

def human_attack():
    """Simulates a natural-speed click."""
    minescript.player_press_attack(True)
    time.sleep(random.uniform(0.05, 0.1)) # Hold click for a random duration
    minescript.player_press_attack(False)

def main():
    minescript.echo("§d[HumanBot] §7Starting logic...")
    
    try:
        while True:
            px, py, pz = minescript.player_position()
            # Scan nearby entities
            all_entities = minescript.entities(sort="nearest", limit=25)
            
            # Find valid targets
            targets = [e for e in all_entities 
                       if e.type == TARGET_ID and TARGET_NAME.lower() in e.name.lower()]
            
            if targets:
                target = targets[0]
                tx, ty, tz = target.position
                dist = get_distance((px, py, pz), (tx, ty, tz))
                
                if dist <= SEARCH_RADIUS:
                    # 1. NATURAL AIMING (Jitter/Sway)
                    # Instead of looking at the center, we add a random offset to look "messy"
                    jx = tx + random.uniform(-0.3, 0.3)
                    jy = ty + 1.4 + random.uniform(-0.2, 0.2) # Aiming at chest/head area
                    jz = tz + random.uniform(-0.3, 0.3)
                    minescript.player_look_at(jx, jy, jz)
                    
                    # 2. RANDOMIZED MOVEMENT
                    # Always move forward if too far
                    if dist > MIN_FOLLOW_DIST:
                        minescript.player_press_forward(True)
                    else:
                        minescript.player_press_forward(False)
                    
                    # Occasional Jumping (looks more active)
                    if random.random() < 0.05: # 5% chance per tick to jump
                        minescript.execute("jump") # Or simulate space bar
                    
                    # Occasional Strafing (A/D keys)
                    if random.random() < 0.1:
                        side = random.choice(["left", "right"])
                        if side == "left":
                            minescript.player_press_left(True)
                            time.sleep(0.2)
                            minescript.player_press_left(False)
                    
                    # 3. VARIABLE COMBAT
                    if dist <= MAX_ATTACK_DIST:
                        human_attack()
                        # Wait for a "human" reaction time / cooldown (6-12 CPS)
                        time.sleep(random.uniform(0.1, 0.4))
                else:
                    minescript.player_press_forward(False)
            else:
                # No target? Relax and stop moving.
                minescript.player_press_forward(False)
                time.sleep(0.5) 
            
            # Small delay to keep the loop from eating CPU
            time.sleep(0.05)
            
    except KeyboardInterrupt:
        minescript.player_press_forward(False)
        minescript.echo("§d[HumanBot] §cStopped.")

if __name__ == "__main__":
    main()