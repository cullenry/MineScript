from system.lib import minescript
import time

# --- SETTINGS ---
SPEED = 0.1         # delay per step
CLICK_DURATION = 0.15  # hold left-click for this long
ROW_LENGTH = 10     # number of blocks per row (adjust to field)
TURN_TIME = 0.5     # time to turn 90 degrees

# --- FUNCTIONS ---
def is_on_soil():
    px, py, pz = minescript.player().position
    block_below = minescript.getblock(int(px), int(py - 1), int(pz))
    return "farmland" in block_below or "grass" in block_below

def mine_block_in_front():
    px, py, pz = minescript.player().position
    # Block directly in front of player
    x, y, z = int(px), int(py), int(pz + 1)  # adjust z if facing other direction
    minescript.player_look_at(x + 0.5, y + 0.5, z + 0.5)
    time.sleep(0.02)
    minescript.player_press_attack(True)
    time.sleep(CLICK_DURATION)
    minescript.player_press_attack(False)

def walk_forward(steps):
    minescript.player_press_forward(True)
    for _ in range(steps):
        if is_on_soil():
            mine_block_in_front()
        time.sleep(SPEED)
    minescript.player_press_forward(False)

def turn_right():
    minescript.player_press_right(True)
    time.sleep(TURN_TIME)
    minescript.player_press_right(False)

# --- MAIN LOOP ---
try:
    while True:
        # Walk one row
        walk_forward(ROW_LENGTH)
        # Turn right at end
        turn_right()
        # Move one block to start next row
        minescript.player_press_forward(True)
        time.sleep(SPEED)
        minescript.player_press_forward(False)
        # Turn right again to align for next row
        turn_right()
except KeyboardInterrupt:
    minescript.player_press_forward(False)
