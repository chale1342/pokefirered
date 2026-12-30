-- mGBA scripting bridge: line-based TCP command server on port 8888
-- Commands:
--   press <KEY> [frames]     tap a key for N frames (default 5)
--   hold <KEY> / release <KEY>
--   read8|read16|read32 <addr>
--   write8|write16|write32 <addr> <value>
--   range <addr> <len>       hex dump of len bytes
--   screenshot <path>
--   title | frame | reset
-- Keys: A B SELECT START RIGHT LEFT UP DOWN R L

local KEYS = {
    A = 0, B = 1, SELECT = 2, START = 3,
    RIGHT = 4, LEFT = 5, UP = 6, DOWN = 7,
    R = 8, L = 9,
}

local server = nil
local sockets = {}
local buffers = {}
local nextID = 1
local pendingRelease = {}

callbacks:add("frame", function()
    local f = emu:currentFrame()
    local rel = pendingRelease[f]
    if rel then
        for _, k in ipairs(rel) do
            emu:clearKey(k)
        end
        pendingRelease[f] = nil
    end
end)

local function keyArg(name)
    if not name then return nil end
    return KEYS[name:upper()]
end

local function handle(line)
    local args = {}
    for w in line:gmatch("%S+") do
        table.insert(args, w)
    end
    local cmd = args[1]
    if not cmd then return "" end
    cmd = cmd:lower()

    if cmd == "press" then
        local k = keyArg(args[2])
        if not k then return "err unknown key" end
        local frames = tonumber(args[3]) or 5
        emu:addKey(k)
        local target = emu:currentFrame() + frames
        pendingRelease[target] = pendingRelease[target] or {}
        table.insert(pendingRelease[target], k)
        return "ok"
    elseif cmd == "hold" then
        local k = keyArg(args[2])
        if not k then return "err unknown key" end
        emu:addKey(k)
        return "ok"
    elseif cmd == "release" then
        local k = keyArg(args[2])
        if not k then return "err unknown key" end
        emu:clearKey(k)
        return "ok"
    elseif cmd == "read8" or cmd == "read16" or cmd == "read32" then
        local addr = tonumber(args[2])
        if not addr then return "err bad address" end
        local val
        if cmd == "read8" then val = emu:read8(addr)
        elseif cmd == "read16" then val = emu:read16(addr)
        else val = emu:read32(addr) end
        return string.format("0x%X", val)
    elseif cmd == "write8" or cmd == "write16" or cmd == "write32" then
        local addr = tonumber(args[2])
        local val = tonumber(args[3])
        if not addr or not val then return "err bad args" end
        if cmd == "write8" then emu:write8(addr, val)
        elseif cmd == "write16" then emu:write16(addr, val)
        else emu:write32(addr, val) end
        return "ok"
    elseif cmd == "range" then
        local addr = tonumber(args[2])
        local len = tonumber(args[3])
        if not addr or not len or len > 4096 then return "err bad args" end
        local out = {}
        for i = 0, len - 1 do
            table.insert(out, string.format("%02X", emu:read8(addr + i)))
        end
        return table.concat(out)
    elseif cmd == "screenshot" then
        if not args[2] then return "err missing path" end
        emu:screenshot(args[2])
        return "ok"
    elseif cmd == "title" then
        return emu:getGameTitle()
    elseif cmd == "frame" then
        return tostring(emu:currentFrame())
    elseif cmd == "reset" then
        emu:reset()
        return "ok"
    elseif cmd == "eval" then
        local code = line:match("^%s*%S+%s+(.*)$")
        if not code then return "err missing code" end
        local fn, err = load("return " .. code)
        if not fn then
            fn, err = load(code)
        end
        if not fn then return "err " .. tostring(err) end
        local ok, res = pcall(fn)
        if not ok then return "err " .. tostring(res) end
        return tostring(res)
    elseif cmd == "burst" then
        -- burst <path-prefix> <nframes>: screenshot every frame
        local prefix = args[2]
        local n = tonumber(args[3])
        if not prefix or not n or n > 600 then return "err bad args" end
        local count = 0
        local cbid
        cbid = callbacks:add("frame", function()
            emu:screenshot(string.format("%s%03d.png", prefix, count))
            count = count + 1
            if count >= n then
                callbacks:remove(cbid)
            end
        end)
        return "ok"
    elseif cmd == "savestate" or cmd == "loadstate" then
        local arg = args[2]
        if not arg then return "err missing slot or path" end
        local ok
        local slot = tonumber(arg)
        if slot then
            if cmd == "savestate" then ok = emu:saveStateSlot(slot)
            else ok = emu:loadStateSlot(slot) end
        else
            if cmd == "savestate" then ok = emu:saveStateFile(arg)
            else ok = emu:loadStateFile(arg) end
        end
        return ok and "ok" or "err state operation failed"
    else
        return "err unknown command"
    end
end

local function stop(id)
    local sock = sockets[id]
    sockets[id] = nil
    buffers[id] = nil
    if sock then sock:close() end
end

local function received(id)
    local sock = sockets[id]
    if not sock then return end
    while true do
        local p, err = sock:receive(1024)
        if p then
            buffers[id] = (buffers[id] or "") .. p
            while true do
                local nl = buffers[id]:find("\n")
                if not nl then break end
                local line = buffers[id]:sub(1, nl - 1):gsub("\r", "")
                buffers[id] = buffers[id]:sub(nl + 1)
                local ok, resp = pcall(handle, line)
                if not ok then resp = "err " .. tostring(resp) end
                sock:send(resp .. "\n")
            end
        else
            if err ~= socket.ERRORS.AGAIN then
                stop(id)
            end
            return
        end
    end
end

local function accept()
    local sock, err = server:accept()
    if err then return end
    local id = nextID
    nextID = id + 1
    sockets[id] = sock
    buffers[id] = ""
    sock:add("received", function() received(id) end)
    sock:add("error", function() stop(id) end)
end

local port = tonumber(os.getenv("MGBA_BRIDGE_PORT")) or 8888
local err
server, err = socket.bind(nil, port)
if err then
    console:error("bridge: bind failed: " .. tostring(err))
else
    server:add("received", accept)
    server:listen()
    console:log("bridge: listening on port " .. port)
end
