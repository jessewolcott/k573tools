-- Boot an installed game from flash and drive it (DDRFix installer-disc tests).
-- Based on DDRShine's play.lua (H:/Github/DDRShine/tools/mame/lua/play.lua): DIP 4 = flash,
-- TEST held during early boot (resets RTC/backup), snapshots every DDRFIX_EVERY s.
-- DDRFIX_SEQ: "t:keys,t:keys,..." emulated seconds and keys pressed together for 0.2 s:
--   S P1 Start, C coin, L D U R P1 pad, A B X P1 buttons 1/2/3 (5thMIX's wheel: B = back,
--   X = forward), s snapshot (no key).
-- DDRFIX_TEST_HOLD (s, default 8), DDRFIX_STOP (s, default 200), DDRFIX_EVERY (s, default 10).
-- Every key press is followed by a snapshot 1 s later. Times are emulated seconds from power-on:
-- the final-disc test (docs/installer.md) used "120:C,121:C,130:S,140:S,150:S,185:X,187:X,189:X":
-- two coins, Start through the menus, then three forward moves on the Select Music wheel.
-- Run it through k573/mametest.py (a Fix repo's tools/disc/mametest.py), which sets these variables.
local P = manager.machine.ioport.ports
P[":IN1"].fields["Start Up Device"].user_value = 0       -- 0 = Flash ROM (DIPSW4 ON)
local test = P[":IN3"].fields["Service Mode"]
local F = {
  L = P[":STAGE"].fields["P1 Left"], D = P[":STAGE"].fields["P1 Down"],
  U = P[":STAGE"].fields["P1 Up"], R = P[":STAGE"].fields["P1 Right"],
  S = P[":IN2"].fields["1 Player Start"], A = P[":IN2"].fields["P1 Button 1"],
  B = P[":IN2"].fields["P1 Button 2"], X = P[":IN2"].fields["P1 Button 3"],
  C = P[":IN1"].fields["Coin 1"],
}
local hold_until = tonumber(os.getenv("DDRFIX_TEST_HOLD") or "8")
local every = tonumber(os.getenv("DDRFIX_EVERY") or "10")
local stopat = tonumber(os.getenv("DDRFIX_STOP") or "200")
local acts = {}
for t, k in (os.getenv("DDRFIX_SEQ") or ""):gmatch("([%d%.]+):(%a+)") do
  table.insert(acts, {t = tonumber(t), k = k})
end
table.sort(acts, function(a, b) return a.t < b.t end)
local rel = {}
local nextshot = every
local held = false
emu.register_frame_done(function()
  local t = manager.machine.time:as_double()
  if hold_until > 0 and t < hold_until and not held then test:set_value(1); held = true end
  if held and t >= hold_until then test:set_value(0); held = false end
  while #acts > 0 and t >= acts[1].t do
    local a = table.remove(acts, 1)
    for ch in a.k:gmatch(".") do
      if ch == "s" then manager.machine.video:snapshot()
      elseif F[ch] then F[ch]:set_value(1); table.insert(rel, {t = t + 0.2, f = F[ch]}) end
    end
    if a.k:find("[^s]") then
      table.insert(acts, {t = t + 1.0, k = "s"})
      table.sort(acts, function(x, y) return x.t < y.t end)
    end
  end
  for i = #rel, 1, -1 do
    if t >= rel[i].t then rel[i].f:set_value(0); table.remove(rel, i) end
  end
  if t >= nextshot then manager.machine.video:snapshot(); nextshot = nextshot + every end
  if t >= stopat then manager.machine:exit() end
end, "ddrfix_boot")
