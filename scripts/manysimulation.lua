-- Create a .adbas-simulation.json file for every target and every seed in a range
local context = "" -- Type of context (--targets, --demand-dir, --adbas-oa-dir, --seeds, --out, --adbas)
local targets = {} -- List of .adbas caches to simulate
local seeds = {}   -- The first and last seed of the range
local options = {} -- The single-valued arguments
local script_dir = arg[0]:match("^(.*[/\\])") or "./" -- Folder this script is in

local usage = "Usage: lua manysimulation.lua --targets target1.adbas target2.adbas ... " ..
    "--demand-dir stop_demand_directory --adbas-oa-dir adbas_oa_directory --seeds first last " ..
    "[--out output_directory] [--adbas path_to_adbas_script]\n" ..
    "Both ends of the seed range are included. Files are named OPERATOR_YYYYMMDD_seedN.adbas-simulation.json"

for _, v in ipairs(arg) do
    if v == "--help" or v == "-h" then
        print(usage)
        os.exit(0)
    elseif v:match("^%-%-") then
        context = v:sub(3)
    elseif context == "targets" then
        table.insert(targets, v)
    elseif context == "seeds" then
        table.insert(seeds, v)
    elseif context == "demand-dir" or context == "adbas-oa-dir" or context == "out" or context == "adbas" then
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

if #targets == 0 then
    fail("No targets specified.")
elseif not options["demand-dir"] then
    fail("No stop demand directory specified.")
elseif not options["adbas-oa-dir"] then
    fail("No .adbas-oa.csv directory specified.")
elseif #seeds ~= 2 or not (seeds[1]:match("^%d+$") and seeds[2]:match("^%d+$"))
    or tonumber(seeds[1]) > tonumber(seeds[2]) then
    fail("--seeds takes the first and last seed, as two whole numbers in order.")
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

-- CMD does not expand wildcards such as caches\*.adbas, so that has to be done here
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

local function make_directory(path)
    if windows then
        os.execute(string.format('if not exist "%s\\" mkdir "%s"', native(path), native(path)))
    else
        os.execute(string.format('mkdir -p "%s"', path))
    end
end

local demand_dir = trim(options["demand-dir"])
local oa_dir = trim(options["adbas-oa-dir"])
local outdir = trim(options["out"] or ".")
local adbas_location = options["adbas"] or script_dir .. "../main.py"
-- main.py always uses the same file name, so each seed is written here first and then renamed
local partial_dir = outdir .. "/.partial"
make_directory(outdir)
make_directory(partial_dir)

local failures = {}

for _, pattern in ipairs(targets) do
    for _, cache in ipairs(expand(pattern)) do
        -- The operator and date are read from the name, which must be as main.py saves it
        local stem, operator, year, month, day = cache:match("(([^/\\:]+)_(%d%d%d%d)(%d%d)(%d%d))%.adbas$")
        local demand = stem and string.format("%s/%s.adbas-stop-demand.csv", demand_dir, stem)
        local mapping = stem and string.format("%s/%s.adbas-oa.csv", oa_dir, stem)
        if not stem then
            table.insert(failures, cache .. " (not named OPERATOR_YYYYMMDD.adbas)")
        elseif not (exists(cache) and exists(demand) and exists(mapping)) then
            table.insert(failures, stem .. " (needs " .. cache .. ", " .. demand .. " and " .. mapping .. ")")
        else
            for seed = tonumber(seeds[1]), tonumber(seeds[2]) do
                local written = string.format("%s/%s.adbas-simulation.json", partial_dir, stem)
                local final = string.format("%s/%s_seed%d.adbas-simulation.json", outdir, stem, seed)
                local command = string.format(
                    'python "%s" simulation --operator "%s" --date "%s-%s-%s" --adbas "%s" --stop-demand "%s" ' ..
                    '--adbas-oa "%s" --seed %d --output-dir "%s"',
                    adbas_location, operator, year, month, day, cache, demand, mapping, seed, partial_dir)
                print("Executing command: " .. command)
                io.stdout:flush() -- Otherwise the line can appear after the command's own output
                os.remove(written)
                local status = os.execute(command)
                os.remove(final) -- Windows cannot rename onto an existing file
                if (status ~= true and status ~= 0) or not os.rename(written, final) then
                    table.insert(failures, stem .. " seed " .. seed .. " (simulation failed)")
                else
                    print("Renamed to " .. final)
                end
            end
        end
    end
end

os.execute(string.format('rmdir "%s"', native(partial_dir)))

if #failures > 0 then
    print("Could not simulate:")
    for _, failure in ipairs(failures) do
        print("  " .. failure)
    end
    os.exit(1)
end
