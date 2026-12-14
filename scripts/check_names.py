import minescript
import time

def main():
    minescript.echo("§b[Diagnostic] Scanning for nearby Endermen...")
    while True:
        # Get the 10 closest entities
        nearby = minescript.entities(sort="nearest", limit=10)
        for e in nearby:
            # If it's an enderman, tell us its EXACT name and ID
            if "enderman" in e.type:
                minescript.echo(f"§7Found: ID=§f{e.type} §7Name=§f'{e.name}'")
        time.sleep(2) # Scan every 2 seconds

if __name__ == "__main__":
    main()