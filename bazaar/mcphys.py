"""Tick-accurate Minecraft player movement for offline tests (vanilla LivingEntity.travel / Player rules, as in
prismarine-physics): 20 ticks/s, ground friction 0.6*0.91, air inertia 0.91, gravity 0.08 with 0.98 drag, jump
velocity 0.42 (+0.2 forward when sprint-jumping), 10-tick jump delay while jump is held, step-up 0.6, a 0.6 x 1.8
hitbox colliding axis by axis with block boxes (full 1.0, slab 0.5, stairs = slab + full back half, fence/wall 1.5).
`mult` = SkyBlock Speed / 100 (the movement_speed attribute).

Interface matches the old test Body: .pos, .rot [yaw, pitch], .keys (set), .t, .step(dt).
"""
import math

import pathing as P

GRAVITY = 0.08
DRAG = 0.98
JUMP_VEL = 0.42
SPRINT_JUMP = 0.2
GROUND_SLIP = 0.6 * 0.91
AIR_SLIP = 0.91
WALK_ACCEL = 0.1                 # movement_speed attribute (x1.3 sprinting); 0.216 / 0.6^3 = 1 on normal blocks
AIR_ACCEL = 0.02
STEP = 0.6
HALF_W = 0.3
HEIGHT = 1.8
TICK = 0.05
BOX_H = {P.SOLID: 1.0, P.HALF: 0.5, P.TALL: 1.5}


