-- Firstly, we need to parse the command line arguments
local context = "" -- Type of context (--targets, --others, --oa-dir, --out, --adbas)
local targets = {} -- List of .adbas caches to compute the stop demand of
local others = {}  -- List of .adbas caches of the other environments, shared by every target
local oadir = nil  -- Directory holding the .oa-adbas.csv files
local outdir = "." -- Default output directory
local script_dir = arg[0]:match("^(.*[/\\])") or "./" -- Folder this script is in
local default_adbas_location = script_dir .. "../main.py"
local adbas_location = default_adbas_location -- Default location of the adbas script

local usage = "Usage: lua manystopdemand.lua --targets target1.adbas target2.adbas ... " ..
    "--others other1.adbas other2.adbas ... --oa-dir oa_adbas_directory [--out output_directory] " ..
    "[--adbas path_to_adbas_script]\n" ..
    "A target which is also listed in --others is left out of its own others."

for _, v in ipairs(arg) do
    -- Check if the argument is a context flag
    if v == "--targets" then
        context = "targets"
    elseif v == "--others" then
        context = "others"
    elseif v == "--oa-dir" then
        context = "oa-dir"
    elseif v == "--out" then
        context = "out"
    elseif v == "--adbas" then
        context = "adbas"
    elseif v == "--help" or v == "-h" then
        print(usage)
        os.exit(0)
    else -- Else if it is not a context flag, it must be a value for the current context
        if context == "targets" then
            table.insert(targets, v)
        elseif context == "others" then
            table.insert(others, v)
        elseif context == "oa-dir" then
            if oadir == nil then
                oadir = v
            else
                print("Warning: Multiple .oa-adbas.csv directories specified. Using the first one: " .. oadir)
            end
        elseif context == "out" then
            if outdir == "." then
                outdir = v
            else
                print("Warning: Multiple output directories specified. Using the first one: " .. outdir)
            end
        elseif context == "adbas" then
            if adbas_location == default_adbas_location then
                adbas_location = v
            else
                print("Warning: Multiple adbas locations specified. Using the first one: " .. adbas_location)
            end
        else
            print("Warning: Unrecognized argument '" .. v .. "' without a context. Ignoring.")
        end
    end
end

-- Check if everything needed was provided
if #arg == 0 then
    print("Error: No arguments provided. Please use --help for help on how to use this script.")
    os.exit(1)
elseif #targets == 0 then
    print("Error: No targets specified. Use --targets followed by .adbas files.")
    os.exit(1)
elseif #others == 0 then
    print("Error: No other environments specified. Use --others followed by .adbas files.")
    os.exit(1)
elseif oadir == nil then
    print("Error: No .oa-adbas.csv directory specified. Use --oa-dir followed by the directory.")
    os.exit(1)
end

local windows = package.config:sub(1, 1) == "\\"

-- CMD does not expand wildcards such as caches\*.adbas, so that has to be done here
local function expand(path)
    if not windows or not path:match("[*?]") then
        return { path }
    end
    local folder = path:match("^(.*[/\\:])") or ""
    local matches = {}
    local listing = io.popen(string.format('dir /b /a-d "%s" 2>nul', (path:gsub("/", "\\"))))
    for name in listing:lines() do
        table.insert(matches, folder .. name)
    end
    listing:close()
    if #matches == 0 then
        print("Error: No files match " .. path)
        os.exit(1)
    end
    return matches
end

local function exists(path)
    local file = io.open(path, "rb")
    if file then
        file:close()
    end
    return file ~= nil
end

oadir = oadir:gsub("([^:/\\])[/\\]+$", "%1")

-- Turn a list of paths into environments, each with the mapping file which belongs to its cache
local function environments(paths)
    local result, seen = {}, {}
    for _, pattern in ipairs(paths) do
        for _, cache in ipairs(expand(pattern)) do
            -- The operator and date are read from the name, which must be as main.py saves it
            local stem, operator, year, month, day = cache:match("(([^/\\:]+)_(%d%d%d%d)(%d%d)(%d%d))%.adbas$")
            if not stem then
                print("Error: " .. cache .. " is not named OPERATOR_YYYYMMDD.adbas")
                os.exit(1)
            end
            local key = windows and stem:upper() or stem -- File names ignore case on Windows
            if not seen[key] then
                seen[key] = true
                table.insert(result, {
                    key = key,
                    operator = operator,
                    date = year .. "-" .. month .. "-" .. day,
                    cache = cache,
                    mapping = string.format("%s/%s.oa-adbas.csv", oadir, stem),
                })
            end
        end
    end
    return result
end

local target_environments = environments(targets)
local other_environments = environments(others)

-- Leaving out one of the others would change every demand figure, so all of them must be present
local missing = false
for _, other in ipairs(other_environments) do
    for _, path in ipairs({ other.cache, other.mapping }) do
        if not exists(path) then
            print("Error: missing file for one of the others: " .. path)
            missing = true
        end
    end
end
if missing then
    os.exit(1)
end

-- Create the output directory if it does not exist yet
outdir = outdir:gsub("([^:/\\])[/\\]+$", "%1") -- A trailing backslash would escape the closing quote
if windows then
    local windows_outdir = outdir:gsub("/", "\\")
    os.execute(string.format('if not exist "%s\\" mkdir "%s"', windows_outdir, windows_outdir))
else
    os.execute(string.format('mkdir -p "%s"', outdir))
end

-- Next, we can compute the stop demand of each target, one by one.
local failures = {} -- Targets whose demand could not be computed

for _, target in ipairs(target_environments) do
    local other_arguments = {}
    for _, other in ipairs(other_environments) do
        if other.key ~= target.key then
            table.insert(other_arguments, string.format(' --other "%s" "%s"', other.cache, other.mapping))
        end
    end

    if not exists(target.cache) then
        table.insert(failures, target.key .. " (no cache at " .. target.cache .. ")")
    elseif not exists(target.mapping) then
        table.insert(failures, target.key .. " (no mapping at " .. target.mapping .. ")")
    elseif #other_arguments == 0 then
        table.insert(failures, target.key .. " (no other environments besides itself)")
    else
        local command = string.format(
            'python "%s" stop-demand --operator "%s" --date "%s" --adbas "%s" --oa-adbas "%s" --output-dir "%s"%s',
            adbas_location, target.operator, target.date, target.cache, target.mapping, outdir,
            table.concat(other_arguments))
        print("Executing command: " .. command)
        io.stdout:flush() -- Otherwise the line can appear after the command's own output
        local status = os.execute(command)
        if status ~= true and status ~= 0 then -- Lua 5.1 returns the exit code, later versions return true
            table.insert(failures, target.key .. " (stop-demand failed)")
        end
    end
end

if #failures > 0 then
    print("Could not compute:")
    for _, failure in ipairs(failures) do
        print("  " .. failure)
    end
    os.exit(1)
end
