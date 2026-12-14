import minescript
import time

# Hold time for right click (reel/cast)
CAST_HOLD = 0.2  

while True:
    # get all loaded entities
    entities = minescript.entities()

    for ent in entities:
        # check for "almost bite"
        if ent.name == "?":
            print("Almost")

        # check for confirmed bite
        if "!!!" in ent.name:
            print("Pull")

            # Reel in (right click)
            minescript.player_press_use(True)
            time.sleep(CAST_HOLD)
            minescript.player_press_use(False)

            # Short pause before re-casting
            time.sleep(0.5)

            # Cast again (right click)
            minescript.player_press_use(True)
            time.sleep(CAST_HOLD)
            minescript.player_press_use(False)

            print("Recasted rod")

    # small sleep to avoid lagging
    time.sleep(0.1)
