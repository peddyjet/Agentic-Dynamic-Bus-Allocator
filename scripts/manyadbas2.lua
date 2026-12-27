-- Bundle each .adbas-simulation.json file with its .adbas cache into a .adbas2 file
local context = "" -- Type of context (--simulations, --caches, --out, --adbas)
local simulations = {} -- List of .adbas-simulation.json files to bundle
local options = {} -- The single-valued arguments
local script_dir = arg[0]:match("^(.*[/\\])") or "./" -- Folder this script is in

local usage = "Usage: lua manyadbas2.lua --simulations file1.adbas-simulation.json ... " ..
    "--caches cache_directory [--out output_directory] [--adbas path_to_adbas_script]\n" ..
    "OPERATOR_YYYYMMDD[_anything].adbas-simulation.json is bundled with OPERATOR_YYYYMMDD.adbas"

for _, v in ipairs(arg) do
    if v == "--help" or v == "-h" then
        print(usage)
        os.exit(0)
    elseif v:match("^%-%-") then
        context = v:sub(3)
    elseif context == "simulations" then
        table.insert(simulations, v)
    elseif context == "caches" or context == "out" or context == "adbas" then
        if options[context] == nil then
            options[context] = v
        else
            print("Warning: Multiple values for --" .. context .. ". Using the first one: " .. options[context])
        end
    else
        print("Warning: Unrecognized argument '" .. v .. "'. Ignoring.")
    end
end

local function fail(message)
    print("Error: " .. message .. " Please use --help for help on how to use this script.")
    os.exit(1)
end

if #simulations == 0 then
    fail("No simulation files specified.")
elseif not options["caches"] then
    fail("No cache directory specified.")
end

local windows = package.config:sub(1, 1) == "\\"

local function trim(path) -- A trailing backslash would escape the closing quote
    return (path:gsub("([^:/\\])[/\\]+$", "%1"))
end

local function native(path)
    return windows and (path:gsub("/", "\\")) or path
end

local function exists(path)
    local file = io.open(path, "rb")
    if file then
        file:close()
    end
    return file ~= nil
end

-- CMD does not expand wildcards such as sims\*.adbas-simulation.json, so that has to be done here
local function expand(path)
    if not windows or not path:match("[*?]") then
        return { path }
    end
    local folder = path:match("^(.*[/\\:])") or ""
    local matches = {}
    local listing = io.popen(string.format('dir /b /a-d "%s" 2>nul', native(path)))
    for name in listing:lines() do
        table.insert(matches, folder .. name)
    end
    listing:close()
    if #matches == 0 then
        fail("No files match " .. path .. ".")
    end
    return matches
end

local cache_dir = trim(options["caches"])
local outdir = trim(options["out"] or ".")
local adbas_location = options["adbas"] or script_dir .. "../main.py"
if windows then
    os.execute(string.format('if not exist "%s\\" mkdir "%s"', native(outdir), native(outdir)))
else
    os.execute(string.format('mkdir -p "%s"', outdir))
end

local failures = {}

for _, pattern in ipairs(simulations) do
    for _, simulation in ipairs(expand(pattern)) do
        local name = simulation:match("([^/\\:]+)%.adbas%-simulation%.json$")
        local stem = name and (name:match("^([^_]+_%d%d%d%d%d%d%d%d)$") or name:match("^([^_]+_%d%d%d%d%d%d%d%d)_"))
        local cache = stem and string.format("%s/%s.adbas", cache_dir, stem)
        if not stem then
            table.insert(failures, simulation .. " (not named OPERATOR_YYYYMMDD[_anything].adbas-simulation.json)")
        elseif not exists(simulation) then
            table.insert(failures, simulation .. " (no such file)")
        elseif not exists(cache) then
            table.insert(failures, simulation .. " (no cache at " .. cache .. ")")
        else
            local command = string.format('python "%s" adbas2 --adbas "%s" --simulation "%s" --output-dir "%s"',
                adbas_location, cache, simulation, outdir)
            print("Executing command: " .. command)
            io.stdout:flush() -- Otherwise the line can appear after the command's own output
            local status = os.execute(command)
            if status ~= true and status ~= 0 then -- Lua 5.1 returns the exit code, later versions return true
                table.insert(failures, simulation .. " (adbas2 failed)")
            end
        end
    end
end

if #failures > 0 then
    print("Could not bundle:")
    for _, failure in ipairs(failures) do
        print("  " .. failure)
    end
    os.exit(1)
end
