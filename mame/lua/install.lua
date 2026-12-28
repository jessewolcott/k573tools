-- SuperDisc installer: wait for the menu, move to the wanted mix with the 1P menu-right
-- button (P1 Button 2; the dance pad is not read here), press Start, snapshot periodically.
-- DDRS_MIX_PRESSES: how many times to press menu-right (default 1: EXTREME PRO on the CD;
-- on the DVD see tools/mixes/superdisc.py MENU_PRESSES).
-- DDRS_CONFIRM=1: press Start a second time (the graphical menu's confirm screen).
-- DDRS_MIX_PROBE=1: only press menu-right every 2 s with a snapshot after each, then exit.
local P = manager.machine.ioport.ports
if os.getenv("DDRS_EXTRA_LUA") then dofile(os.getenv("DDRS_EXTRA_LUA")) end   -- e.g. watchdog.lua
local sel = P[":IN2"].fields["P1 Button 2"]
local start = P[":IN2"].fields["1 Player Start"]
local presses = tonumber(os.getenv("DDRS_MIX_PRESSES") or "1")
local probe = os.getenv("DDRS_MIX_PROBE") == "1"
local actions = {}
local t0 = 65.0
if probe then
  table.insert(actions, {t=t0 - 1, snap=true})
  for i = 1, 20 do
    local t = t0 + (i - 1) * 2.0
    table.insert(actions, {t=t, f=sel, v=1}); table.insert(actions, {t=t + 0.5, f=sel, v=0})
    table.insert(actions, {t=t + 1.5, snap=true})
  end
  table.insert(actions, {t=t0 + 42, exit=true})
else
  for i = 1, presses do
    local t = t0 + (i - 1) * 1.5
    table.insert(actions, {t=t, f=sel, v=1}); table.insert(actions, {t=t + 0.6, f=sel, v=0})
  end
  local ts = t0 + presses * 1.5 + 1.5
  table.insert(actions, {t=ts, snap=true})
  table.insert(actions, {t=ts + 1, f=start, v=1}); table.insert(actions, {t=ts + 2.5, f=start, v=0})
  if os.getenv("DDRS_CONFIRM") == "1" then   -- the graphical menu asks "install this mix?"
    table.insert(actions, {t=ts + 3.5, snap=true})
    table.insert(actions, {t=ts + 4.5, f=start, v=1}); table.insert(actions, {t=ts + 6, f=start, v=0})
  end
end
local nextshot = 90
local stopat = tonumber(os.getenv("DDRS_STOP") or "900")
emu.register_frame_done(function()
  local t = manager.machine.time:as_double()
  while #actions > 0 and t >= actions[1].t do
    local a = table.remove(actions, 1)
    if a.exit then manager.machine:exit() return end
    if a.snap then manager.machine.video:snapshot() else a.f:set_value(a.v) end
  end
  if not probe and t >= nextshot then manager.machine.video:snapshot(); nextshot = nextshot + 60 end
  if t >= stopat then manager.machine:exit() end
end, "ddrshine_install")
