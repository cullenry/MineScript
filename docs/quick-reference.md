# Minescript quick reference (v5.x)

Condensed from `minescript-api-v5.1.md`. That file is authoritative; search it for `#### name`.
"Py" = Python scripts only, "Pyj" = Pyjinn scripts only. Unmarked = both.
⚠ = documented for v5.1 but **not in the installed 5.0b9**.

## Output and commands
| Function | Notes |
|---|---|
| `execute(cmd: str)` | Minecraft command (leading `/` optional) or `\minescript` command |
| `echo(*msgs)` | local-only chat text; `§` colour codes OK |
| `echo_json(json_or_dict)` | styled text, e.g. `{"text":"hi","color":"green"}` |
| `chat(*msgs)` | **public** chat message |
| `log(*msgs)` | → `logs/latest.log` |
| `screenshot(filename=None)` | like F2 |
| `flush()` (Py) | wait for queued commands to finish |
| `job_info() -> List[JobInfo]` | `job_id, command, source, status, parent_job_id, self` |
| `version_info() -> VersionInfo` | `minecraft, minescript, mod_loader, launcher, os_name, os_version, minecraft_class_name, pyjinn` |

## Player
| Function | Returns / notes |
|---|---|
| `player(*, nbt=False) -> EntityData` | snapshot of the local player |
| `player_name() -> str` | |
| `player_position() -> [x, y, z]` | floats |
| `player_orientation() -> [yaw, pitch]` | degrees |
| `player_set_orientation(yaw, pitch) -> bool` | |
| `player_look_at(x, y, z)` | |
| `player_health() -> float` | |
| `player_get_targeted_block(max_distance=20) -> TargetedBlock \| None` | `position, distance, side, type` |
| `player_get_targeted_entity(max_distance=20, nbt=False) -> EntityData \| None` | |
| `player_hand_items() -> HandItems` | `.main_hand`, `.off_hand` (ItemStack) |
| `player_inventory() -> List[ItemStack]` | `item, count, nbt, slot, selected` |
| `player_inventory_select_slot(slot 0-8) -> int` | returns the previous slot |
| `player_inventory_slot_to_hotbar(slot) -> int` | |
| `player_press_{forward,backward,left,right,jump,sprint,sneak,pick_item,use,attack,swap_hands,drop}(pressed: bool)` | `use` = right click, `attack` = left click |
| `press_key_bind("key.hotbar.1", True)` | any `key.*` mapping name |

## Entities
```python
entities(*, nbt=False, uuid=None, name=None, type=None, position=None, offset=None,
         min_distance=None, max_distance=None, sort=None, limit=None) -> List[EntityData]
players(...)  # same filters except type
# uuid/name/type are REGEX; sort in "nearest" | "furthest" | "random" | "arbitrary"
```
`EntityData`: `name, type ("minecraft:zombie"), uuid, id, position (x,y,z), yaw, pitch, velocity, lerp_position, health, local, passengers, nbt`

## World and blocks
| Function | Notes |
|---|---|
| `world_info() -> WorldInfo` | `game_ticks, day_ticks, raining, thundering, spawn, hardcore, difficulty, name, address` (+`dimension` ⚠) |
| `get_scoreboard() -> ScoreboardData \| None` ⚠ | sidebar: `objective_name, display_name, entries[name, score, display_name]` |
| `getblock(x,y,z) -> str` / `get_block` | e.g. `"minecraft:stone"` (may include `[state]`) |
| `getblocklist([[x,y,z],...]) -> List[str]` / `get_block_list` | batch, much faster than a loop |
| `get_block_region(pos1, pos2, safety_limit=True) -> BlockRegion` | `.get_block(x,y,z)`; blocks ordered x, then z, then y |
| `await_loaded_region(x1, z1, x2, z2)` (Py) | blocks until the chunks are loaded |

## Building: BlockPack / BlockPacker
```python
bp = BlockPack.read_world((x1,y1,z1), (x2,y2,z2), rotation=Rotations.Y_90, offset=(0,0,0))
bp.write_file("house")              # → minescript/blockpacks/house.zip
BlockPack.read_file("house").write_world(offset=(10,0,0))
p = BlockPacker(); p.setblock((0,0,0), "stone"); p.fill((0,0,0), (5,0,5), "oak_planks")
p.pack().write_world()
```
Rotations: `IDENTITY, X_90..Z_270, INVERT_X/Y/Z`; `combine_rotations(a, b)`.

