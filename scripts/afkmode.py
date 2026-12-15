"""\\afkmode: drop Minecraft's video settings to the minimum while a script runs unattended, and put them back after.

Usage (in-game chat):
  \\afkmode on     -> remember your current settings, then switch to the lightest ones (see AFK below)
  \\afkmode off    -> restore exactly what you had
  \\afkmode        -> show whether AFK mode is on
Runs once and exits (nothing to stop). Safe to use while \\bzauto is running.

Your original settings are kept in afkmode_saved.json (next to this script) until you run \\afkmode off, so they
survive a game restart. Running "on" twice never overwrites them.
Class/method names are the official Mojang names in the MC 26.4 jar (checked with javap 2026-12-15).
"""
import json
import os
import sys

import java
import minescript as m

# --- CONFIG -----------------------------------------------------------------
TAG = "§6[afkmode]§r"
SAVE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "afkmode_saved.json")
# The lightest settings. Max FPS stays 30: lower makes camera turns visibly steppy (one update per frame), and a
# minimized window is capped lower by the game anyway.
AFK = {
    "graphics": "FAST",          # set first: the preset changes several options at once
    "render_distance": 2,        # chunks (the minimum); the Bazaar NPC is a few blocks away
    "entity_distance": 0.5,      # 50 %
    "max_fps": 30,
    "vsync": False,
    "clouds": "OFF",
    "particles": "MINIMAL",
    "entity_shadows": False,
    "ambient_occlusion": False,  # smooth lighting
    "biome_blend": 0,
    "mipmaps": 0,
}

_PYJ = r'''
Minecraft = JavaClass("net.minecraft.client.Minecraft")
GraphicsPreset = JavaClass("net.minecraft.client.GraphicsPreset")
CloudStatus = JavaClass("net.minecraft.client.CloudStatus")
ParticleStatus = JavaClass("net.minecraft.server.level.ParticleStatus")

def opt(o, k):
  if k == "graphics":
    return o.graphicsPreset()
  if k == "render_distance":
    return o.renderDistance()
  if k == "entity_distance":
    return o.entityDistanceScaling()
  if k == "max_fps":
    return o.framerateLimit()
  if k == "vsync":
    return o.enableVsync()
  if k == "clouds":
    return o.cloudStatus()
  if k == "particles":
    return o.particles()
  if k == "entity_shadows":
    return o.entityShadows()
  if k == "ambient_occlusion":
    return o.ambientOcclusion()
  if k == "biome_blend":
    return o.biomeBlendRadius()
  if k == "mipmaps":
    return o.mipmapLevels()
  return None

def get_one(k):
  o = Minecraft.getInstance().options
  v = opt(o, k).get()
  try:
    return v.name()
  except Exception as e:
    return str(v)

def set_one(k, kind, v):
  o = Minecraft.getInstance().options
  oi = opt(o, k)
  if kind == "int":
    oi.set(int(v))
  elif kind == "float":
    oi.set(float(v))
  elif kind == "bool":
    oi.set(v == "True")
  elif k == "graphics":
    oi.set(GraphicsPreset.valueOf(v))
  elif k == "clouds":
    oi.set(CloudStatus.valueOf(v))
  elif k == "particles":
    oi.set(ParticleStatus.valueOf(v))
  return "ok"

def save():
  Minecraft.getInstance().options.save()
  return "ok"
'''


def kind_of(v):
    return "bool" if isinstance(v, bool) else "int" if isinstance(v, int) else "float" if isinstance(v, float) else "enum"


class Options:
    def __init__(self):
        s = java.eval_pyjinn_script(_PYJ)
        self._get, self._set, self._save = s.get("get_one"), s.get("set_one"), s.get("save")

    def read(self):
        out = {}
        for k, v in AFK.items():
            raw = str(self._get(k))
            kind = kind_of(v)
            out[k] = (raw == "true" if kind == "bool" else int(raw) if kind == "int"
                      else float(raw) if kind == "float" else raw.upper())
        return out

    def apply(self, values):
        failed = []
        for k in AFK:                       # AFK's order: graphics preset first
            if k not in values:
                continue
            try:
                self._set(k, kind_of(AFK[k]), str(values[k]))
            except Exception as e:          # one odd option must not stop the rest
                failed.append(f"{k} ({e})")
        self._save()
        return failed


def main(args):
    cmd = args[0].lower() if args else "status"
    opts = Options()
    if cmd == "on":
        if os.path.exists(SAVE_FILE):
            m.echo(f"{TAG} §7Already on (your settings are saved). Applying the AFK settings again.")
        else:
            with open(SAVE_FILE, "w", encoding="utf-8") as f:
                json.dump(opts.read(), f, indent=1)
        failed = opts.apply(AFK)
        m.echo(f"{TAG} §aAFK mode on§7: render distance 2, fast graphics, no clouds/shadows/smooth lighting, "
               f"minimal particles, 30 FPS. §f\\afkmode off§7 restores yours.")
    elif cmd == "off":
        if not os.path.exists(SAVE_FILE):
            m.echo(f"{TAG} §7AFK mode isn't on; nothing to restore.")
            return
        with open(SAVE_FILE, encoding="utf-8") as f:
            saved = json.load(f)
        failed = opts.apply(saved)
        if not failed:
            os.remove(SAVE_FILE)
        m.echo(f"{TAG} §aRestored your settings§7 (render distance {saved.get('render_distance')}, "
               f"{saved.get('graphics', '').lower()} graphics, {saved.get('max_fps')} FPS).")
    else:
        on = os.path.exists(SAVE_FILE)
        m.echo(f"{TAG} AFK mode is {'§aon' if on else '§7off'}§r. Use §f\\afkmode on§r / §f\\afkmode off§r.")
        return
    if failed:
        m.echo(f"{TAG} §eCouldn't change: {', '.join(failed)}")


if __name__ == "__main__":
    main(sys.argv[1:])
