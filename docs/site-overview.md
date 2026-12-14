# minescript.net overview (fetched 2026-12-14)

Minescript is "a platform for controlling and interacting with Minecraft using scripts written in the
Python programming language". It is an open-source client mod by **maxuser**, licensed **GPL-3.0-only**.

- Site: https://minescript.net. Its pages are Home, Downloads (`/downloads`), Example (`/example`), Documentation (`/docs`), Terms (`/terms`),
  Pyjinn (`/pyjinn/`) and Mappings (`/pyjinn/mappings`).
- Source and docs for all versions: https://github.com/maxuser0/minescript (`docs/README.md`; older versions are in `docs/v1.19 … v5.0`).
- Mod downloads: https://modrinth.com/mod/minescript/versions and https://www.curseforge.com/minecraft/mc-mods/minescript/files
- Loaders: **Fabric and NeoForge**. Older versions also exist for Forge.
- Community: Discord https://discord.gg/NjcyvrHTze · YouTube https://www.youtube.com/@MinescriptOfficial
- At fetch time the site advertised **Minescript 5.0**, and the GitHub README documented **v5.1**.

## Install
1. Install the mod jar for your loader and MC version (Modrinth or CurseForge).
2. On first launch it creates `<minecraft>/minescript/` and installs `system/lib/minescript.py` etc.
3. Put `.py` (Python) or `.pyj` (Pyjinn) scripts in `<minecraft>/minescript/`. Run them in chat with `\name`.
4. Python scripts need a Python 3 install. Set the path with `python=` in `minescript/config.txt`.
   Pyjinn `.pyj` scripts need no Python.
5. Fabric only: run `\install_mappings` once per MC version, to use Java classes by their official names.

## Folder layout inside `<minecraft>/minescript/`
- `config.txt`: settings (see the Configuration section of `minescript-api-v5.1.md`)
- `blockpacks/`: BlockPack `.zip` files
- `system/exec/`: built-in command scripts (`install_mappings.pyj`, `copy_blocks.py`, `paste.py`, `help.py`, `eval.pyj`, …)
- `system/lib/`: `minescript.py`, `minescript_runtime.py`, `java.py` (the Python API)
- `system/pyj/`: Pyjinn library (`minescript.py`, plus small `json`, `math`, `pathlib`, `sys`, `atexit` shims)
- `system/mappings/<mc_version>/`: `client.txt` + `<ver>.tiny` once mappings are installed
- `system/version.txt`: the installed Minescript version

## config.txt cheat sheet
```
# comment
python="C:\path\to\python.exe"
autorun[*]=eval 'echo(f"Hello, {world_info().name}!")'      # run on joining any world (since v3.1)
autorun[My World]=myscript arg1; otherscript                # ';' = run in sequence
command_path=.;system/exec                                  # default (';' separator on Windows)
max_commands_per_cycle=15
command_cycle_deadline_usecs=10000
ticks_per_cycle=1
report_job_success_threshold_millis=3000                    # 0 always, -1 never
debug_output=false
minescript_on_chat_received_event=false
secondary_enter_key_code=335
stderr_chat_ignore_pattern="^$"
escape_command_double_quotes=true                           # Windows default
incremental_command_suggestions=false
command = { "extension": ".jar", "command": ["java", "-jar", "{command}", "{args}"], "environment": [] }
```

## Featured downloadable scripts (minescript.net/downloads)
draw_text v2 · interpreter v2 (Python REPL in chat) · lib_java v2 · sphere v2 (`\sphere X Y Z RADIUS BLOCK_TYPE`) ·
chatbot v1 (needs an OpenAI key) · image_to_blocks v1 · blocks_to_image v1 (need `pip install pypng`) · lib_nbt v1 ·
lib_blockpack_parser v1 · timer v1 · execute_book v1 · cylinder v1.
To install one, unzip it and put the `.py` file in the minescript folder.

## Homepage example (verbatim)
```python
# example.py:

import minescript

# Write a message to the chat that only you can see:
minescript.echo("Hello, world!")

# Write a chat message that other players can see:
minescript.chat("Hello, everyone!")

# Get your player's current position:
x, y, z = minescript.player_position()

# Set the block directly beneath your player:
x, y, z = int(x), int(y), int(z)
minescript.execute(f"setblock {x} {y-1} {z} yellow_concrete")

# Print the type of block at a particular location:
minescript.echo(minescript.getblock(x, y, z))

# Display the contents of your inventory:
for item_stack in minescript.player_inventory():
  minescript.echo(item_stack.item)

# Display the names of nearby entities:
for entity in minescript.entities():
  minescript.echo(entity.name)
```