## Chat and screens
`screen_name()`, `show_chat_screen(show, prompt=None)`, `chat_input() -> [text, pos]`,
`set_chat_input(text, position, color)`, `append_chat_history(msg)`, `container_get_items() -> List[ItemStack] | None`

## Events: Python (`EventQueue`)
```python
import queue
from minescript import EventQueue, EventType, echo
with EventQueue() as eq:
    eq.register_chat_listener()          # also: key, mouse, outgoing_chat_interceptor(prefix=|pattern=),
    eq.register_key_listener()           # add_entity, block_update, take_item, damage, explosion, chunk, world
    while True:
        ev = eq.get()                    # get(block=True, timeout=None); raises queue.Empty
        if ev.type == EventType.KEY and ev.action == 1:   # 0 up, 1 down, 2 repeat; GLFW key codes
            ...
        elif ev.type == EventType.CHAT:
            ...
```
Event fields: Key `key, scan_code, action, modifiers, screen`. Mouse `button, action, x, y`. Chat `message`.
AddEntity `entity`. BlockUpdate `position, old_state, new_state`. TakeItem `player_uuid, item, amount`.
Damage `entity_uuid, cause_uuid, source`. Explosion `position, blockpack_base64`. Chunk `loaded, x_min..z_max`. World `connected`.
A job is killed on world disconnect unless it has a world listener.

Common GLFW key codes: A-Z = 65-90, 0-9 = 48-57, F1-F12 = 290-301, ESC 256, ENTER 257, TAB 258,
BACKSPACE 259, INSERT 260, DELETE 261, RIGHT 262, LEFT 263, DOWN 264, UP 265, PAGE_UP 266, PAGE_DOWN 267,
HOME 268, END 269, L_SHIFT 340, L_CTRL 341, L_ALT 342. Full list: https://www.glfw.org/docs/3.4/group__keys.html

## Events: Pyjinn
```python
def on_tick(ev): ...
lid = add_event_listener("tick", on_tick)   # tick, render, key, mouse, chat, outgoing_chat_intercept, add_entity,
                                            # block_update, explosion, take_item, damage, chunk, world,
                                            # clientbound_packet, serverbound_packet
remove_event_listener(lid)
set_timeout(fn, millis, *args); set_interval(fn, millis, *args)   # return ids; cancel with remove_event_listener
```
There is also `EventLoop` (async/await): `loop.add_listener("mouse")`, `await loop.event(timeout_seconds=3)`, `await loop.sleep(s)`, `loop.run(async_fn)`.

## Executors and async (Python)
- `set_default_executor(minescript.tick_loop | render_loop | script_loop)`; `with minescript.script_loop: ...`
- `fut = minescript.await_loaded_region.as_async(x1, z1, x2, z2); fut.wait(timeout=10)` (raises `TimeoutError`)

## Java access
Python: `from java import JavaClass` → `Minecraft = JavaClass("net.minecraft.client.Minecraft"); Minecraft.getInstance().getFps()`.
Low level: `java_class, java_member, java_call_method, java_access_field, java_release, ...`
Pyjinn: `JavaClass(...)` is built in. Use **Mojang official names**. On **Fabric, run `\install_mappings` once** first.
Embed Pyjinn in Python: `script = java.eval_pyjinn_script("...")`, `script.get("fn")(...)`, `script.set("x", 1)`.

## Gotchas
- Since v4.0, return values are dataclasses, not dicts. Old dict code: set `options.legacy_dict_return_values = True` (Py).
- Renamed: `exec`→`execute`, `world_properties`→`world_info`, `set_player_orientation`→`player_set_orientation`.
- Removed in 5.0: `as_task()`, `run_tasks()`, `schedule_tick_tasks()`, `schedule_render_tasks()`. Use Pyjinn listeners instead.
- Deprecated: `KeyEventListener`, `ChatEventListener`. Use `EventQueue`.
- `KeyboardInterrupt` doesn't happen. Stop jobs with `\killjob` or a stop key.
- Python events arrive **asynchronously** (possibly ticks later). For frame- or tick-exact logic, use Pyjinn.
- `chat()` text starting with `/` or `\` gets a leading space, so it is sent as chat and not run as a command.