class Phys:
    def __init__(self, world, pos, yaw=0.0, mult=1.0):
        self.w = world
        self.pos = list(pos)
        self.rot = [yaw, 10.0]
        self.keys = set()
        self.t = 0.0
        self.mult = mult
        self.vel = [0.0, 0.0, 0.0]
        self.on_ground = True
        self.no_jump = 0
        self.acc = 0.0
        self.ticks = 0
        self.jumps = 0

    # ---- collision
    def _boxes(self, x0, y0, z0, x1, y1, z1):
        out = []
        for x in range(math.floor(x0), math.floor(x1) + 1):
            for z in range(math.floor(z0), math.floor(z1) + 1):
                for y in range(math.floor(y0) - 1, math.floor(y1) + 1):
                    k = self.w.kind(x, y, z)
                    h = BOX_H.get(k)
                    if h:
                        out.append((x, y, z, x + 1.0, y + h, z + 1.0))
                    elif k in P.STAIR_DIR:                    # stairs: a slab plus a full-height back half
                        out.append((x, y, z, x + 1.0, y + 0.5, z + 1.0))
                        ddx, ddz = P.STAIR_DIR[k]
                        ax, bx = (x + 0.5, x + 1.0) if ddx > 0 else (x, x + 0.5) if ddx < 0 else (x, x + 1.0)
                        az, bz = (z + 0.5, z + 1.0) if ddz > 0 else (z, z + 0.5) if ddz < 0 else (z, z + 1.0)
                        out.append((ax, y + 0.5, az, bx, y + 1.0, bz))
        return out

    @staticmethod
    def _bb(p):
        return [p[0] - HALF_W, p[1], p[2] - HALF_W, p[0] + HALF_W, p[1] + HEIGHT, p[2] + HALF_W]

    def _collide(self, p, dx, dy, dz):
        bb = self._bb(p)
        boxes = self._boxes(min(bb[0], bb[0] + dx), min(bb[1], bb[1] + dy), min(bb[2], bb[2] + dz),
                            max(bb[3], bb[3] + dx), max(bb[4], bb[4] + dy), max(bb[5], bb[5] + dz))
        e = 1e-7
        for b in boxes:                                       # y first, like vanilla
            if bb[0] < b[3] - e and bb[3] > b[0] + e and bb[2] < b[5] - e and bb[5] > b[2] + e:
                if dy > 0 and bb[4] <= b[1] + e:
                    dy = min(dy, b[1] - bb[4])
                elif dy < 0 and bb[1] >= b[4] - e:
                    dy = max(dy, b[4] - bb[1])
        bb[1] += dy
        bb[4] += dy
        for b in boxes:
            if bb[1] < b[4] - e and bb[4] > b[1] + e and bb[2] < b[5] - e and bb[5] > b[2] + e:
                if dx > 0 and bb[3] <= b[0] + e:
                    dx = min(dx, b[0] - bb[3])
                elif dx < 0 and bb[0] >= b[3] - e:
                    dx = max(dx, b[3] - bb[0])
        bb[0] += dx
        bb[3] += dx
        for b in boxes:
            if bb[1] < b[4] - e and bb[4] > b[1] + e and bb[0] < b[3] - e and bb[3] > b[0] + e:
                if dz > 0 and bb[5] <= b[2] + e:
                    dz = min(dz, b[2] - bb[5])
                elif dz < 0 and bb[2] >= b[5] - e:
                    dz = max(dz, b[5] - bb[2])
        return dx, dy, dz

    def _move(self, dx, dy, dz):
        p = self.pos
        cx, cy, cz = self._collide(p, dx, dy, dz)
        landed = dy < 0 and cy != dy
        if (self.on_ground or landed) and (abs(cx - dx) > 1e-9 or abs(cz - dz) > 1e-9):
            up = self._collide(p, 0.0, STEP, 0.0)[1]          # step up: up, across, back down
            q = [p[0], p[1] + up, p[2]]
            hx, _, hz = self._collide(q, dx, 0.0, dz)
            q[0] += hx
            q[2] += hz
            down = self._collide(q, 0.0, -up + min(0.0, dy), 0.0)[1]
            q[1] += down
            if hx * hx + hz * hz > cx * cx + cz * cz + 1e-9:
                self.pos[:] = q
                self.on_ground = True
                self.vel[1] = 0.0
                if abs(hx - dx) > 1e-9:
                    self.vel[0] = 0.0
                if abs(hz - dz) > 1e-9:
                    self.vel[2] = 0.0
                return
        p[0] += cx
        p[1] += cy
        p[2] += cz
        self.on_ground = landed
        if cy != dy:
            self.vel[1] = 0.0
        if abs(cx - dx) > 1e-9:
            self.vel[0] = 0.0
        if abs(cz - dz) > 1e-9:
            self.vel[2] = 0.0

    # ---- one tick of input + physics
    def tick(self):
        self.ticks += 1
        k = self.keys
        yaw = math.radians(self.rot[0])
        fwd = (1.0 if "forward" in k else 0.0) - (1.0 if "backward" in k else 0.0)
        strafe = (1.0 if "left" in k else 0.0) - (1.0 if "right" in k else 0.0)
        sprint = "sprint" in k and fwd > 0
        if "sneak" in k:
            fwd *= 0.3
            strafe *= 0.3
        if self.no_jump > 0:
            self.no_jump -= 1
        if "jump" in k:
            if self.on_ground and self.no_jump == 0:
                self.vel[1] = JUMP_VEL
                self.jumps += 1
                if sprint:
                    self.vel[0] -= math.sin(yaw) * SPRINT_JUMP
                    self.vel[2] += math.cos(yaw) * SPRINT_JUMP
                self.no_jump = 10
        else:
            self.no_jump = 0
        fwd *= 0.98
        strafe *= 0.98
        if self.on_ground:
            slip = GROUND_SLIP
            accel = WALK_ACCEL * self.mult * (1.3 if sprint else 1.0)
        else:
            slip = AIR_SLIP
            accel = AIR_ACCEL * (1.3 if sprint else 1.0)
        d = fwd * fwd + strafe * strafe
        if d >= 1e-4:
            d = max(1.0, math.sqrt(d))
            f, s = fwd / d * accel, strafe / d * accel
            sy, cy = math.sin(yaw), math.cos(yaw)
            self.vel[0] += s * cy - f * sy
            self.vel[2] += f * cy + s * sy
        self._move(*self.vel)
        self.vel[1] = (self.vel[1] - GRAVITY) * DRAG
        self.vel[0] *= slip
        self.vel[2] *= slip
        if self.pos[1] < -64:
            raise AssertionError("fell out of the world")

    def step(self, dt):
        self.acc += dt
        self.t += dt
        while self.acc >= TICK - 1e-9:
            self.acc -= TICK
            self.tick()
