"""bzgui: library (not a command) for reading and clicking chest GUIs and filling sign inputs.

It embeds a small Pyjinn script, so each call runs inside the game in a single round trip instead of
dozens of slow Python<->Java calls. Used by bzauto.py. Class and method names are the official Mojang
names in the MC 26.4 jar (checked with javap on 2026-12-14; no mappings are needed on 26.x).
Note: on 26.4 the open screen is Minecraft.gui.screen(), not Minecraft.screen.

    import bzgui
    gui = bzgui.Gui()
    s = gui.screen()          # Screen(kind, title, slots) or None
    s.find("Manage Orders")   # first Slot whose name contains the text (colours stripped, any case)
    gui.click(slot_index)     # left click
    gui.fill_sign("64")       # type into line 1 of an open sign and press Done
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

import java

FS, RS, LS = "~f~", "~r~", "~l~"     # field / record / lore-line separators in the Pyjinn -> Python string (plain ASCII)

_PYJ = r'''
Minecraft = JavaClass("net.minecraft.client.Minecraft")
DataComponents = JavaClass("net.minecraft.core.component.DataComponents")
ContainerInput = JavaClass("net.minecraft.world.inventory.ContainerInput")
InputConstants = JavaClass("com.mojang.blaze3d.platform.InputConstants")
ClientLevel = JavaClass("net.minecraft.client.multiplayer.ClientLevel")
Runnable = JavaClass("java.lang.Runnable")
FS = "~f~"
RS = "~r~"
LS = "~l~"

def _on_world(event):
  pass

# A "world" listener keeps this helper job alive when the server moves us (Minescript kills jobs without one).
try:
  add_event_listener("world", _on_world)
except Exception as e:
  pass

def item_desc(stack):
  name = stack.getHoverName().getString()
  lines = []
  lore = stack.get(DataComponents.LORE)
  if lore is not None:
    for c in lore.lines():
      lines.append(c.getString())
  sid = ""
  uid = ""
  cd = stack.get(DataComponents.CUSTOM_DATA)
  if cd is not None:
    try:
      tag = cd.copyTag()
      sid = tag.getStringOr("id", "")
      uid = tag.getStringOr("uuid", "")
    except Exception as e:
      sid = ""
    if sid == "ENCHANTED_BOOK":
      # a one-enchant book is its Bazaar product: ENCHANTMENT_<NAME>_<LEVEL> (e.g. ENCHANTMENT_REJUVENATE_2)
      try:
        en = cd.copyTag().getCompoundOrEmpty("enchantments")
        n = 0
        book = ""
        for k in en.keySet():
          n = n + 1
          book = "ENCHANTMENT_" + str(k).upper() + "_" + str(en.getIntOr(k, 0))
        if n == 1:
          sid = book
      except Exception as e:
        sid = "ENCHANTED_BOOK"
  return name + FS + str(stack.getCount()) + FS + sid + FS + LS.join(lines) + FS + str(stack.getMaxStackSize()) + FS + uid

def mouse_pos():
  mc = Minecraft.getInstance()
  w = mc.getWindow()
  return str(mc.mouseHandler.getScaledXPos(w)) + FS + str(mc.mouseHandler.getScaledYPos(w)) + FS + str(mc.isWindowActive())

def screen_info():
  mc = Minecraft.getInstance()
  s = mc.gui.screen()
  if s is None:
    return ""
  cls = s.getClass().getName()
  head = cls + FS + s.getTitle().getString()
  if "Sign" in cls:
    return "sign" + FS + head
  try:
    menu = s.getMenu()
  except Exception as e:
    return "other" + FS + head
  n = menu.slots.size() - 36
  parts = ["container" + FS + head + FS + str(menu.containerId) + FS + str(n)]
  for i in range(n):
    st = menu.slots.get(i).getItem()
    if not st.isEmpty():
      parts.append(str(i) + FS + item_desc(st))
  return RS.join(parts)

def inventory_info():
  inv = Minecraft.getInstance().player.getInventory()
  parts = []
  for i in range(36):
    st = inv.getItem(i)
    if not st.isEmpty():
      parts.append(str(i) + FS + item_desc(st))
  return RS.join(parts)

def click(slot, button, shift):
  mc = Minecraft.getInstance()
  menu = mc.gui.screen().getMenu()
  mode = ContainerInput.PICKUP
  if shift:
    mode = ContainerInput.QUICK_MOVE
  mc.gameMode.handleContainerInput(menu.containerId, slot, button, mode, mc.player)
  return True

def fill_sign(text):
  s = Minecraft.getInstance().gui.screen()
  if s is None or not ("Sign" in s.getClass().getName()):
    return "no sign open"
  box = None
  for c in s.children():
    if box is None and "EditBox" in c.getClass().getName():
      box = c
  if box is None:
    return "no edit box"
  try:
    box.setValue(text)
  except Exception as e:
    box.insertText(text)
  s.onClose()
  return ""

def key_down(code):
  return InputConstants.isKeyDown(code)

def disconnect():
  # what the pause menu's Disconnect button does (PauseScreen, MC 26.4 jar). It must run between frames: this code
  # already runs on the render thread, mid-frame, so calling it here (or via execute(), which runs it at once on the
  # same thread) crashed the game twice on 2026-12-16 (NPE in renderItemInHand). schedule() always queues it for the
  # start of the next tick.
  mc = Minecraft.getInstance()
  mc.schedule(Runnable(lambda: mc.disconnectFromWorld(ClientLevel.DEFAULT_QUIT_MESSAGE)))
  return True

def close():
  mc = Minecraft.getInstance()
  s = mc.gui.screen()
  if s is None:
    return True
  try:
    s.getMenu()
    mc.player.closeContainer()
  except Exception as e:
    s.onClose()
  return True
'''

_COLOR = re.compile(r"§.")


def fix_text(text: str) -> str:
    """Java hands over UTF-16: emoji arrive as surrogate pairs (or lone halves). Rejoin pairs, replace strays."""
    try:
        return text.encode("utf-16", "surrogatepass").decode("utf-16")
    except UnicodeError:
        return text.encode("utf-8", "replace").decode("utf-8")


_ICONS = re.compile(r"[\ue000-\uf8ff\u2742]")   # Hypixel's font icons, e.g. the gem before "Fine Sapphire Gemstone"
                                                 # (keep "➜": menu titles use it)


_MOJI = re.compile(r"[\u0080-\uffff]{2,}")
# An icon (U+E000-U+EFFF = UTF-8 EE xx xx) read as cp1252 whose last byte has no cp1252 character arrives as "î€?" with a
# real "?", so it can't be decoded back (2026-12-15: "î€? Flawless Ruby Gemstone" was never recognised as our order)
_BROKEN_ICON = re.compile(r"\u00ee[\u0080-\uffff].?(?=\s|$)")


def _unmoji(m):
    """UTF-8 bytes that were decoded as cp1252 on the way in ("âžœ" for "➜", "Â§" for "§"): undo it."""
    try:
        return m.group(0).encode("cp1252").decode("utf-8")
    except UnicodeError:
        return m.group(0)


def clean(text: str) -> str:
    t = _MOJI.sub(_unmoji, fix_text(text or ""))
    t = _BROKEN_ICON.sub("", t)
    t = _ICONS.sub("", _COLOR.sub("", t))
    return re.sub(r"\s{2,}", " ", t).strip()


@dataclass
class Slot:
    index: int
    name: str
    count: int
    sb_id: str                       # SkyBlock item id from custom_data (may be "" for menu buttons)
    lore: list = field(default_factory=list)
    max_stack: int = 0               # how many fit in one slot (Enchanted Ender Pearl: 16); 0 = unknown
    uuid: str = ""                   # SkyBlock's per-item uuid (custom_data "uuid"; unstackable items only)

    def text(self) -> str:
        return self.name + "\n" + "\n".join(self.lore)


@dataclass
class Screen:
    kind: str                        # "container" | "sign" | "other"
    cls: str
    title: str
    container_id: int = -1
    slots: list = field(default_factory=list)
    size: int = 0                    # container slots before the player's inventory (54 for a double chest)

    def inv_slot(self, inv_index: int) -> int:
        """Menu slot index of player inventory slot inv_index (0-8 hotbar, 9-35 main) while this menu is open."""
        return self.size + (inv_index - 9 if inv_index >= 9 else 27 + inv_index)

    def find(self, *needles: str, exact: bool = False) -> Slot | None:
        """First slot whose name contains any needle (case-insensitive). exact=True: name equals it."""
        for n in needles:
            n = n.lower()
            for s in self.slots:
                name = s.name.lower()
                if (name == n) if exact else (n in name):
                    return s
        return None

    def find_all(self, needle: str) -> list:
        n = needle.lower()
        return [s for s in self.slots if n in s.name.lower()]

    def signature(self) -> str:
        return self.title + "|" + "|".join(f"{s.index}:{s.name}:{'/'.join(s.lore)}" for s in self.slots)


# A few enchantments are called differently in item data and on the Bazaar (NEU constants/enchants.json
# enchant_mapping_id / enchant_mapping_item); books are named for the Bazaar product.
BOOK_ALIASES = {"DRAGON_TRACER": "AIMING", "TURBO_COCOA": "TURBO_COCO", "TURBO_CACTI": "TURBO_CACTUS"}
_BOOK_ID = re.compile(r"^ENCHANTMENT_(.+)_(\d+)$")


def book_alias(sid: str) -> str:
    m = _BOOK_ID.match(sid or "")
    if m and m.group(1) in BOOK_ALIASES:
        return f"ENCHANTMENT_{BOOK_ALIASES[m.group(1)]}_{m.group(2)}"
    return sid


def _parse_items(records) -> list:
    out = []
    for r in records:
        if not r:
            continue
        f = r.split(FS)
        idx, name, count, sid = int(f[0]), clean(f[1]), int(f[2]), f[3]
        lore = [clean(x) for x in f[4].split(LS)] if len(f) > 4 and f[4] else []
        max_stack = int(f[5]) if len(f) > 5 and f[5].isdigit() else 0
        uid = f[6] if len(f) > 6 else ""
        out.append(Slot(idx, name, count, book_alias(sid), lore, max_stack, uid))
    return out


class Gui:
    def __init__(self):
        self.revive()

    def revive(self):
        """(Re)create the in-game helper script, e.g. if it died with the old world on a server move."""
        self._script = java.eval_pyjinn_script(_PYJ)
        self._screen_info = self._script.get("screen_info")
        self._inventory_info = self._script.get("inventory_info")
        self._click = self._script.get("click")
        self._fill_sign = self._script.get("fill_sign")
        self._close = self._script.get("close")
        self._key_down = self._script.get("key_down")
        self._mouse_pos = self._script.get("mouse_pos")
        self._disconnect = self._script.get("disconnect")

    # ---- reading
    def mouse_pos(self):
        """Where the mouse is (it keeps changing while you move it, even when the game has grabbed the cursor)."""
        try:
            x, y, active = str(self._mouse_pos()).split(FS)
            if active.strip().lower() != "true":
                return "away"                 # the game window isn't focused (you tabbed out): no input from you
            return float(x), float(y)
        except Exception:
            return None

    def screen(self) -> Screen | None:
        raw = str(self._screen_info() or "")
        if not raw:
            return None
        recs = raw.split(RS)
        head = recs[0].split(FS)
        kind, cls, title = head[0], head[1], clean(head[2])
        if kind != "container":
            return Screen(kind, cls, title)
        size = int(head[4]) if len(head) > 4 and head[4].isdigit() else 0
        return Screen(kind, cls, title, int(head[3]), _parse_items(recs[1:]), size)

    def inventory(self) -> list:
        """Player's 36 main slots (0-8 hotbar, 9-35 main), non-empty only."""
        raw = str(self._inventory_info() or "")
        return _parse_items(raw.split(RS)) if raw else []

    def key_down(self, code: int) -> bool:
        """Physical key state (works while a menu is open, unlike Minescript key events)."""
        try:
            return bool(self._key_down(code))
        except Exception:
            return False

    # ---- acting
    def click(self, slot: int, button: int = 0, shift: bool = False) -> None:
        self._click(slot, button, shift)

    def fill_sign(self, text: str) -> None:
        err = str(self._fill_sign(text) or "")
        if err:
            raise RuntimeError(f"fill_sign: {err}")

    def close(self) -> None:
        self._close()

    def disconnect(self) -> bool:
        """Leave the server, like Disconnect in the pause menu. True once the game is back on its menus."""
        import minescript as m
        self._disconnect()
        end = time.time() + 8
        while time.time() < end:
            time.sleep(0.5)
            try:
                if m.player() is None:
                    return True
            except Exception:
                return True                     # no player = not in a world any more
        return False

    # ---- waiting
    def wait_for(self, pred, timeout: float = 5.0, poll: float = 0.1) -> Screen | None:
        """Poll until pred(screen) is truthy; returns that screen, or None on timeout."""
        end = time.time() + timeout
        while time.time() < end:
            s = self.screen()
            try:
                if pred(s):
                    return s
            except Exception:
                pass
            time.sleep(poll)
        return None

    def wait_change(self, before: Screen | None, timeout: float = 5.0) -> Screen | None:
        """Wait until the screen differs from `before` (new title, new contents, or closed/opened)."""
        sig = before.signature() if before else None
        return self.wait_for(lambda s: (s.signature() if s else None) != sig, timeout)
