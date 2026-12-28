-- System 573 watchdog check. MAME's ksys573 driver ignores the watchdog (0x1f5c0000 is mapped
-- `nopw`), but on a cabinet "if the watchdog is not cleared at least every 350-400 ms, it will
-- pull the system's reset line low" (psx-spx, Konami System 573, "Other registers"). So code that
-- runs longer than that without a write there works in MAME and reboots a real machine.
--
-- Load as an autoboot script, or with DDRS_EXTRA_LUA=<this file> under install.lua, play.lua or
-- navigate.lua. Every write to 0x1f5c0000 counts as a kick. Gaps longer than DDRS_WD_LIMIT seconds
-- (default 0.35) are logged with where the CPU was during the gap (PCs sampled once a frame):
--   ddrshine: watchdog gap=<s> from=<s> to=<s> pcs=<pc>x<frames> ...
-- The log goes to DDRS_WD_LOG (default watchdog.log) and stdout; at exit a summary line gives the
-- longest gap. DDRS_WD_RESET=1 also resets the machine when a gap passes DDRS_WD_LIMIT, as the
-- hardware would. Counting starts at the first kick (the BIOS kernel kicks while booting).
local limit = tonumber(os.getenv("DDRS_WD_LIMIT") or "0.35")
local do_reset = os.getenv("DDRS_WD_RESET") == "1"
local logpath = os.getenv("DDRS_WD_LOG") or "watchdog.log"
local cpu = manager.machine.devices[":maincpu"]
local space = cpu.spaces["program"]
local pcreg = cpu.state["PC"] or cpu.state["CURPC"] or cpu.state["pc"]
local log = io.open(logpath, "w")

local function say(s)
  print("ddrshine: " .. s)
  if log then log:write(s .. "\n"); log:flush() end
end

local last = nil          -- emulated time of the last kick
local kicks = 0
local worst, worst_at = 0, 0
local over = 0            -- gaps over the limit
local pcs, reported = {}, false

local function now() return manager.machine.time:as_double() end

local function close_gap(t)
  if last and t - last > limit then
    local list = {}
    for pc, n in pairs(pcs) do list[#list + 1] = {pc, n} end
    table.sort(list, function(a, b) return a[2] > b[2] end)
    local top = {}
    for i = 1, math.min(6, #list) do top[#top + 1] = string.format("%08x x%d", list[i][1], list[i][2]) end
    say(string.format("watchdog gap=%.3f from=%.3f to=%.3f pcs=%s", t - last, last, t, table.concat(top, " ")))
  end
end

_G.ddrshine_wd_tap = space:install_write_tap(0x1f5c0000, 0x1f5c0003, "ddrshine_watchdog",
  function(offset, data, mask)
    local t = now()
    close_gap(t)
    if last and t - last > worst then worst, worst_at = t - last, last end
    last, kicks, pcs, reported = t, kicks + 1, {}, false
  end)

emu.register_frame_done(function()
  if not last then return end
  local t = now()
  local gap = t - last
  if gap > limit * 0.5 then
    local pc = pcreg and (pcreg.value & 0xfffffffc) or 0
    pcs[pc] = (pcs[pc] or 0) + 1
  end
  if gap > limit and not reported then
    reported = true
    over = over + 1
    if do_reset then
      close_gap(t)
      say(string.format("watchdog reset at t=%.3f (no kick for %.3f s)", t, gap))
      last, pcs, reported = nil, {}, false
      manager.machine:soft_reset()
    end
  end
end, "ddrshine_watchdog")

_G.ddrshine_wd_stop = emu.add_machine_stop_notifier(function()
  close_gap(now())
  say(string.format("watchdog summary kicks=%d longest=%.3f at=%.3f over_limit=%d limit=%.2f",
                    kicks, worst, worst_at, over, limit))
  if log then log:close(); log = nil end
end)
