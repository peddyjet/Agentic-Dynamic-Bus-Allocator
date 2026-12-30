-- Run the headless simulation on many .adbas2 files
local context = "" -- Type of context (--files, --allocator, --typical, --out, --stop-at, --log, --adbas)
local files = {}   -- List of .adbas2 files to run
local logs = {}    -- List of HH:MM=MESSAGE, sent to every run
local options = {} -- The single-valued arguments
local script_dir = arg[0]:match("^(.*[/\\])") or "./" -- Folder this script is in

local usage = "Usage: lua manyheadless.lua --files file1.adbas2 file2.adbas2 ... --allocator agentic|determ|zahedi|zahedi-90-lookahead " ..
    "--out output_directory [--typical directory] [--stop-at HH:MM] [--log HH:MM=MESSAGE ...] " ..
    "[--adbas path_to_adbas_script]\n" ..
    "Results are named after each file and the allocator. Runs which already have good results are skipped."

for _, v in ipairs(arg) do
    if v == "--help" or v == "-h" then
        print(usage)
        os.exit(0)
    elseif v:match("^%-%-") then
        context = v:sub(3)
    elseif context == "files" then
        table.insert(files, v)
    elseif context == "log" then
        table.insert(logs, v)
    elseif context == "allocator" or context == "typical" or context == "out" or context == "stop-at"
        or context == "adbas" then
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

local allocator = options["allocator"]
if #files == 0 then
    fail("No .adbas2 files specified.")
elseif allocator ~= "agentic" and allocator ~= "determ" and allocator ~= "zahedi"
    and allocator ~= "zahedi-90-lookahead" then
    fail("--allocator must be agentic, determ, zahedi or zahedi-90-lookahead.")
elseif not options["out"] then
    fail("No output directory specified.")
end
for _, message in ipairs(logs) do
    if message:match('"') then
        fail("A --log message cannot contain double quotes.")
    end
end

local windows = package.config:sub(1, 1) == "\\"

local function trim(path) -- A trailing backslash would escape the closing quote
    return (path:gsub("([^:/\\])[/\\]+$", "%1"))
end

local function native(path)
    return windows and (path:gsub("/", "\\")) or path
end

local function read(path)
    local file = io.open(path, "rb")
    if not file then
        return nil
    end
    local contents = file:read("*a")
    file:close()
    return contents
end

-- CMD does not expand wildcards such as runs\*.adbas2, so that has to be done here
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

-- Results are only good if the day finished and no agent gave up. A half written file does not end in }
local function usable(results)
    return results:match('"finished": true') and results:match('"agent_failures": 0[,%s]')
        and results:match("}%s*$")
end

local outdir = trim(options["out"])
local adbas_location = options["adbas"] or script_dir .. "../main.py"

-- Two files with the same name would share one results file, so check for that before running anything
local runs, seen = {}, {}
for _, pattern in ipairs(files) do
    for _, file in ipairs(expand(pattern)) do
        local name = file:match("([^/\\:]+)%.adbas2$")
        if not name then
            fail(file .. " is not a .adbas2 file.")
        elseif seen[name] then
            fail(seen[name] .. " and " .. file .. " have the same name, so give them separate --out directories.")
        end
        seen[name] = file
        table.insert(runs, { file = file, out = string.format("%s/%s_%s.json", outdir, name, allocator) })
    end
end

-- The arguments every run shares
local shared = string.format('--allocator %s --interface headless', allocator)
if options["typical"] then
    shared = shared .. string.format(' --typical "%s"', trim(options["typical"]))
end
if options["stop-at"] then
    shared = shared .. string.format(' --stop-at "%s"', options["stop-at"])
end
for _, message in ipairs(logs) do
    shared = shared .. string.format(' --log "%s"', message)
end

local failures = {}

for _, run in ipairs(runs) do
    local existing = read(run.out)
    if existing and usable(existing) then
        print("Skipping " .. run.file .. ": " .. run.out .. " already exists.")
    elseif existing then
        table.insert(failures, run.file .. " (" .. run.out .. " is not usable; move or delete it to run again)")
    elseif not read(run.file) then
        table.insert(failures, run.file .. " (no such file)")
    else
        local command = string.format('python "%s" run --cache "%s" %s --out "%s"',
            adbas_location, run.file, shared, run.out)
        print("Executing command: " .. command)
        io.stdout:flush() -- Otherwise the line can appear after the command's own output
        local status = os.execute(command)
        if status ~= true and status ~= 0 then -- Lua 5.1 returns the exit code, later versions return true
            table.insert(failures, run.file .. " (run failed)")
        end
    end
end

if #failures > 0 then
    print("Could not run:")
    for _, failure in ipairs(failures) do
        print("  " .. failure)
    end
    os.exit(1)
end
