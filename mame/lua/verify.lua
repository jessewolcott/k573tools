-- VERIFY INSTALLED (fancymenu/verify.c): boot the disc installer with DIP switch 4 on the CD,
-- wait for the graphical menu, step to VERIFY INSTALLED with the 1P menu button (P1 Button 2
-- steps back from BOOT INSTALLED: 1 press = TEST MODE, 2 = VERIFY INSTALLED), press 1P Start,
-- and snapshot every DDRS_SHOT_EVERY seconds (default 2) while it reads the flash. At
-- DDRS_BACK_AT (default 40 s after Start) press 1P Start to go back to the menu, snapshot once
-- more, then exit at DDRS_STOP (default: 8 s after that).
-- DDRS_VERIFY_PRESSES: presses to reach the entry (default 2); DDRS_PRESS_AT: emulated seconds
-- of the first press (default 66); DDRS_CANCEL_AT: press Start that many seconds after the
-- first Start (cancels a scan still running); DDRS_EXTRA_LUA: a script to load first (e.g.
-- watchdog.lua, gpurules.lua). DIP switch 4 is put back to flash at the end (MAME saves DIP
-- settings in its cfg).
local P = manager.machine.ioport.ports
local dip4 = P[":IN1"].fields["Start Up Device"]
dip4.user_value = dip4.mask
if os.getenv("DDRS_EXTRA_LUA") then dofile(os.getenv("DDRS_EXTRA_LUA")) end
local sel = P[":IN2"].fields["P1 Button 2"]
local start = P[":IN2"].fields["1 Player Start"]
local presses = tonumber(os.getenv("DDRS_VERIFY_PRESSES") or "2")
local t = tonumber(os.getenv("DDRS_PRESS_AT") or "66")
local every = tonumber(os.getenv("DDRS_SHOT_EVERY") or "2")
local A = {}
local function at(tt, f, v) A[#A + 1] = {t = tt, f = f, v = v} end
local function snap(tt) A[#A + 1] = {t = tt, snap = true} end
for i = 1, presses do at(t, sel, 1); at(t + 0.4, sel, 0); t = t + 1.2 end
snap(t)
local go = t + 1
at(go, start, 1); at(go + 0.4, start, 0)
local cancel = tonumber(os.getenv("DDRS_CANCEL_AT") or "0")
if cancel > 0 then at(go + cancel, start, 1); at(go + cancel + 0.4, start, 0) end
local back = go + tonumber(os.getenv("DDRS_BACK_AT") or "40")
local stop = tonumber(os.getenv("DDRS_STOP") or tostring(back + 8))
at(back, start, 1); at(back + 0.4, start, 0)
snap(back + 3)
table.sort(A, function(a, b) return a.t < b.t end)
local nextshot = go + 0.5
emu.register_frame_done(function()
  local now = manager.machine.time:as_double()
  while #A > 0 and now >= A[1].t do
    local a = table.remove(A, 1)
    if a.snap then manager.machine.video:snapshot() else a.f:set_value(a.v) end
  end
  if now >= nextshot and now < back then manager.machine.video:snapshot(); nextshot = nextshot + every end
  if now >= stop then dip4.user_value = 0; manager.machine:exit() end
end, "k573_verify")
