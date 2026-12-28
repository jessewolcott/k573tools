-- gpurules.lua: flag GPU usage that MAME accepts but a real PlayStation / System 573 GPU doesn't.
--
-- MAME keeps GPUSTAT's ready bits set, so code that breaks the rules below runs in MAME and
-- hangs or garbles on hardware (the first graphical installer menu deadlocked a cabinet this way).
-- Rules (psx-spx, GPU "Ready Bits" and VRAM transfers):
--   mid-command   GPUSTAT read while a GP0 command still owes parameter words. Bit 26 stays 0
--                 until they arrive, so waiting on it there never ends.
--   dma-upload    GPU DMA (channel 2) in block mode from RAM, i.e. a VRAM upload: on hardware
--                 that works only during V-Blank. (Linked-list DMA, mode 2, is fine.)
-- Each violation is counted per rule and PC; a summary goes to the console and DDRS_GPU_LOG
-- (default gpurules.log) when the machine stops. Lines marked OURS are in the graphical menu
-- (0x80220000-0x802fffff) and must be fixed; "konami" lines are Konami's code, which works on
-- hardware: GP0 words it sends by DMA are invisible to the taps, so its counts can be off. Load as an autoboot script, or with
-- DDRS_EXTRA_LUA=<this file> under install.lua / boot.lua. PCs 0x8022xxxx are the graphical menu.
-- taps and the stop notifier are kept in globals: MAME removes them when they are collected
local cpu = manager.machine.devices[":maincpu"]
local space = cpu.spaces["program"]
local logname = os.getenv("DDRS_GPU_LOG") or "gpurules.log"

local owed = 0          -- parameter words the current GP0 command still needs
local data = 0          -- VRAM upload data words still to come (GP0 A0h); polling then is fine
local poly = false      -- in a poly-line (ends with 0x5xxx5xxx)
local pending_a0 = false
local counts = {}

local function pc()
    local r = cpu.state["CURPC"] or cpu.state["PC"]
    return r and r.value or 0
end

local function flag(rule)
    local p = pc()
    local who = (p >= 0x80220000 and p < 0x80300000) and "OURS" or "konami"
    local key = string.format("%s %s pc=%08x", who, rule, p)
    counts[key] = (counts[key] or 0) + 1
end

-- words after the command word
local function params(c, w)
    if c >= 0x20 and c < 0x40 then
        local verts = (c & 8) ~= 0 and 4 or 3
        local tex = (c & 4) ~= 0 and 1 or 0
        local gour = (c & 0x10) ~= 0
        return verts * (1 + tex) + (gour and (verts - 1) or 0)
    elseif c >= 0x40 and c < 0x60 then
        if (c & 8) ~= 0 then poly = true; return 0 end
        return ((c & 0x10) ~= 0) and 3 or 2
    elseif c >= 0x60 and c < 0x80 then
        local n = 1
        if (c & 4) ~= 0 then n = n + 1 end
        if (c & 0x18) == 0 then n = n + 1 end
        return n
    elseif c == 0x02 then return 2
    elseif c >= 0x80 and c < 0xa0 then return 3
    elseif c >= 0xa0 and c < 0xc0 then pending_a0 = true; return 2
    elseif c >= 0xc0 and c < 0xe0 then return 2
    end
    return 0
end

local function on_gp0(offset, value, mask)
    if data > 0 then data = data - 1; return end
    if poly then
        if (value & 0xf000f000) == 0x50005000 then poly = false end
        return
    end
    if owed > 0 then
        owed = owed - 1
        if owed == 0 and pending_a0 then
            pending_a0 = false
            local w, h = value & 0xffff, (value >> 16) & 0xffff
            if w == 0 then w = 1024 end
            if h == 0 then h = 512 end
            data = (w * h + 1) // 2
        end
        return
    end
    owed = params((value >> 24) & 0xff, value)
end

local function on_stat(offset, value, mask)
    if owed > 0 or poly then
        flag(string.format("mid-command GPUSTAT read (owed %d%s)", owed, poly and ", poly-line" or ""))
    end
    return value
end

local function on_gp1(offset, value, mask)
    if (value >> 24) == 0x00 or (value >> 24) == 0x01 then owed = 0; data = 0; poly = false; pending_a0 = false end
end

local function on_dma2(offset, value, mask)
    if (value & 0x01000000) ~= 0 then
        if (value & 1) == 1 and ((value >> 9) & 3) == 1 then flag("dma-upload (block GPU DMA)") end
        -- a DMA feeds GP0 behind the taps' back: start counting afresh
        owed = 0; data = 0; poly = false; pending_a0 = false
    end
end

-- the registers are reached through KUSEG (0x1f80xxxx), KSEG0 (0x9f80xxxx) and KSEG1
-- (0xbf80xxxx); MAME's program space has each as its own address, so tap all three
_G.ddrs_gpu_taps = {}
for _, base in ipairs({0x00000000, 0x80000000, 0xa0000000}) do
    local t = _G.ddrs_gpu_taps
    t[#t + 1] = space:install_write_tap(base + 0x1f801810, base + 0x1f801813, "ddrs_gp0", on_gp0)
    t[#t + 1] = space:install_read_tap(base + 0x1f801814, base + 0x1f801817, "ddrs_gpustat", on_stat)
    t[#t + 1] = space:install_write_tap(base + 0x1f801814, base + 0x1f801817, "ddrs_gp1", on_gp1)
    t[#t + 1] = space:install_write_tap(base + 0x1f8010a8, base + 0x1f8010ab, "ddrs_dma2", on_dma2)
end

_G.ddrs_gpu_stop = emu.add_machine_stop_notifier(function()
    local f = io.open(logname, "w")
    local any = false
    for k, n in pairs(counts) do
        local line = string.format("gpurules: %s x%d", k, n)
        print(line)
        if f then f:write(line .. "\n") end
        any = true
    end
    if not any then
        print("gpurules: no violations")
        if f then f:write("gpurules: no violations\n") end
    end
    if f then f:close() end
end)
